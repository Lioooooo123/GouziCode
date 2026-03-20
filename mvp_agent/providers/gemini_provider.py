from __future__ import annotations

import uuid

from google import genai
from google.genai import types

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


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, model: str, api_key: str):
        self.model = model
        self.client = genai.Client(api_key=api_key)

    def generate(
        self,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> ProviderTurn:
        response = self.client.models.generate_content(
            model=self.model,
            contents=self._convert_messages(messages),
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                tools=self._convert_tools(tools),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=True
                ),
            ),
        )
        content = response.candidates[0].content
        blocks = []
        for part in getattr(content, "parts", []) or []:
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

        usage = Usage(
            input_tokens=getattr(response.usage_metadata, "prompt_token_count", None),
            output_tokens=getattr(response.usage_metadata, "candidates_token_count", None),
            total_tokens=getattr(response.usage_metadata, "total_token_count", None),
        )
        stop_reason = "tool_use" if any(isinstance(block, ToolCallBlock) for block in blocks) else "end_turn"
        return ProviderTurn(blocks=blocks, stop_reason=stop_reason, usage=usage)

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
                    converted.append(types.Content(role="tool", parts=parts))
        return converted
