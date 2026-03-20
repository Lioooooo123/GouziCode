from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from mvp_agent.runtime import AgentSession, SYSTEM_PROMPT
from mvp_agent.tools import ApprovalRequest, ToolRegistry
from mvp_agent.providers.base import Provider


@dataclass
class TurnResult:
    text: str
    tool_events: list[str]


class AgentLoop:
    def __init__(
        self,
        provider: Provider,
        tool_registry: ToolRegistry,
        system_prompt: str = SYSTEM_PROMPT,
        approval_callback: Callable[[ApprovalRequest], bool] | None = None,
    ):
        self.session = AgentSession(
            provider=provider,
            tool_registry=tool_registry,
            system_prompt=system_prompt,
            approval_callback=approval_callback,
        )

    def run_turn(self, user_text: str) -> TurnResult:
        result = self.session.run_turn(user_text)
        return TurnResult(text=result.text, tool_events=result.tool_events)
