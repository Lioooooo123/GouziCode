"""Pydantic models for API request / response / WebSocket messages."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel


# ── WebSocket: client → server ────────────────────────────────────────

class WsClientMessage(BaseModel):
    type: Literal["message", "approval_response", "command"]


class WsChatMessage(WsClientMessage):
    type: Literal["message"] = "message"
    text: str


class WsApprovalResponse(WsClientMessage):
    type: Literal["approval_response"] = "approval_response"
    request_id: str
    approved: bool


class WsCommand(WsClientMessage):
    type: Literal["command"] = "command"
    name: str
    args: dict[str, Any] = {}


# ── WebSocket: server → client ────────────────────────────────────────

class WsToken(BaseModel):
    type: Literal["token"] = "token"
    text: str


class WsTurnComplete(BaseModel):
    type: Literal["turn_complete"] = "turn_complete"
    text: str
    tool_events: list[str] = []
    usage: Optional[dict[str, Any]] = None


class WsApprovalRequest(BaseModel):
    type: Literal["approval_request"] = "approval_request"
    request_id: str
    tool_name: str
    summary: str
    details: str


class WsProactive(BaseModel):
    type: Literal["proactive"] = "proactive"
    text: str
    source: str = ""


class WsError(BaseModel):
    type: Literal["error"] = "error"
    message: str


# ── REST responses ────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str = "ok"


class StatusResponse(BaseModel):
    message_count: int
    model_provider: str
    model_id: str
    approx_tokens: int


class ModelInfo(BaseModel):
    display_name: str
    provider: str
    model_id: str
    active: bool = False


class ModelsResponse(BaseModel):
    models: list[ModelInfo]


class SwitchModelRequest(BaseModel):
    spec: str


class SwitchModeRequest(BaseModel):
    name: str


class MoodResponse(BaseModel):
    trend: str


class MoodTrendPoint(BaseModel):
    date: str
    avg_intensity: float
    negative_ratio: float
    count: int


class MoodTrendSeriesResponse(BaseModel):
    points: list[MoodTrendPoint]


class MoodLogRequest(BaseModel):
    mood: str
    intensity: int
    note: str = ""


class MoodLogResponse(BaseModel):
    ok: bool = True
    message: str


class JournalListResponse(BaseModel):
    entries: str


class JournalEntryResponse(BaseModel):
    date: str
    content: str


class MemoryListResponse(BaseModel):
    memories: str


class SoulResponse(BaseModel):
    content: str


class InsightItem(BaseModel):
    id: int
    type: str
    priority: float
    content: str
    created_at: float
    delivered: bool


class InsightsResponse(BaseModel):
    insights: list[InsightItem]


class PatternsResponse(BaseModel):
    patterns: list[str]


class ExportResponse(BaseModel):
    ok: bool = True
    path: str
    content: str
