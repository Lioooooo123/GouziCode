from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

from agent.models import AgentMessage, ProviderTurn, ToolSpec


class Provider(ABC):
    name: str
    model: str

    def generate(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
        on_token: Callable[[str], None] | None = None,
    ) -> ProviderTurn:
        """Generate a response."""
        raise NotImplementedError

    def set_model(self, model: str) -> None:
        """Switch to a different model (same provider)."""
        raise NotImplementedError

    def set_api_key(self, api_key: str) -> None:
        """Update the API key and re-initialize the client."""
        raise NotImplementedError


class ManagedProvider(Provider, ABC):
    """Base class that centralizes model/key updates and client rebuilds."""

    def __init__(
        self,
        model: str,
        api_key: str,
        *,
        base_url: str | None = None,
    ) -> None:
        self.model = model
        self._api_key = api_key
        self._base_url = base_url
        self.client = self._build_client(api_key=api_key, base_url=base_url)

    def generate(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
        on_token: Callable[[str], None] | None = None,
    ) -> ProviderTurn:
        if on_token is not None:
            return self._generate_streaming(system_prompt, messages, tools, on_token)
        return self._generate_batch(system_prompt, messages, tools)

    def set_model(self, model: str) -> None:
        self.model = model

    def set_api_key(self, api_key: str) -> None:
        self._api_key = api_key
        self.client = self._build_client(api_key=api_key, base_url=self._base_url)

    @abstractmethod
    def _build_client(self, api_key: str, base_url: str | None = None):
        """Create a provider SDK client."""
        raise NotImplementedError

    @abstractmethod
    def _generate_batch(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        raise NotImplementedError

    @abstractmethod
    def _generate_streaming(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
        on_token: Callable[[str], None],
    ) -> ProviderTurn:
        raise NotImplementedError


def normalize_stop_reason(reason: str | None, *, tool_call_reason: str) -> str:
    """Normalize provider-specific stop reasons to the shared runtime contract."""
    if reason == tool_call_reason:
        return "tool_use"
    return reason or "end_turn"
