from __future__ import annotations

import uuid
from typing import Callable

from google import genai
from google.genai import types

from agent.models import (
    AgentMessage,
    ProviderTurn,
    TextBlock,
    ToolCallBlock,
    ToolResultBlock,
    ToolSpec,
    Usage,
)
from agent.providers.base import ManagedProvider


class GeminiProvider(ManagedProvider):
    name = "gemini"

    def _build_client(self, api_key: str, base_url: str | None = None):
        return genai.Client(api_key=api_key)

    def _generate_batch(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        response = self.client.models.generate_content(
            model=self.model,
            contents=self._convert_messages(messages),
            config=self._build_config(system_prompt, tools),
        )
        return self._parse_response(response)

    def _generate_streaming(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
        on_token: Callable[[str], None],
    ) -> ProviderTurn:
        stream = self.client.models.generate_content_stream(
            model=self.model,
            contents=self._convert_messages(messages),
            config=self._build_config(system_prompt, tools),
        )

        all_parts = []
        usage_metadata = None
        for chunk in stream:
            usage_metadata = getattr(chunk, "usage_metadata", None) or usage_metadata
            try:
                parts = chunk.candidates[0].content.parts or []
            except (IndexError, AttributeError):
                parts = []
            for part in parts:
                all_parts.append(part)
                text = getattr(part, "text", None)
                if text:
                    on_token(text)

        blocks = self._parts_to_blocks(all_parts)
        return ProviderTurn(
            blocks=blocks,
            stop_reason=self._infer_stop_reason(blocks),
            usage=self._usage_from_metadata(usage_metadata),
        )

    def _parse_response(self, response) -> ProviderTurn:
        try:
            content = response.candidates[0].content
        except (IndexError, AttributeError):
            return ProviderTurn(blocks=[], stop_reason="end_turn")

        blocks = self._parts_to_blocks(getattr(content, "parts", []) or [])
        return ProviderTurn(
            blocks=blocks,
            stop_reason=self._infer_stop_reason(blocks),
            usage=self._usage_from_metadata(getattr(response, "usage_metadata", None)),
        )

    def _build_config(
        self,
        system_prompt: str,
        tools: list[ToolSpec],
    ) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=self._convert_tools(tools),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    def _convert_tools(self, tools: list[ToolSpec]) -> list[types.Tool]:
        if not tools:
            return []
        declarations = [
            types.FunctionDeclaration(
                name=tool.name,
                description=tool.description,
                parameters_json_schema=tool.input_schema,
            )
            for tool in tools
        ]
        return [types.Tool(function_declarations=declarations)]

    def _convert_messages(self, messages: list[AgentMessage]) -> list[types.Content]:
        converted = []
        for message in messages:
            parts = []
            if message.role == "user":
                for block in message.blocks:
                    if isinstance(block, TextBlock):
                        parts.append(types.Part(text=block.text))
                if parts:
                    converted.append(types.Content(role="user", parts=parts))
            elif message.role == "assistant":
                for block in message.blocks:
                    if isinstance(block, TextBlock):
                        parts.append(types.Part(text=block.text))
                    elif isinstance(block, ToolCallBlock):
                        parts.append(
                            types.Part(
                                functionCall=types.FunctionCall(
                                    id=block.id,
                                    name=block.name,
                                    args=block.input,
                                ),
                                thoughtSignature=block.thought_signature,
                            )
                        )
                if parts:
                    converted.append(types.Content(role="model", parts=parts))
            elif message.role == "tool":
                for block in message.blocks:
                    if isinstance(block, ToolResultBlock):
                        parts.append(
                            types.Part(
                                functionResponse=types.FunctionResponse(
                                    id=block.tool_call_id,
                                    name=block.name,
                                    response={"content": block.content},
                                )
                            )
                        )
                if parts:
                    converted.append(types.Content(role="user", parts=parts))
        return converted

    def _parts_to_blocks(self, parts) -> list[TextBlock | ToolCallBlock]:
        blocks = []
        for part in parts:
            text = getattr(part, "text", None)
            if text:
                blocks.append(TextBlock(text=text))
            function_call = getattr(part, "function_call", None)
            if function_call:
                blocks.append(
                    ToolCallBlock(
                        id=function_call.id or str(uuid.uuid4())[:8],
                        name=function_call.name,
                        input=dict(function_call.args or {}),
                        thought_signature=(
                            getattr(part, "thought_signature", None)
                            or getattr(part, "thoughtSignature", None)
                        ),
                    )
                )
        return blocks

    def _usage_from_metadata(self, usage_metadata) -> Usage:
        return Usage(
            input_tokens=getattr(usage_metadata, "prompt_token_count", None) if usage_metadata else None,
            output_tokens=getattr(usage_metadata, "candidates_token_count", None) if usage_metadata else None,
            total_tokens=getattr(usage_metadata, "total_token_count", None) if usage_metadata else None,
        )

    def _infer_stop_reason(self, blocks: list[TextBlock | ToolCallBlock]) -> str:
        return "tool_use" if any(isinstance(block, ToolCallBlock) for block in blocks) else "end_turn"
