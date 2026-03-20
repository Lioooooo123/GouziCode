from __future__ import annotations

from abc import ABC, abstractmethod

from mvp_agent.models import AgentMessage, ProviderTurn, ToolSpec


class Provider(ABC):
    name: str
    model: str

    @abstractmethod
    def generate(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        raise NotImplementedError
