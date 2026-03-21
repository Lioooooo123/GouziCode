from __future__ import annotations

import json
from typing import Callable

from openai import OpenAI

from agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    ToolSpec,
    Usage,
    message_text,
)
from agent.providers.base import ManagedProvider, normalize_stop_reason


class OpenAIProvider(ManagedProvider):
    name = "openai"

    def _build_client(self, api_key: str, base_url: str | None = None) -> OpenAI:
        return OpenAI(api_key=api_key, base_url=base_url)

    def _generate_batch(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        response = self.client.chat.completions.create(**self._build_request(system_prompt, messages, tools))
        choice = response.choices[0]
        return ProviderTurn(
            blocks=self._message_to_blocks(choice.message),
            stop_reason=normalize_stop_reason(choice.finish_reason, tool_call_reason="tool_calls"),
            usage=self._parse_usage(getattr(response, "usage", None)),
        )

    def _generate_streaming(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
        on_token: Callable[[str], None],
    ) -> ProviderTurn:
        request = self._build_request(system_prompt, messages, tools)
        stream = self.client.chat.completions.create(
            **request,
            stream=True,
            stream_options={"include_usage": True},
        )

        text_acc = ""
        tool_calls_acc: dict[int, dict] = {}
        finish_reason = "end_turn"
        usage_obj = None

        for chunk in stream:
            if chunk.usage:
                usage_obj = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            finish_reason = chunk.choices[0].finish_reason or finish_reason
            if delta.content:
                on_token(delta.content)
                text_acc += delta.content
            for tc in delta.tool_calls or []:
                idx = tc.index
                if idx not in tool_calls_acc:
                    tool_calls_acc[idx] = {"id": "", "name": "", "arguments": ""}
                if tc.id:
                    tool_calls_acc[idx]["id"] = tc.id
                if tc.function and tc.function.name:
                    tool_calls_acc[idx]["name"] = tc.function.name
                if tc.function and tc.function.arguments:
                    tool_calls_acc[idx]["arguments"] += tc.function.arguments

        return ProviderTurn(
            blocks=self._stream_accumulator_to_blocks(text_acc, tool_calls_acc),
            stop_reason=normalize_stop_reason(finish_reason, tool_call_reason="tool_calls"),
            usage=self._parse_usage(usage_obj),
        )

    def _build_request(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> dict:
        return {
            "model": self.model,
            "messages": self._convert_messages(system_prompt, messages),
            "tools": self._convert_tools(tools) or None,
            "tool_choice": "auto" if tools else None,
        }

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
                                    "arguments": json.dumps(block.input, ensure_ascii=False),
                                },
                            }
                        )
                if text or tool_calls:
                    payload: dict = {"role": "assistant", "content": text or ""}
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

    def _message_to_blocks(self, message) -> list[TextBlock | ToolCallBlock]:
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
        return blocks

    def _stream_accumulator_to_blocks(
        self,
        text_acc: str,
        tool_calls_acc: dict[int, dict],
    ) -> list[TextBlock | ToolCallBlock]:
        blocks = []
        if text_acc:
            blocks.append(TextBlock(text=text_acc))
        for _idx, tc in sorted(tool_calls_acc.items()):
            blocks.append(
                ToolCallBlock(
                    id=tc["id"],
                    name=tc["name"],
                    input=self._parse_tool_args(tc["arguments"]),
                )
            )
        return blocks

    def _parse_usage(self, usage_obj) -> Usage:
        return Usage(
            input_tokens=getattr(usage_obj, "prompt_tokens", None),
            output_tokens=getattr(usage_obj, "completion_tokens", None),
            total_tokens=getattr(usage_obj, "total_tokens", None),
        )

    def _parse_tool_args(self, arguments: str) -> dict:
        try:
            data = json.loads(arguments or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
