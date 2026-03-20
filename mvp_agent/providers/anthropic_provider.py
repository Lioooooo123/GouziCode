from __future__ import annotations

from anthropic import Anthropic

from mvp_agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    ToolSpec,
    Usage,
)
from mvp_agent.providers.base import Provider


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, model: str, api_key: str, base_url: str | None = None):
        self.model = model
        self.client = Anthropic(api_key=api_key, base_url=base_url)

    def generate(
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
        blocks = []
        for block in response.content:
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

        usage = Usage(
            input_tokens=getattr(response.usage, "input_tokens", None),
            output_tokens=getattr(response.usage, "output_tokens", None),
            total_tokens=(
                (getattr(response.usage, "input_tokens", 0) or 0)
                + (getattr(response.usage, "output_tokens", 0) or 0)
            )
            or None,
        )
        return ProviderTurn(
            blocks=blocks,
            stop_reason=response.stop_reason or "end_turn",
            usage=usage,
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
