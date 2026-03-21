from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from agent.models import ToolResultBlock, ToolSpec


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
