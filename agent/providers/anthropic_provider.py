from __future__ import annotations

from typing import Callable

from anthropic import Anthropic

from agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    ToolSpec,
    Usage,
)
from agent.providers.base import ManagedProvider, normalize_stop_reason


class AnthropicProvider(ManagedProvider):
    name = "anthropic"

    def _build_client(self, api_key: str, base_url: str | None = None) -> Anthropic:
        return Anthropic(api_key=api_key, base_url=base_url)

    def _generate_batch(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        response = self.client.messages.create(
            model=self.model,
            system=system_prompt,
            messages=self._convert_messages(messages),
            tools=self._convert_tools(tools),
            max_tokens=8000,
        )
        return ProviderTurn(
            blocks=self._blocks_from_content(response.content),
            stop_reason=normalize_stop_reason(response.stop_reason, tool_call_reason="tool_use"),
            usage=self._parse_usage(response.usage),
        )

    def _generate_streaming(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
        on_token: Callable[[str], None],
    ) -> ProviderTurn:
        with self.client.messages.stream(
            model=self.model,
            system=system_prompt,
            messages=self._convert_messages(messages),
            tools=self._convert_tools(tools),
            max_tokens=8000,
        ) as stream:
            for text_token in stream.text_stream:
                on_token(text_token)
            final = stream.get_final_message()

        return ProviderTurn(
            blocks=self._blocks_from_content(final.content),
            stop_reason=normalize_stop_reason(final.stop_reason, tool_call_reason="tool_use"),
            usage=self._parse_usage(final.usage),
        )

    def _parse_usage(self, usage_obj) -> Usage:
        return Usage(
            input_tokens=getattr(usage_obj, "input_tokens", None),
            output_tokens=getattr(usage_obj, "output_tokens", None),
            total_tokens=(
                (getattr(usage_obj, "input_tokens", 0) or 0)
                + (getattr(usage_obj, "output_tokens", 0) or 0)
            ) or None,
        )

    def _convert_tools(self, tools: list[ToolSpec]) -> list[dict]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in tools
        ]

    def _convert_messages(self, messages: list[AgentMessage]) -> list[dict]:
        converted = []
        for message in messages:
            if message.role == "user":
                content = []
                for block in message.blocks:
                    if isinstance(block, TextBlock):
                        content.append({"type": "text", "text": block.text})
                if content:
                    converted.append({"role": "user", "content": content})
            elif message.role == "assistant":
                content = []
                for block in message.blocks:
                    if isinstance(block, TextBlock):
                        content.append({"type": "text", "text": block.text})
                    elif isinstance(block, ToolCallBlock):
                        content.append(
                            {
                                "type": "tool_use",
                                "id": block.id,
                                "name": block.name,
                                "input": block.input,
                            }
                        )
                if content:
                    converted.append({"role": "assistant", "content": content})
            elif message.role == "tool":
                content = []
                for block in message.blocks:
                    if isinstance(block, ToolResultBlock):
                        content.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": block.tool_call_id,
                                "content": block.content,
                            }
                        )
                if content:
                    converted.append({"role": "user", "content": content})
        return converted

    def _blocks_from_content(self, content) -> list[TextBlock | ToolCallBlock]:
        blocks = []
        for block in content:
            if block.type == "text":
                blocks.append(TextBlock(text=block.text))
            elif block.type == "tool_use":
                blocks.append(
                    ToolCallBlock(
                        id=block.id,
                        name=block.name,
                        input=dict(block.input),
                    )
                )
        return blocks
