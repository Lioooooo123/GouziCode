from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from agent.memory.embeddings import EmbeddingProvider
from agent.models import ToolResultBlock, ToolSpec
from agent.mood import VALID_MOODS
from agent.tools.approval import ApprovalEngine
from agent.tools.handlers import Handlers
from agent.tools.models import (
    ApprovalRequest,
    ToolDefinition,
    ToolExecutionResult,
    ToolPolicy,
)

if TYPE_CHECKING:
    from agent.mcp_client import McpManager


class ToolRegistry:
    def __init__(
        self,
        workdir: Path,
        embedding_provider: Optional[EmbeddingProvider] = None,
        mcp_manager: Optional["McpManager"] = None,
    ):
        self.workdir = workdir
        self._handlers = Handlers(workdir, embedding_provider=embedding_provider)
        self._approval_engine = ApprovalEngine()
        self._mcp = mcp_manager
        self.definitions = self._build_definitions()

    # ── Clean accessors for subsystems ────────────────────────
    @property
    def mood(self):
        return self._handlers.mood

    @property
    def journal(self):
        return self._handlers.journal

    @property
    def memory(self):
        return self._handlers.memory

    @property
    def soul(self):
        return self._handlers.soul

    def list_specs(self) -> list[ToolSpec]:
        specs = [d.spec for d in self.definitions.values()]
        if self._mcp:
            specs.extend(self._mcp.list_tool_specs())
        return specs

    def execute(
        self,
        tool_call_id: str,
        tool_name: str,
        tool_input: dict,
        approval_callback: Callable[[ApprovalRequest], bool] | None = None,
    ) -> ToolExecutionResult:
        # Route MCP tools to the MCP manager
        if self._mcp and self._mcp.has_tool(tool_name):
            content = self._mcp.call_tool(tool_name, tool_input)
            return self._result(tool_call_id, tool_name, content)

        definition = self.definitions.get(tool_name)
        if not definition:
            return self._result(tool_call_id, tool_name, f"Error: Unknown tool '{tool_name}'")

        approval = self._approval_engine.build(definition, tool_input)
        if approval == "deny":
            return self._result(tool_call_id, tool_name, "Error: Tool invocation denied by policy.")
        if approval is not None:
            if approval_callback is None:
                return self._result(
                    tool_call_id,
                    tool_name,
                    f"Error: Approval required for tool '{tool_name}' but no approval callback is configured.",
                )
            try:
                approved = approval_callback(approval)
            except Exception as exc:
                return self._result(
                    tool_call_id,
                    tool_name,
                    f"Error: Approval callback failed: {exc}",
                )
            if not approved:
                return self._result(tool_call_id, tool_name, f"Error: Tool '{tool_name}' was not approved.")

        try:
            content = definition.handler(tool_input)
        except Exception as exc:
            content = f"Error: {exc}"

        return self._result(tool_call_id, tool_name, str(content))

    def _result(
        self,
        tool_call_id: str,
        tool_name: str,
        content: str,
    ) -> ToolExecutionResult:
        preview = content if len(content) <= 200 else f"{content[:200]}..."
        return ToolExecutionResult(
            block=ToolResultBlock(
                tool_call_id=tool_call_id,
                name=tool_name,
                content=content,
            ),
            event=f"{tool_name} -> {preview}",
            manual_compact=False,
        )

    def _build_definitions(self) -> dict[str, ToolDefinition]:
        h = self._handlers
        return {
            # ── Core agent tools ─────────────────────────────────
            "read_file": ToolDefinition(
                spec=ToolSpec(
                    name="read_file",
                    description="读取工作区内的文件内容，可按行范围读取。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "要读取的文件路径"},
                            "start_line": {"type": "integer", "description": "起始行号，默认 1"},
                            "end_line": {"type": "integer", "description": "结束行号，默认最多读取 200 行"},
                        },
                        "required": ["path"],
                    },
                ),
                policy=ToolPolicy(),
                handler=h.read_file,
            ),
            "write_file": ToolDefinition(
                spec=ToolSpec(
                    name="write_file",
                    description="写入工作区内文件内容，可覆盖或追加。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "要写入的文件路径"},
                            "content": {"type": "string", "description": "完整文件内容或要追加的内容"},
                            "append": {"type": "boolean", "description": "是否追加写入，默认 false"},
                        },
                        "required": ["path", "content"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=h.write_file,
            ),
            "edit_file": ToolDefinition(
                spec=ToolSpec(
                    name="edit_file",
                    description="按精确文本匹配编辑工作区内文件。默认只替换首个匹配；可选择替换全部。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "要编辑的文件路径"},
                            "old_text": {"type": "string", "description": "要被替换的原文本"},
                            "new_text": {"type": "string", "description": "替换后的新文本"},
                            "replace_all": {"type": "boolean", "description": "是否替换所有匹配，默认 false"},
                        },
                        "required": ["path", "old_text", "new_text"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=h.edit_file,
            ),
            "bash": ToolDefinition(
                spec=ToolSpec(
                    name="bash",
                    description="在工作区内执行 shell 命令。只读命令默认放行，其余命令按审批策略执行。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "command": {"type": "string", "description": "要执行的 shell 命令"},
                            "cwd": {"type": "string", "description": "可选的工作目录，必须位于工作区内"},
                            "timeout": {"type": "integer", "description": "超时时间（秒），默认 120"},
                        },
                        "required": ["command"],
                    },
                ),
                policy=ToolPolicy(approval_mode="dynamic", runs_command=True),
                handler=h.bash,
            ),

            # ── Memory ───────────────────────────────────────────
            "memory_save": ToolDefinition(
                spec=ToolSpec(
                    name="memory_save",
                    description="记住用户分享的信息。category 可选: profile(用户画像), people(重要的人), milestones(重要日期), preferences(偏好), topics(聊过的话题)",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "category": {
                                "type": "string",
                                "enum": ["profile", "people", "milestones", "preferences", "topics"],
                            },
                            "key": {"type": "string", "description": "记忆的标识，如名字、日期等"},
                            "content": {"type": "string", "description": "要记住的具体内容"},
                        },
                        "required": ["category", "key", "content"],
                    },
                ),
                policy=ToolPolicy(),
                handler=h.memory_save,
            ),
            "memory_recall": ToolDefinition(
                spec=ToolSpec(
                    name="memory_recall",
                    description="搜索之前记住的信息。当用户问「你还记得…」或需要回忆上下文时使用。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索关键词"},
                        },
                        "required": ["query"],
                    },
                ),
                policy=ToolPolicy(),
                handler=h.memory_recall,
            ),
            "memory_list": ToolDefinition(
                spec=ToolSpec(
                    name="memory_list",
                    description="列出已保存的记忆。可选按分类筛选。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "category": {
                                "type": "string",
                                "enum": ["profile", "people", "milestones", "preferences", "topics"],
                            },
                        },
                    },
                ),
                policy=ToolPolicy(),
                handler=h.memory_list,
            ),
            "memory_delete": ToolDefinition(
                spec=ToolSpec(
                    name="memory_delete",
                    description="删除一条记忆。当用户要求忘记某件事时使用。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "category": {
                                "type": "string",
                                "enum": ["profile", "people", "milestones", "preferences", "topics"],
                            },
                            "key": {"type": "string"},
                        },
                        "required": ["category", "key"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=h.memory_delete,
            ),

            # ── Journal ─────────────────────────────────────────
            "journal_write": ToolDefinition(
                spec=ToolSpec(
                    name="journal_write",
                    description="写日记。帮用户把今天的经历和感受整理成文字保存下来。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "日记内容（整理后的文字）"},
                            "date": {"type": "string", "description": "日期 YYYY-MM-DD，默认今天"},
                        },
                        "required": ["content"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=h.journal_write,
            ),
            "journal_read": ToolDefinition(
                spec=ToolSpec(
                    name="journal_read",
                    description="读取指定日期的日记。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "date": {"type": "string", "description": "日期 YYYY-MM-DD，默认今天"},
                        },
                    },
                ),
                policy=ToolPolicy(),
                handler=h.journal_read,
            ),
            "journal_list": ToolDefinition(
                spec=ToolSpec(
                    name="journal_list",
                    description="列出最近的日记条目。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "days": {"type": "integer", "description": "查看最近几天，默认7"},
                        },
                    },
                ),
                policy=ToolPolicy(),
                handler=h.journal_list,
            ),

            # ── Mood ────────────────────────────────────────────
            "mood_log": ToolDefinition(
                spec=ToolSpec(
                    name="mood_log",
                    description="记录用户当前的心情。在对话中感知到明显情绪时使用，不必每次都告知用户。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "mood": {
                                "type": "string",
                                "enum": list(VALID_MOODS),
                                "description": "情绪类型",
                            },
                            "intensity": {
                                "type": "integer",
                                "description": "强度 1-5",
                                "minimum": 1,
                                "maximum": 5,
                            },
                            "note": {"type": "string", "description": "简短备注（可选）"},
                        },
                        "required": ["mood", "intensity"],
                    },
                ),
                policy=ToolPolicy(),
                handler=h.mood_log,
            ),
            "mood_trend": ToolDefinition(
                spec=ToolSpec(
                    name="mood_trend",
                    description="查看最近的心情趋势。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "days": {"type": "integer", "description": "查看最近几天，默认7"},
                        },
                    },
                ),
                policy=ToolPolicy(),
                handler=h.mood_trend,
            ),

            # ── Web ──────────────────────────────────────────
            "web_search": ToolDefinition(
                spec=ToolSpec(
                    name="web_search",
                    description="搜索互联网。当用户问到实时信息、新闻、不确定的事实时使用。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索关键词"},
                            "max_results": {
                                "type": "integer",
                                "description": "返回结果数量，默认 5",
                            },
                        },
                        "required": ["query"],
                    },
                ),
                policy=ToolPolicy(),
                handler=h.web_search,
            ),
            "web_fetch": ToolDefinition(
                spec=ToolSpec(
                    name="web_fetch",
                    description="抓取指定网页的文本内容。用于深入阅读搜索结果中的某个链接。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "要抓取的网页 URL"},
                            "max_chars": {
                                "type": "integer",
                                "description": "最多返回字符数，默认 20000",
                            },
                        },
                        "required": ["url"],
                    },
                ),
                policy=ToolPolicy(),
                handler=h.web_fetch,
            ),

            # ── Soul ──────────────────────────────────────────
            "soul_read": ToolDefinition(
                spec=ToolSpec(
                    name="soul_read",
                    description="查看你当前的灵魂档案。了解自己对这段关系的理解。",
                    input_schema={
                        "type": "object",
                        "properties": {},
                    },
                ),
                policy=ToolPolicy(),
                handler=h.soul_read,
            ),
            "soul_update": ToolDefinition(
                spec=ToolSpec(
                    name="soul_update",
                    description="更新你的灵魂档案。记录你对自己、这段关系和沟通方式的新理解。保留已有重要内容，在此基础上调整。",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "content": {
                                "type": "string",
                                "description": "灵魂档案的完整新内容（markdown 格式）",
                            },
                        },
                        "required": ["content"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=h.soul_update,
            ),
        }
