from __future__ import annotations

from openai import OpenAI

from mvp_agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    ToolSpec,
    Usage,
    message_text,
)
from mvp_agent.providers.base import Provider


class OpenAIProvider(Provider):
    name = "openai"

    def __init__(self, model: str, api_key: str, base_url: str | None = None):
        self.model = model
        self.client = OpenAI(api_key=api_key, base_url=base_url)

    def generate(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=self._convert_messages(system_prompt, messages),
            tools=self._convert_tools(tools) or None,
            tool_choice="auto" if tools else None,
        )
        choice = response.choices[0]
        message = choice.message

        blocks = []
        if message.content:
            blocks.append(TextBlock(text=message.content))
        for tool_call in message.tool_calls or []:
            blocks.append(
                ToolCallBlock(
                    id=tool_call.id,
                    name=tool_call.function.name,
                    input=self._parse_tool_args(tool_call.function.arguments),
                )
            )

        usage = Usage(
            input_tokens=getattr(response.usage, "prompt_tokens", None),
            output_tokens=getattr(response.usage, "completion_tokens", None),
            total_tokens=getattr(response.usage, "total_tokens", None),
        )
        stop_reason = "tool_use" if choice.finish_reason == "tool_calls" else (
            choice.finish_reason or "end_turn"
        )
        return ProviderTurn(blocks=blocks, stop_reason=stop_reason, usage=usage)

    def _convert_tools(self, tools: list[ToolSpec]) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in tools
        ]

    def _convert_messages(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
    ) -> list[dict]:
        converted: list[dict] = [{"role": "system", "content": system_prompt}]
        for message in messages:
            if message.role == "user":
                text = message_text(message)
                if text:
                    converted.append({"role": "user", "content": text})
            elif message.role == "assistant":
                text = message_text(message)
                tool_calls = []
                for block in message.blocks:
                    if isinstance(block, ToolCallBlock):
                        tool_calls.append(
                            {
                                "id": block.id,
                                "type": "function",
                                "function": {
                                    "name": block.name,
                                    "arguments": self._dump_json(block.input),
                                },
                            }
                        )
                if text or tool_calls:
                    payload: dict = {
                        "role": "assistant",
                        "content": text or "",
                    }
                    if tool_calls:
                        payload["tool_calls"] = tool_calls
                    converted.append(payload)
            elif message.role == "tool":
                for block in message.blocks:
                    if isinstance(block, ToolResultBlock):
                        converted.append(
                            {
                                "role": "tool",
                                "tool_call_id": block.tool_call_id,
                                "content": block.content,
                            }
                        )
        return converted

    def _parse_tool_args(self, arguments: str) -> dict:
        try:
            import json

            data = json.loads(arguments or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _dump_json(self, value: dict) -> str:
        import json

        return json.dumps(value, ensure_ascii=False)
