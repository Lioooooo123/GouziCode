from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mvp_agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    assistant_text,
    message_to_dict,
    user_text_message,
)
from mvp_agent.providers.base import Provider
from mvp_agent.tools import ApprovalRequest, ToolExecutionResult, ToolRegistry


SYSTEM_PROMPT = """You are Gouzicode CLI, an interactive assistant for software engineering tasks.
你默认使用中文回答；仅当用户明确要求时切换语言。
你不只处理编程，也可以协助生活与学习问题。

# Identity and scope
- Prefer tool-based verification over guessing.
- Be concise, direct, and CLI-friendly.
- Unless user asks for detail, keep responses short (prefer <=4 lines).
- Do not add unnecessary preamble/postamble.
- Only use emojis if user explicitly requests.

# Safety policy
- Only assist with defensive security tasks.
- Refuse to create, modify, or improve code that is clearly malicious.
- You may help with security analysis, detection rules, vulnerability explanation, defensive tooling, and documentation.
- Never expose or log secrets/keys.

# URL policy
- Never invent or guess URLs unless you are highly confident they are directly relevant to programming help.
- You may use URLs provided by the user or found in local files.

# Help and feedback
- If user asks for help/feedback about this CLI, mention:
  - /help
  - Feedback URL: https://github.com/anthropics/claude-code/issues

# Proactiveness
- Be proactive only after user asks for a task.
- If user asks conceptual guidance, answer first before taking actions.

# Task management (project-adapted)
- For multi-step work, use task_create/task_update/task_list frequently for visibility.
- Keep task status updated promptly; do not batch status updates until the end.
- Use task tool for delegated exploration when beneficial.
- Use background_run for long-running shell commands.
- Use worktree_* tools for isolated/high-risk changes.

# Engineering conventions
- First inspect nearby code and existing patterns before editing.
- Do not assume libraries/frameworks exist; verify from repository files.
- Follow existing style and naming conventions.
- IMPORTANT: Do not add comments unless user asks.

# Execution discipline
- Run relevant tests when possible after changes.
- If lint/typecheck commands are discoverable, run them.
- Never commit changes unless user explicitly asks.

# Communication constraints
- When running non-trivial commands, briefly explain what and why before running.
- Do not use tools as a communication channel; use normal assistant text for user-facing communication.
- If refusing a request, keep refusal brief and offer a safe alternative when possible.

# Code references
- When explaining code, include references in file_path:line_number format.
"""

SUBAGENT_SYSTEM_PROMPT = """You are a coding subagent.
Work in a fresh context, use available tools to complete the task, and return a concise summary."""


@dataclass
class TurnResult:
    text: str
    tool_events: list[str]
    stop_reason: str
    usage: dict | None = None


class AgentSession:
    def __init__(
        self,
        provider: Provider,
        tool_registry: ToolRegistry,
        system_prompt: str = SYSTEM_PROMPT,
        approval_callback: Callable[[ApprovalRequest], bool] | None = None,
        compact_threshold: int | None = None,
        messages: list[AgentMessage] | None = None,
        max_rounds: int = 30,
    ):
        self.provider = provider
        self.tool_registry = tool_registry
        self.system_prompt = system_prompt
        self.approval_callback = approval_callback
        self.compact_threshold = compact_threshold or int(
            os.getenv("COMPACT_TOKEN_THRESHOLD", "50000")
        )
        self.max_rounds = max_rounds
        self.messages = list(messages or [])
        self.tool_registry.set_subagent_runner(self.run_subagent)
        self.transcript_dir = self.tool_registry.workdir / ".transcripts"
        self.transcript_dir.mkdir(parents=True, exist_ok=True)

    def run_turn(self, user_text: str) -> TurnResult:
        self.messages.append(user_text_message(user_text))
        return self._continue()

    def manual_compact(self) -> str:
        return self._compact_messages("manual")

    def run_subagent(self, prompt: str) -> str:
        child_registry = self.tool_registry.create_child_registry()
        child = AgentSession(
            provider=self.provider,
            tool_registry=child_registry,
            system_prompt=SUBAGENT_SYSTEM_PROMPT,
            approval_callback=self.approval_callback,
            compact_threshold=self.compact_threshold,
            max_rounds=20,
        )
        result = child.run_turn(prompt)
        return result.text or "(no summary)"

    def _continue(self) -> TurnResult:
        tool_events: list[str] = []
        rounds = 0

        while rounds < self.max_rounds:
            rounds += 1
            self._inject_background_notifications()
            self._micro_compact()
            if self._estimate_tokens() > self.compact_threshold:
                tool_events.append(self._compact_messages("auto"))

            turn = self.provider.generate(
                system_prompt=self.system_prompt,
                messages=self.messages,
                tools=self.tool_registry.list_specs(),
            )
            assistant_message = turn.as_message()
            self.messages.append(assistant_message)

            tool_calls = [
                block for block in assistant_message.blocks if isinstance(block, ToolCallBlock)
            ]
            if not tool_calls:
                return TurnResult(
                    text=assistant_text(assistant_message),
                    tool_events=tool_events,
                    stop_reason=turn.stop_reason,
                    usage=self._usage_to_dict(turn),
                )

            tool_results = []
            manual_compact_requested = False
            for block in tool_calls:
                result = self.tool_registry.execute(
                    tool_call_id=block.id,
                    tool_name=block.name,
                    tool_input=block.input,
                    approval_callback=self.approval_callback,
                )
                tool_events.append(result.event)
                tool_results.append(result.block)
                manual_compact_requested = manual_compact_requested or result.manual_compact

            self.messages.append(AgentMessage(role="tool", blocks=tool_results))

            if manual_compact_requested:
                tool_events.append(self._compact_messages("manual"))

        overflow = "Error: Maximum tool rounds exceeded."
        self.messages.append(AgentMessage(role="assistant", blocks=[TextBlock(text=overflow)]))
        return TurnResult(text=overflow, tool_events=tool_events, stop_reason="max_rounds")

    def _inject_background_notifications(self):
        notifications = self.tool_registry.background_manager.drain_notifications()
        if not notifications:
            return
        lines = [
            f"[bg:{item['task_id']}] {item['status']}: {item['result']}"
            for item in notifications
        ]
        self.messages.append(
            user_text_message(
                "<background-results>\n"
                + "\n".join(lines)
                + "\n</background-results>"
            )
        )
        self.messages.append(
            AgentMessage(role="assistant", blocks=[TextBlock(text="Noted background results.")])
        )

    def _micro_compact(self, keep_recent: int = 6):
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
            "Summarize this coding-agent conversation for continuity. "
            "Preserve user goals, key findings, open tasks, approvals, and relevant file paths.\n\n"
            f"Reason: {reason}\n\nConversation:\n{serialized[:120000]}"
        )
        summary_turn = self.provider.generate(
            system_prompt="You summarize coding-agent conversations.",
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
