"""Export conversation, mood, and insights report."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from agent.runtime import AgentSession
from agent.temporal import TemporalEngine
from agent.tools import ToolRegistry


@dataclass
class ExportResult:
    path: str
    content: str


def export_report(
    workdir: Path,
    registry: ToolRegistry,
    session: AgentSession,
    temporal: TemporalEngine | None,
    days: int = 30,
) -> ExportResult:
    now = time.time()
    cutoff = now - max(1, int(days)) * 86400
    export_dir = workdir / ".exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / f"gouzi_report_{time.strftime('%Y%m%d_%H%M%S', time.localtime(now))}.md"

    # Mood
    mood_entries = registry.mood.get_entries(since=cutoff)
    mood_lines = []
    for e in mood_entries[-30:]:
        mood_lines.append(
            f"- {e.get('date', '')} {e.get('mood', '')} ({e.get('intensity', '')}/5) {e.get('note', '')}".strip()
        )
    if not mood_lines:
        mood_lines = ["- 无"]

    # Journal
    since_date = time.strftime("%Y-%m-%d", time.localtime(cutoff))
    journal_entries = registry.journal.get_entries(since_date=since_date)
    journal_lines = []
    for j in journal_entries[-20:]:
        preview = str(j.get("content", "")).replace("\n", " ")[:120]
        journal_lines.append(f"- {j.get('date', '')}: {preview}")
    if not journal_lines:
        journal_lines = ["- 无"]

    # Temporal
    insights_lines = ["- 无"]
    pattern_lines = ["- 无"]
    if temporal is not None:
        insights = temporal.list_insights(limit=20, include_delivered=True)
        if insights:
            insights_lines = [
                f"- [{i.type}] p={i.priority:.2f} {'已触达' if i.delivered else '未触达'}: {i.content}"
                for i in insights
            ]
        patterns = temporal.list_patterns(days=days)
        if patterns:
            pattern_lines = [f"- {p}" for p in patterns]

    # Conversation summary (last 30 messages)
    transcript_lines = []
    for msg in session.messages[-30:]:
        role = msg.role
        text = ""
        for block in msg.blocks:
            if hasattr(block, "text"):
                text += getattr(block, "text", "")
            elif hasattr(block, "content"):
                text += getattr(block, "content", "")
        text = text.replace("\n", " ").strip()
        if not text:
            continue
        transcript_lines.append(f"- [{role}] {text[:220]}")
    if not transcript_lines:
        transcript_lines = ["- 无"]

    soul_text = registry.soul.read()
    if len(soul_text) > 1000:
        soul_text = soul_text[:1000] + "\n\n[...]"

    report = "\n".join(
        [
            "# Gouzi 导出报告",
            "",
            f"- 生成时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))}",
            f"- 覆盖天数: 最近 {days} 天",
            "",
            "## 心情记录",
            *mood_lines,
            "",
            "## 日记摘要",
            *journal_lines,
            "",
            "## 时间洞察",
            *insights_lines,
            "",
            "## 模式总结",
            *pattern_lines,
            "",
            "## 最近对话摘要",
            *transcript_lines,
            "",
            "## SOUL 快照",
            "```markdown",
            soul_text,
            "```",
            "",
        ]
    )

    path.write_text(report, encoding="utf-8")
    return ExportResult(path=str(path), content=report)
