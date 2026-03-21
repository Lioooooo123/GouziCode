from __future__ import annotations

import json
import re
import shlex

from agent.tools.models import ApprovalRequest, ToolDefinition


class ApprovalEngine:
    """Determines whether a tool invocation requires human approval."""

    def build(
        self,
        definition: ToolDefinition,
        tool_input: dict,
    ) -> ApprovalRequest | str | None:
        """Return None (auto-approve), 'deny' (block), or ApprovalRequest (ask)."""
        mode = definition.policy.approval_mode
        if mode == "auto":
            return None
        if mode == "always":
            return self._make_request(definition.spec.name, tool_input)
        if mode == "dynamic":
            command = str(tool_input.get("command", ""))
            if self.is_dangerous_command(command):
                return "deny"
            if self.is_readonly_command(command):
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

    def is_dangerous_command(self, command: str) -> bool:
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

    def is_readonly_command(self, command: str) -> bool:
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
