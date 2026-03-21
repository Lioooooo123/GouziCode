"""REST endpoints for data queries and commands."""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from agent.scenes import SCENE_MODES
from agent.server.models import (
    ExportResponse,
    HealthResponse,
    InsightItem,
    InsightsResponse,
    JournalEntryResponse,
    JournalListResponse,
    MemoryListResponse,
    ModelInfo,
    ModelsResponse,
    MoodLogRequest,
    MoodLogResponse,
    MoodResponse,
    MoodTrendPoint,
    MoodTrendSeriesResponse,
    PatternsResponse,
    SoulResponse,
    StatusResponse,
    SwitchModelRequest,
    SwitchModeRequest,
)

router = APIRouter(prefix="/api")


def _holder():
    """Dependency — overridden by app.py at startup."""
    raise RuntimeError("SessionHolder not initialized")


# ── Health ────────────────────────────────────────────────────

@router.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse()


# ── Status ────────────────────────────────────────────────────

@router.get("/status", response_model=StatusResponse)
async def status(holder=Depends(_holder)):
    session = holder.session
    return StatusResponse(
        message_count=len(session.messages),
        model_provider=holder.provider.name,
        model_id=holder.provider.model,
        approx_tokens=session._estimate_tokens(),
    )


# ── Mood ──────────────────────────────────────────────────────

@router.get("/mood", response_model=MoodResponse)
async def mood_trend(days: int = 7, holder=Depends(_holder)):
    trend = holder.registry.mood.trend(days=days)
    return MoodResponse(trend=trend)


@router.get("/mood/entries", response_model=MoodTrendSeriesResponse)
async def mood_entries(days: int = 30, holder=Depends(_holder)):
    since = time.time() - max(1, min(days, 365)) * 86400
    rows = holder.registry.mood.get_entries(since=since)
    negative = {"sad", "anxious", "angry", "lonely", "tired"}
    by_date: dict[str, list[dict]] = {}
    for e in rows:
        d = str(e.get("date", ""))
        if not d:
            continue
        by_date.setdefault(d, []).append(e)

    points: list[MoodTrendPoint] = []
    for d in sorted(by_date.keys()):
        items = by_date[d]
        count = len(items)
        if count <= 0:
            continue
        avg_intensity = sum(float(x.get("intensity", 1)) for x in items) / count
        neg_count = sum(1 for x in items if str(x.get("mood", "")) in negative)
        points.append(
            MoodTrendPoint(
                date=d,
                avg_intensity=round(avg_intensity, 3),
                negative_ratio=round(neg_count / count, 3),
                count=count,
            )
        )
    return MoodTrendSeriesResponse(points=points)


@router.post("/mood/log", response_model=MoodLogResponse)
async def mood_log(req: MoodLogRequest, holder=Depends(_holder)):
    try:
        msg = holder.registry.mood.log(
            mood=req.mood,
            intensity=req.intensity,
            note=req.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    holder.mark_user_activity()
    return MoodLogResponse(message=msg)


# ── Journal ───────────────────────────────────────────────────

@router.get("/journal", response_model=JournalListResponse)
async def journal_list(days: int = 7, holder=Depends(_holder)):
    entries = holder.registry.journal.list_entries(days=days)
    return JournalListResponse(entries=entries)


@router.get("/journal/{date}", response_model=JournalEntryResponse)
async def journal_entry(date: str, holder=Depends(_holder)):
    content = holder.registry.journal.read(date=date)
    return JournalEntryResponse(date=date, content=content)


# ── Memory ────────────────────────────────────────────────────

@router.get("/memory", response_model=MemoryListResponse)
async def memory_list(category: Optional[str] = None, holder=Depends(_holder)):
    memories = holder.registry.memory.list_memories(category=category)
    return MemoryListResponse(memories=memories)


# ── Soul ──────────────────────────────────────────────────────

@router.get("/soul", response_model=SoulResponse)
async def soul(holder=Depends(_holder)):
    content = holder.registry.soul.read()
    return SoulResponse(content=content)


# ── Temporal Insights ───────────────────────────────────────────────

@router.get("/insights", response_model=InsightsResponse)
async def insights(limit: int = 20, undelivered: bool = False, holder=Depends(_holder)):
    temporal = holder.temporal
    if temporal is None:
        return InsightsResponse(insights=[])
    rows = temporal.list_insights(
        limit=max(1, min(limit, 100)),
        include_delivered=not undelivered,
    )
    items = [
        InsightItem(
            id=int(r.id or 0),
            type=r.type,
            priority=r.priority,
            content=r.content,
            created_at=r.created_at,
            delivered=r.delivered,
        )
        for r in rows
        if r.id is not None
    ]
    return InsightsResponse(insights=items)


@router.get("/patterns", response_model=PatternsResponse)
async def patterns(days: int = 30, holder=Depends(_holder)):
    temporal = holder.temporal
    if temporal is None:
        return PatternsResponse(patterns=[])
    items = temporal.list_patterns(days=max(1, min(days, 365)))
    return PatternsResponse(patterns=items)


# ── Export ─────────────────────────────────────────────────────────

@router.get("/export", response_model=ExportResponse)
async def export(days: int = 30, holder=Depends(_holder)):
    try:
        result = holder.export_report(days=max(1, min(days, 365)))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return ExportResponse(path=result.path, content=result.content)


# ── Models ────────────────────────────────────────────────────

@router.get("/models", response_model=ModelsResponse)
async def models(holder=Depends(_holder)):
    items = [ModelInfo(**m) for m in holder.list_models()]
    return ModelsResponse(models=items)


@router.post("/model")
async def switch_model(req: SwitchModelRequest, holder=Depends(_holder)):
    try:
        desc = holder.switch_model(req.spec)
        return {"ok": True, "model": desc}
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── Mode ──────────────────────────────────────────────────────

@router.get("/modes")
async def list_modes():
    return {"modes": SCENE_MODES}


@router.post("/mode")
async def switch_mode(req: SwitchModeRequest, holder=Depends(_holder)):
    if holder.switch_mode(req.name):
        return {"ok": True, "mode": req.name}
    raise HTTPException(status_code=400, detail=f"未知模式「{req.name}」")
