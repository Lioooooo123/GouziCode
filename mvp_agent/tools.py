from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mvp_agent.background import BackgroundManager
from mvp_agent.models import ToolResultBlock, ToolSpec
from mvp_agent.tasks import TaskManager
from mvp_agent.worktree import WorktreeManager


@dataclass
class ApprovalRequest:
    tool_name: str
    summary: str
    details: str
    tool_input: dict


@dataclass
class ToolPolicy:
    approval_mode: str = "auto"
    writes_files: bool = False
    runs_command: bool = False
    dangerous: bool = False


@dataclass
class ToolDefinition:
    spec: ToolSpec
    policy: ToolPolicy
    handler: Callable[[dict], str]


@dataclass
class ToolExecutionResult:
    block: ToolResultBlock
    event: str
    manual_compact: bool = False


class ToolRegistry:
    def __init__(
        self,
        workdir: Path,
        task_manager: TaskManager | None = None,
        background_manager: BackgroundManager | None = None,
        worktree_manager: WorktreeManager | None = None,
        allow_subagent: bool = True,
    ):
        self.workdir = workdir
        self.task_manager = task_manager or TaskManager(workdir / ".tasks")
        self.background_manager = background_manager or BackgroundManager()
        self.worktree_manager = worktree_manager or WorktreeManager(
            workdir=workdir,
            task_manager=self.task_manager,
        )
        self.allow_subagent = allow_subagent
        self._subagent_runner: Callable[[str], str] | None = None
        self.definitions = self._build_definitions()

    def set_subagent_runner(self, runner: Callable[[str], str]):
        self._subagent_runner = runner

    def create_child_registry(self) -> ToolRegistry:
        child = ToolRegistry(
            workdir=self.workdir,
            task_manager=self.task_manager,
            background_manager=self.background_manager,
            worktree_manager=self.worktree_manager,
            allow_subagent=False,
        )
        return child

    def list_specs(self) -> list[ToolSpec]:
        specs = []
        for name, definition in self.definitions.items():
            if name == "task" and not self.allow_subagent:
                continue
            specs.append(definition.spec)
        return specs

    def execute(
        self,
        tool_call_id: str,
        tool_name: str,
        tool_input: dict,
        approval_callback: Callable[[ApprovalRequest], bool] | None = None,
    ) -> ToolExecutionResult:
        definition = self.definitions.get(tool_name)
        if not definition or (tool_name == "task" and not self.allow_subagent):
            return self._result(tool_call_id, tool_name, f"Error: Unknown tool '{tool_name}'")

        try:
            approval_request = self._build_approval_request(definition, tool_input)
            if approval_request == "deny":
                return self._result(
                    tool_call_id,
                    tool_name,
                    f"Error: Dangerous action blocked for '{tool_name}'",
                )
            if isinstance(approval_request, ApprovalRequest):
                approved = approval_callback(approval_request) if approval_callback else False
                if not approved:
                    return self._result(
                        tool_call_id,
                        tool_name,
                        "Error: User denied approval",
                    )
            content = definition.handler(tool_input)
        except Exception as exc:
            content = f"Error: {exc}"

        manual_compact = tool_name == "compact" and not str(content).startswith("Error:")
        return self._result(tool_call_id, tool_name, str(content), manual_compact=manual_compact)

    def _result(
        self,
        tool_call_id: str,
        tool_name: str,
        content: str,
        manual_compact: bool = False,
    ) -> ToolExecutionResult:
        preview = content if len(content) <= 200 else f"{content[:200]}..."
        return ToolExecutionResult(
            block=ToolResultBlock(
                tool_call_id=tool_call_id,
                name=tool_name,
                content=content,
            ),
            event=f"{tool_name} -> {preview}",
            manual_compact=manual_compact,
        )

    def _build_definitions(self) -> dict[str, ToolDefinition]:
        definitions = {
            "bash": ToolDefinition(
                spec=ToolSpec(
                    name="bash",
                    description="Run a shell command in the current workspace.",
                    input_schema={
                        "type": "object",
                        "properties": {"command": {"type": "string"}},
                        "required": ["command"],
                    },
                ),
                policy=ToolPolicy(approval_mode="dynamic", runs_command=True),
                handler=lambda data: self._run_bash(str(data["command"])),
            ),
            "read_file": ToolDefinition(
                spec=ToolSpec(
                    name="read_file",
                    description="Read a file from the current workspace.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                        "required": ["path"],
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self._run_read(str(data["path"]), data.get("limit")),
            ),
            "write_file": ToolDefinition(
                spec=ToolSpec(
                    name="write_file",
                    description="Write a file in the current workspace.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=lambda data: self._run_write(
                    str(data["path"]),
                    str(data["content"]),
                ),
            ),
            "edit_file": ToolDefinition(
                spec=ToolSpec(
                    name="edit_file",
                    description="Replace exact text in a file.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"},
                        },
                        "required": ["path", "old_text", "new_text"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", writes_files=True),
                handler=lambda data: self._run_edit(
                    str(data["path"]),
                    str(data["old_text"]),
                    str(data["new_text"]),
                ),
            ),
            "task_create": ToolDefinition(
                spec=ToolSpec(
                    name="task_create",
                    description="Create a persistent task in the workspace task board.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "subject": {"type": "string"},
                            "description": {"type": "string"},
                        },
                        "required": ["subject"],
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self.task_manager.create(
                    str(data["subject"]),
                    str(data.get("description", "")),
                ),
            ),
            "task_get": ToolDefinition(
                spec=ToolSpec(
                    name="task_get",
                    description="Get a task by ID.",
                    input_schema={
                        "type": "object",
                        "properties": {"task_id": {"type": "integer"}},
                        "required": ["task_id"],
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self.task_manager.get(int(data["task_id"])),
            ),
            "task_update": ToolDefinition(
                spec=ToolSpec(
                    name="task_update",
                    description="Update a task status or dependencies.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "task_id": {"type": "integer"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed"],
                            },
                            "addBlockedBy": {
                                "type": "array",
                                "items": {"type": "integer"},
                            },
                            "addBlocks": {
                                "type": "array",
                                "items": {"type": "integer"},
                            },
                        },
                        "required": ["task_id"],
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self.task_manager.update(
                    int(data["task_id"]),
                    status=data.get("status"),
                    add_blocked_by=data.get("addBlockedBy"),
                    add_blocks=data.get("addBlocks"),
                ),
            ),
            "task_list": ToolDefinition(
                spec=ToolSpec(
                    name="task_list",
                    description="List all persistent tasks.",
                    input_schema={"type": "object", "properties": {}},
                ),
                policy=ToolPolicy(),
                handler=lambda _data: self.task_manager.list_all(),
            ),
            "background_run": ToolDefinition(
                spec=ToolSpec(
                    name="background_run",
                    description="Run a long shell command in the background.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "timeout": {"type": "integer"},
                        },
                        "required": ["command"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", runs_command=True),
                handler=lambda data: self.background_manager.run(
                    str(data["command"]),
                    cwd=self.workdir,
                    timeout=int(data.get("timeout", 300)),
                ),
            ),
            "check_background": ToolDefinition(
                spec=ToolSpec(
                    name="check_background",
                    description="Check background task status. Omit task_id to list all.",
                    input_schema={
                        "type": "object",
                        "properties": {"task_id": {"type": "string"}},
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self.background_manager.check(data.get("task_id")),
            ),
            "compact": ToolDefinition(
                spec=ToolSpec(
                    name="compact",
                    description="Request manual context compaction.",
                    input_schema={"type": "object", "properties": {}},
                ),
                policy=ToolPolicy(),
                handler=lambda _data: "Manual compaction requested.",
            ),
            "task": ToolDefinition(
                spec=ToolSpec(
                    name="task",
                    description="Spawn a subagent with fresh context and return only its summary.",
                    input_schema={
                        "type": "object",
                        "properties": {"prompt": {"type": "string"}},
                        "required": ["prompt"],
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self._run_subagent(str(data["prompt"])),
            ),
            "worktree_create": ToolDefinition(
                spec=ToolSpec(
                    name="worktree_create",
                    description="Create a git worktree bound to a task.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "task_id": {"type": "integer"},
                            "name": {"type": "string"},
                        },
                        "required": ["task_id", "name"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", runs_command=True),
                handler=lambda data: self.worktree_manager.create(
                    int(data["task_id"]),
                    str(data["name"]),
                ),
            ),
            "worktree_run": ToolDefinition(
                spec=ToolSpec(
                    name="worktree_run",
                    description="Run a shell command inside a named worktree.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "command": {"type": "string"},
                        },
                        "required": ["name", "command"],
                    },
                ),
                policy=ToolPolicy(approval_mode="dynamic", runs_command=True),
                handler=lambda data: self.worktree_manager.run(
                    str(data["name"]),
                    str(data["command"]),
                ),
            ),
            "worktree_list": ToolDefinition(
                spec=ToolSpec(
                    name="worktree_list",
                    description="List worktrees in the current repository.",
                    input_schema={"type": "object", "properties": {}},
                ),
                policy=ToolPolicy(),
                handler=lambda _data: self.worktree_manager.list_all(),
            ),
            "worktree_keep": ToolDefinition(
                spec=ToolSpec(
                    name="worktree_keep",
                    description="Keep a worktree for later use.",
                    input_schema={
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                        "required": ["name"],
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self.worktree_manager.keep(str(data["name"])),
            ),
            "worktree_remove": ToolDefinition(
                spec=ToolSpec(
                    name="worktree_remove",
                    description="Remove a worktree and optionally complete its task.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "complete_task": {"type": "boolean"},
                        },
                        "required": ["name"],
                    },
                ),
                policy=ToolPolicy(approval_mode="always", runs_command=True),
                handler=lambda data: self.worktree_manager.remove(
                    str(data["name"]),
                    complete_task=bool(data.get("complete_task", True)),
                ),
            ),
            "worktree_events": ToolDefinition(
                spec=ToolSpec(
                    name="worktree_events",
                    description="Inspect recent worktree lifecycle events.",
                    input_schema={
                        "type": "object",
                        "properties": {"limit": {"type": "integer"}},
                    },
                ),
                policy=ToolPolicy(),
                handler=lambda data: self.worktree_manager.events(int(data.get("limit", 20))),
            ),
        }
        return definitions

    def _run_subagent(self, prompt: str) -> str:
        if not self._subagent_runner:
            raise RuntimeError("Subagent runner is not configured")
        return self._subagent_runner(prompt)

    def _safe_path(self, path_str: str) -> Path:
        path = (self.workdir / path_str).resolve()
        try:
            path.relative_to(self.workdir)
        except ValueError:
            raise ValueError(f"Path escapes workspace: {path_str}")
        return path

    def _run_bash(self, command: str) -> str:
        result = subprocess.run(
            command,
            shell=True,
            cwd=self.workdir,
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = (result.stdout + result.stderr).strip() or "(no output)"
        if result.returncode != 0:
            output = f"[exit {result.returncode}]\n{output}"
        return output[:50000]

    def _run_read(self, path_str: str, limit: int | None = None) -> str:
        lines = self._safe_path(path_str).read_text(encoding="utf-8").splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit} more lines)"]
        return "\n".join(lines)[:50000]

    def _run_write(self, path_str: str, content: str) -> str:
        path = self._safe_path(path_str)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} bytes to {path_str}"

    def _run_edit(self, path_str: str, old_text: str, new_text: str) -> str:
        path = self._safe_path(path_str)
        content = path.read_text(encoding="utf-8")
        if old_text not in content:
            return f"Error: Text not found in {path_str}"
        path.write_text(content.replace(old_text, new_text, 1), encoding="utf-8")
        return f"Edited {path_str}"

    def _build_approval_request(
        self,
        definition: ToolDefinition,
        tool_input: dict,
    ) -> ApprovalRequest | str | None:
        mode = definition.policy.approval_mode
        if mode == "auto":
            return None
        if mode == "always":
            return self._make_request(definition.spec.name, tool_input)
        if mode == "dynamic":
            command = str(tool_input.get("command", ""))
            if self._is_dangerous_command(command):
                return "deny"
            if self._is_readonly_command(command):
                return None
            return self._make_request(definition.spec.name, tool_input)
        return None

    def _make_request(self, tool_name: str, tool_input: dict) -> ApprovalRequest:
        if tool_name in {"write_file", "edit_file"}:
            path = tool_input.get("path", "")
            summary = f"Allow {tool_name} on {path}?"
            details = json.dumps(tool_input, ensure_ascii=False, indent=2)[:1200]
        elif tool_name in {"bash", "background_run", "worktree_run"}:
            command = tool_input.get("command", "")
            summary = f"Allow command execution via {tool_name}?"
            details = str(command)
        elif tool_name in {"worktree_create", "worktree_remove"}:
            summary = f"Allow {tool_name}?"
            details = json.dumps(tool_input, ensure_ascii=False, indent=2)
        else:
            summary = f"Allow {tool_name}?"
            details = json.dumps(tool_input, ensure_ascii=False, indent=2)
        return ApprovalRequest(
            tool_name=tool_name,
            summary=summary,
            details=details,
            tool_input=tool_input,
        )

    def _is_dangerous_command(self, command: str) -> bool:
        lowered = command.lower()
        dangerous_tokens = [
            "rm -rf /",
            "sudo ",
            " shutdown",
            "reboot",
            "mkfs",
            "dd ",
            "> /dev/",
            ">/dev/",
        ]
        return any(token in lowered for token in dangerous_tokens)

    def _is_readonly_command(self, command: str) -> bool:
        if not command.strip():
            return False
        if re.search(r"[|;&><`]", command) or "$(" in command:
            return False
        try:
            tokens = shlex.split(command)
        except ValueError:
            return False
        if not tokens:
            return False
        cmd = tokens[0]
        if cmd in {"pwd", "ls", "rg", "cat"}:
            return True
        if cmd == "sed":
            return self._is_readonly_sed(tokens)
        if cmd == "find":
            return self._is_readonly_find(tokens)
        if cmd == "git" and len(tokens) >= 2 and tokens[1] in {"status", "diff", "log", "show"}:
            return True
        return False

    def _is_readonly_sed(self, tokens: list[str]) -> bool:
        for token in tokens[1:]:
            if token == "-i" or token.startswith("-i") or token.startswith("--in-place"):
                return False
        return True

    def _is_readonly_find(self, tokens: list[str]) -> bool:
        write_flags = {
            "-delete",
            "-exec",
            "-execdir",
            "-ok",
            "-okdir",
            "-fprint",
            "-fprint0",
            "-fprintf",
            "-fls",
        }
        for token in tokens[1:]:
            if token in write_flags:
                return False
        return True
