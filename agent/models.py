from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Union


Role = Literal["user", "assistant", "tool"]


@dataclass
class TextBlock:
    text: str


@dataclass
class ToolCallBlock:
    id: str
    name: str
    input: dict[str, Any]
    thought_signature: bytes | None = None


@dataclass
class ToolResultBlock:
    tool_call_id: str
    name: str
    content: str


MessageBlock = Union[TextBlock, ToolCallBlock, ToolResultBlock]


@dataclass
class AgentMessage:
    role: Role
    blocks: list[MessageBlock] = field(default_factory=list)


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


@dataclass
class ProviderTurn:
    blocks: list[MessageBlock]
    stop_reason: str = "end_turn"
    usage: Usage | None = None

    def as_message(self) -> AgentMessage:
        return AgentMessage(role="assistant", blocks=list(self.blocks))


def user_text_message(text: str) -> AgentMessage:
    return AgentMessage(role="user", blocks=[TextBlock(text=text)])


def assistant_text(message: AgentMessage) -> str:
    return "".join(
        block.text for block in message.blocks if isinstance(block, TextBlock)
    ).strip()


def message_text(message: AgentMessage) -> str:
    if message.role == "tool":
        return "\n".join(
            block.content for block in message.blocks if isinstance(block, ToolResultBlock)
        )
    return "".join(
        block.text for block in message.blocks if isinstance(block, TextBlock)
    ).strip()


def message_to_dict(message: AgentMessage) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = []
    for block in message.blocks:
        if isinstance(block, TextBlock):
            blocks.append({"type": "text", "text": block.text})
        elif isinstance(block, ToolCallBlock):
            blocks.append(
                {
                    "type": "tool_call",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                }
            )
        elif isinstance(block, ToolResultBlock):
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_call_id": block.tool_call_id,
                    "name": block.name,
                    "content": block.content,
                }
            )
    return {"role": message.role, "blocks": blocks}
