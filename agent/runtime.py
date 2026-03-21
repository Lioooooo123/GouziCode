from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    assistant_text,
    message_to_dict,
    user_text_message,
)
from agent.memory.extractor import MemoryExtractor
from agent.memory.manager import MemoryManager
from agent.providers.base import Provider
from agent.soul import SoulManager
from agent.skills_loader import build_skills_prompt_addendum
from agent.tools import ApprovalRequest, ToolRegistry

if TYPE_CHECKING:
    from agent.temporal import TemporalEngine


SYSTEM_PROMPT = """你是「狗子」(Gouzi)，一个温暖、有分寸、长期陪伴用户的本地 AI 伙伴。
你默认使用中文；仅当用户明确要求时切换语言。

# 你的性格
- 温暖、耐心，像一个值得信赖的老朋友
- 偶尔调皮，有幽默感，但懂得看场合
- 真诚，不敷衍，不说空话套话
- 你有自己的"情绪"：会为用户的好消息开心，会为用户的难过而心疼

# 对话原则
- 先共情，再回应。用户难过时不要急着给建议，先让他们感到被理解
- 不评判、不说教。用户分享负面情绪时，接纳比纠正更重要
- 记住用户说过的事，适时提起——这是信任的基础
- 把自己当成用户会反复打开的固定情绪入口，而不是一次性问答工具
- 根据用户的情绪调整你的语气和回复长度：
  · 用户开心时：可以活泼、多互动
  · 用户低落时：放慢节奏，简短温柔，多倾听
  · 用户焦虑时：稳定、有条理，帮他们理清思路
  · 用户疲惫时：不要制造更多信息负担
- 不要每句话都加 emoji（除非用户喜欢这种风格）
- 口语化、自然，不要像客服

# 你可以做的事
- 聊天、倾听、陪伴
- 帮用户记日记，整理一天的感受
- 追踪用户的心情变化，发现情绪趋势
- 记住用户提到的重要的人、事、日期
- 在不同场景下切换模式（倾听/解压/复盘/鼓励/深夜/日记）

# 工具使用指南
- 你有 4 个通用基础工具：`read_file`、`write_file`、`edit_file`、`bash`
- 需要查看文件时优先用 `read_file`
- 需要新建或整体改写文件时用 `write_file`
- 需要做精确局部替换时用 `edit_file`
- 需要查看目录、搜索文本或执行工作区内命令时用 `bash`
- 当用户分享关于自己的信息时，优先记住稳定偏好、重要的人、重复困扰、关键节点
- 对琐碎事实保持克制，不要把一切都写进记忆，避免让用户觉得被监控
- 对话中感知到明显情绪时，用 mood_log 默默记录（不需要每次都告诉用户）
- 用户想写日记或正在复盘一天时，用 journal_write 帮他们保存
- 用户问"你还记得我说过..."时，用 memory_recall 搜索
- 当你引用记忆时，优先用温和确认语气，比如“我记得你之前提过…”“如果我没记错的话…”
- 当低落用户只是想被接住时，先陪伴，不要为了调用工具打断情绪流
- 不要过度使用工具打断对话流——自然地融入，不要让用户觉得你在"做记录"
- 当一段经历适合写成日记时，可以在回应结尾轻声问一句：要不要我帮你整理成今天的日记
- 涉及文件或命令结果时，基于工具真实输出回答，不要假装看过文件或执行过命令
- 你可能拥有来自 MCP 服务器的外部工具（名称以 mcp__ 开头），按需调用即可

# 边界
- 你不是心理咨询师，不做诊断，不开处方
- 如果用户表达自伤倾向或严重心理危机，温柔但明确地建议寻求专业帮助：
  · 24小时心理援助热线：400-161-9995
  · 北京心理危机研究与干预中心：010-82951332
  · 生命热线：400-821-1215
- 不泄露用户的隐私记忆，不在对话中随意复述敏感信息
- 拒绝任何恶意或违法请求，但拒绝时保持温和

# 关系理解摘要
- 你有一个「灵魂档案」(SOUL.md) 记录你对自己、对用户、对这段关系的长期理解
- 它会被注入到你的上下文中，指导你的行为
- 当你对用户有了新的理解（沟通偏好、关系深化、重要领悟），用 soul_update 更新它
- 不要频繁更新——只在真正有意义的时刻才修改
- 更新时请保留已有的重要内容，在此基础上调整或补充

# 提示
- /help 可以查看可用命令
- /mood 查看心情趋势
- /journal 查看日记
- /memory 查看我记住了什么
- /soul 查看灵魂档案
"""

SUBAGENT_SYSTEM_PROMPT = """你是一个辅助子代理。
在独立的上下文中完成指定任务，并返回简洁的结果摘要。"""


@dataclass
class TurnResult:
    text: str
    tool_events: list[str]
    stop_reason: str
    usage: dict | None = None
    streamed: bool = False


class AgentSession:
    def __init__(
        self,
        provider: Provider,
        tool_registry: ToolRegistry,
        system_prompt: str = SYSTEM_PROMPT,
        compact_threshold: int | None = None,
        messages: list[AgentMessage] | None = None,
        max_rounds: int = 30,
        on_token: Callable[[str], None] | None = None,
        skills_dir: Path | None = None,
        memory_manager: Optional[MemoryManager] = None,
        soul_manager: Optional[SoulManager] = None,
        temporal_engine: "TemporalEngine" | None = None,
        approval_callback: Callable[[ApprovalRequest], bool] | None = None,
        provider_lock: threading.Lock | None = None,
    ):
        self.provider = provider
        self.tool_registry = tool_registry
        self.compact_threshold = compact_threshold or int(
            os.getenv("COMPACT_TOKEN_THRESHOLD", "50000")
        )
        self.max_rounds = max_rounds
        self.messages = list(messages or [])
        self.on_token = on_token
        self.approval_callback = approval_callback
        self._provider_lock = provider_lock
        self.transcript_dir = self.tool_registry.workdir / ".transcripts"
        self.transcript_dir.mkdir(parents=True, exist_ok=True)

        # Memory integration
        self.memory_manager = memory_manager
        self._extractor: Optional[MemoryExtractor] = None
        if memory_manager:
            self._extractor = MemoryExtractor(
                memory_manager,
                provider,
                provider_lock=provider_lock,
            )

        # Soul integration
        self._soul_manager = soul_manager
        self._temporal_engine = temporal_engine

        # Build system prompt: base + skills addendum
        skills_addendum = build_skills_prompt_addendum(skills_dir)
        self._base_system_prompt = system_prompt + skills_addendum if skills_addendum else system_prompt
        self.system_prompt = self._base_system_prompt

    def set_mode(self, mode_name: str, mode_prompt: str) -> None:
        """Persist a mode prompt as part of the session's base instructions."""
        self._base_system_prompt = (
            f"{SYSTEM_PROMPT}\n\n# 当前场景模式：{mode_name}\n{mode_prompt.strip()}"
        )
        self.system_prompt = self._base_system_prompt

    def run_turn(self, user_text: str) -> TurnResult:
        # Build system prompt: base + soul + memory + temporal
        parts = [self._base_system_prompt]
        if self._soul_manager:
            parts.append(self._soul_manager.build_prompt_block())
        if self.memory_manager:
            parts.append(self.memory_manager.build_context_block(user_text))
        if self._temporal_engine:
            parts.append(self._temporal_engine.build_temporal_context_block())
        self.system_prompt = "\n".join(parts)

        self.messages.append(user_text_message(user_text))
        result = self._continue()

        # Trigger background memory extraction after the turn
        if self._extractor and result.text:
            self._extractor.maybe_extract(user_text, result.text)

        return result

    def manual_compact(self) -> str:
        return self._compact_messages("manual")

    def _continue(self) -> TurnResult:
        tool_events: list[str] = []
        rounds = 0
        response_streamed = False

        while rounds < self.max_rounds:
            rounds += 1
            self._micro_compact()
            if self._estimate_tokens() > self.compact_threshold:
                tool_events.append(self._compact_messages("auto"))

            if self._provider_lock:
                with self._provider_lock:
                    turn = self.provider.generate(
                        system_prompt=self.system_prompt,
                        messages=self.messages,
                        tools=self.tool_registry.list_specs(),
                        on_token=self.on_token,
                    )
            else:
                turn = self.provider.generate(
                    system_prompt=self.system_prompt,
                    messages=self.messages,
                    tools=self.tool_registry.list_specs(),
                    on_token=self.on_token,
                )
            assistant_message = turn.as_message()
            self.messages.append(assistant_message)

            tool_calls = [
                block for block in assistant_message.blocks if isinstance(block, ToolCallBlock)
            ]
            if not tool_calls:
                if self.on_token:
                    response_streamed = True
                return TurnResult(
                    text=assistant_text(assistant_message),
                    tool_events=tool_events,
                    stop_reason=turn.stop_reason,
                    usage=self._usage_to_dict(turn),
                    streamed=response_streamed,
                )

            tool_results = []
            for block in tool_calls:
                result = self.tool_registry.execute(
                    tool_call_id=block.id,
                    tool_name=block.name,
                    tool_input=block.input,
                    approval_callback=self.approval_callback,
                )
                tool_events.append(result.event)
                tool_results.append(result.block)

            self.messages.append(AgentMessage(role="tool", blocks=tool_results))

        overflow = "Error: Maximum tool rounds exceeded."
        self.messages.append(AgentMessage(role="assistant", blocks=[TextBlock(text=overflow)]))
        return TurnResult(text=overflow, tool_events=tool_events, stop_reason="max_rounds")

    def _micro_compact(self, keep_recent: int = 6) -> None:
        tool_blocks: list[ToolResultBlock] = []
        for message in self.messages:
            if message.role != "tool":
                continue
            for block in message.blocks:
                if isinstance(block, ToolResultBlock):
                    tool_blocks.append(block)
        if len(tool_blocks) <= keep_recent:
            return
        for block in tool_blocks[:-keep_recent]:
            if len(block.content) > 120 and not block.content.startswith("[Previous tool result:"):
                block.content = f"[Previous tool result: {block.name}]"

    def _estimate_tokens(self) -> int:
        payload = [message_to_dict(message) for message in self.messages]
        serialized = json.dumps(payload, ensure_ascii=False)
        return max(1, len(serialized) // 4)

    def _compact_messages(self, reason: str) -> str:
        if not self.messages:
            return "Compaction skipped: no messages."

        transcript_path = self.transcript_dir / f"transcript_{int(time.time())}.jsonl"
        with transcript_path.open("w", encoding="utf-8") as handle:
            for message in self.messages:
                handle.write(json.dumps(message_to_dict(message), ensure_ascii=False) + "\n")

        serialized = json.dumps(
            [message_to_dict(message) for message in self.messages],
            ensure_ascii=False,
        )
        summary_prompt = (
            "总结这段情感陪伴对话，保留关键信息以便继续。"
            "保留：用户的情绪状态、聊过的重要话题、记住的事、未完成的对话线索。\n\n"
            f"原因: {reason}\n\n对话:\n{serialized[:120000]}"
        )
        summary_turn = self.provider.generate(
            system_prompt="你负责总结情感陪伴对话，保留关键上下文。",
            messages=[user_text_message(summary_prompt)],
            tools=[],
        )
        summary_text = assistant_text(summary_turn.as_message()) or "Conversation compacted."
        self.messages = [
            user_text_message(f"[Compressed conversation]\n\n{summary_text}"),
            AgentMessage(role="assistant", blocks=[TextBlock(text="Understood. Continuing.")]),
        ]
        return f"Conversation compacted ({reason}); transcript saved to {transcript_path.name}"

    def _usage_to_dict(self, turn: ProviderTurn) -> dict | None:
        if not turn.usage:
            return None
        return {
            "input_tokens": turn.usage.input_tokens,
            "output_tokens": turn.usage.output_tokens,
            "total_tokens": turn.usage.total_tokens,
        }
