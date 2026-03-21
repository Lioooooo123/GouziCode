"""Temporal empathy engine for pattern detection and insight generation.

Stores insights/follow-ups in SQLite and provides context blocks for
runtime prompt injection.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from agent.journal import JournalManager
from agent.memory.manager import MemoryManager
from agent.mood import MoodTracker


NEGATIVE_MOODS = {"sad", "anxious", "angry", "lonely", "tired"}
POSITIVE_MOODS = {"happy", "calm", "excited", "grateful"}
_FOLLOWUP_KEYWORDS = (
    "面试", "考试", "汇报", "答辩", "deadline", "截止", "发布",
    "相亲", "约会", "手术", "复查", "出差", "比赛", "搬家", "旅行",
)


@dataclass
class InsightRecord:
    type: str  # mood_pattern | follow_up | milestone | growth | absence | daily_checkin
    priority: float  # 0.0 - 1.0
    content: str
    created_at: float
    delivered: bool = False
    id: int | None = None


@dataclass
class FollowUpRecord:
    memory_ref: str
    topic: str
    due_at: float
    question: str
    created_at: float
    delivered: bool = False
    id: int | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS insights (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    type        TEXT NOT NULL,
    priority    REAL NOT NULL,
    content     TEXT NOT NULL,
    created_at  REAL NOT NULL,
    delivered   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_insights_created ON insights(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_insights_type ON insights(type);

CREATE TABLE IF NOT EXISTS followups (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_ref  TEXT NOT NULL,
    topic       TEXT NOT NULL,
    due_at      REAL NOT NULL,
    question    TEXT NOT NULL,
    created_at  REAL NOT NULL,
    delivered   INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_followups_ref_topic
ON followups(memory_ref, topic);
"""


class TemporalEngine:
    def __init__(
        self,
        mood_tracker: MoodTracker,
        journal_manager: JournalManager,
        memory_manager: MemoryManager,
        base_dir: Path,
    ) -> None:
        self.mood = mood_tracker
        self.journal = journal_manager
        self.memory = memory_manager
        self.dir = base_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self.dir / "insights.db"
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Public analysis APIs
    # ------------------------------------------------------------------

    def run_daily_analysis(self, now: float | None = None) -> list[InsightRecord]:
        now_ts = now or time.time()
        produced: list[InsightRecord] = []
        produced.extend(self.analyze_mood_patterns(days=30, now=now_ts))
        produced.extend(self.check_upcoming_milestones(days=7, now=now_ts))
        growth = self.synthesize_growth_narrative(days=90, now=now_ts)
        if growth:
            produced.append(growth)
        return produced

    def analyze_mood_patterns(
        self,
        days: int = 30,
        now: float | None = None,
    ) -> list[InsightRecord]:
        now_ts = now or time.time()
        since = now_ts - days * 86400
        entries = self.mood.get_entries(since=since)
        if len(entries) < 4:
            return []

        produced: list[InsightRecord] = []

        # 1) Weekly repeating negative mood day pattern.
        by_weekday: dict[int, list[dict]] = {}
        for e in entries:
            ts = float(e.get("timestamp", 0))
            weekday = dt.datetime.fromtimestamp(ts).weekday()
            by_weekday.setdefault(weekday, []).append(e)

        for weekday, day_entries in by_weekday.items():
            if len(day_entries) < 2:
                continue
            neg = [e for e in day_entries if e.get("mood") in NEGATIVE_MOODS]
            if not neg:
                continue
            neg_ratio = len(neg) / len(day_entries)
            avg_intensity = sum(int(e.get("intensity", 1)) for e in neg) / len(neg)
            if neg_ratio >= 0.6 and avg_intensity >= 3.0:
                weekday_name = _weekday_cn(weekday)
                content = f"过去{days}天里，{weekday_name}更容易出现压力/低落情绪，强度偏高。"
                rec = self.save_insight(
                    InsightRecord(
                        type="mood_pattern",
                        priority=min(0.95, 0.45 + avg_intensity / 10 + neg_ratio / 3),
                        content=content,
                        created_at=now_ts,
                    ),
                    dedup_window_hours=72,
                )
                if rec:
                    produced.append(rec)

        # 2) Consecutive negative days.
        by_date: dict[str, list[dict]] = {}
        for e in entries:
            d = e.get("date")
            if isinstance(d, str):
                by_date.setdefault(d, []).append(e)
        streak = 0
        max_streak = 0
        sorted_dates = sorted(by_date.keys())
        prev_date: dt.date | None = None
        for d in sorted_dates:
            current = dt.date.fromisoformat(d)
            if prev_date and (current - prev_date).days == 1:
                pass
            else:
                streak = 0
            day_entries = by_date[d]
            neg = [e for e in day_entries if e.get("mood") in NEGATIVE_MOODS and int(e.get("intensity", 1)) >= 3]
            if neg:
                streak += 1
                max_streak = max(max_streak, streak)
            else:
                streak = 0
            prev_date = current

        if max_streak >= 3:
            rec = self.save_insight(
                InsightRecord(
                    type="mood_pattern",
                    priority=min(0.98, 0.7 + max_streak * 0.05),
                    content=f"最近出现连续 {max_streak} 天的高强度负面情绪，需要更温柔地跟进与支持。",
                    created_at=now_ts,
                ),
                dedup_window_hours=48,
            )
            if rec:
                produced.append(rec)

        return produced

    def detect_follow_ups(
        self,
        hours: int = 48,
        now: float | None = None,
    ) -> list[FollowUpRecord]:
        """Detect due follow-up opportunities and persist them."""
        now_ts = now or time.time()
        due: list[FollowUpRecord] = []
        try:
            memories = self.memory.index.store.all()
        except Exception:
            memories = []

        for m in memories:
            text = f"{m.key} {m.content}".lower()
            if not any(k.lower() in text for k in _FOLLOWUP_KEYWORDS):
                continue
            if (now_ts - float(m.updated_at)) < hours * 3600:
                continue
            topic = m.key.strip() or "近况"
            if self._followup_exists(memory_ref=m.id, topic=topic):
                continue
            record = self._save_followup(
                FollowUpRecord(
                    memory_ref=m.id,
                    topic=topic,
                    due_at=max(now_ts, float(m.updated_at) + hours * 3600),
                    question=self._build_followup_question(topic=topic, context=m.content),
                    created_at=now_ts,
                )
            )
            due.append(record)
        return due

    def check_upcoming_milestones(
        self,
        days: int = 7,
        now: float | None = None,
    ) -> list[InsightRecord]:
        now_ts = now or time.time()
        today = dt.date.fromtimestamp(now_ts)
        produced: list[InsightRecord] = []
        try:
            milestones = self.memory.index.store.by_category("milestones")
        except Exception:
            milestones = []

        for item in milestones:
            for day in _extract_dates(f"{item.key} {item.content}", today=today):
                delta = (day - today).days
                if delta < 0 or delta > days:
                    continue
                if delta == 0:
                    when = "今天"
                elif delta == 1:
                    when = "明天"
                else:
                    when = f"{delta}天后"
                content = f"{when}是「{item.key}」({day.isoformat()})。"
                rec = self.save_insight(
                    InsightRecord(
                        type="milestone",
                        priority=max(0.6, 0.95 - delta * 0.06),
                        content=content,
                        created_at=now_ts,
                    ),
                    dedup_window_hours=120,
                )
                if rec:
                    produced.append(rec)
        return produced

    def synthesize_growth_narrative(
        self,
        days: int = 90,
        now: float | None = None,
    ) -> InsightRecord | None:
        now_ts = now or time.time()
        since = now_ts - days * 86400
        entries = sorted(self.mood.get_entries(since=since), key=lambda e: float(e.get("timestamp", 0)))
        if len(entries) < 8:
            return None

        split = len(entries) // 2
        first = entries[:split]
        second = entries[split:]
        if not first or not second:
            return None

        def _load(items: list[dict]) -> float:
            total = 0.0
            for x in items:
                intensity = float(x.get("intensity", 1))
                mood = str(x.get("mood", "neutral"))
                sign = -1.0 if mood in NEGATIVE_MOODS else (1.0 if mood in POSITIVE_MOODS else 0.0)
                total += sign * intensity
            return total / len(items)

        first_score = _load(first)
        second_score = _load(second)
        delta = second_score - first_score
        if abs(delta) < 0.4:
            return None

        if delta > 0:
            narrative = "和前一阶段相比，你最近更稳定、也更能照顾自己了。"
        else:
            narrative = "和前一阶段相比，最近压力上升了，可能需要更多缓冲和支持。"

        return self.save_insight(
            InsightRecord(
                type="growth",
                priority=min(0.85, 0.45 + abs(delta) * 0.2),
                content=narrative,
                created_at=now_ts,
            ),
            dedup_window_hours=120,
        )

    # ------------------------------------------------------------------
    # Query & prompt block
    # ------------------------------------------------------------------

    def build_temporal_context_block(self, max_items: int = 6) -> str:
        insights = self.list_insights(limit=max_items, include_delivered=False)
        if not insights:
            # fallback with latest delivered insight if any
            insights = self.list_insights(limit=2, include_delivered=True)

        lines: list[str] = [
            "# 时间共情上下文",
            "以下是最近的时间线洞察，请在自然对话中温和使用，不要像播报系统提醒：",
        ]
        if not insights:
            lines.append("- 暂无稳定时间规律，可通过持续对话与记录逐步建立。")
            return "\n".join(lines)

        for rec in insights:
            status = "未触达" if not rec.delivered else "已触达"
            lines.append(f"- [{rec.type}|{status}|p={rec.priority:.2f}] {rec.content}")

        followups = self.list_due_followups(limit=2)
        for f in followups:
            lines.append(f"- [follow_up|待跟进] {f.question}")
        return "\n".join(lines)

    def list_insights(
        self,
        limit: int = 20,
        include_delivered: bool = True,
        kinds: Optional[list[str]] = None,
    ) -> list[InsightRecord]:
        clauses = []
        params: list[object] = []
        if not include_delivered:
            clauses.append("delivered = 0")
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            clauses.append(f"type IN ({placeholders})")
            params.extend(kinds)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT id, type, priority, content, created_at, delivered "
            f"FROM insights {where} ORDER BY created_at DESC LIMIT ?"
        )
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_insight(r) for r in rows]

    def list_patterns(self, days: int = 30) -> list[str]:
        since = time.time() - max(1, days) * 86400
        with self._lock:
            rows = self._conn.execute(
                """SELECT type, content
                   FROM insights
                   WHERE created_at >= ?
                     AND type IN ('mood_pattern', 'growth')
                   ORDER BY priority DESC, created_at DESC
                   LIMIT 12""",
                (since,),
            ).fetchall()
        return [str(r[1]) for r in rows]

    def list_due_followups(self, limit: int = 10, now: float | None = None) -> list[FollowUpRecord]:
        now_ts = now or time.time()
        with self._lock:
            rows = self._conn.execute(
                """SELECT id, memory_ref, topic, due_at, question, created_at, delivered
                   FROM followups
                   WHERE delivered = 0 AND due_at <= ?
                   ORDER BY due_at ASC
                   LIMIT ?""",
                (now_ts, max(1, int(limit))),
            ).fetchall()
        return [self._row_to_followup(r) for r in rows]

    def save_insight(
        self,
        insight: InsightRecord,
        dedup_window_hours: int = 48,
    ) -> InsightRecord | None:
        if self._is_duplicate(insight.type, insight.content, dedup_window_hours):
            return None
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO insights (type, priority, content, created_at, delivered)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    insight.type,
                    float(insight.priority),
                    insight.content,
                    float(insight.created_at),
                    1 if insight.delivered else 0,
                ),
            )
            self._conn.commit()
        insight.id = int(cur.lastrowid)
        return insight

    def mark_insight_delivered(self, insight_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE insights SET delivered = 1 WHERE id = ?", (insight_id,))
            self._conn.commit()

    def mark_followup_delivered(self, followup_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE followups SET delivered = 1 WHERE id = ?", (followup_id,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _save_followup(self, followup: FollowUpRecord) -> FollowUpRecord:
        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO followups
                   (memory_ref, topic, due_at, question, created_at, delivered)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    followup.memory_ref,
                    followup.topic,
                    float(followup.due_at),
                    followup.question,
                    float(followup.created_at),
                    1 if followup.delivered else 0,
                ),
            )
            self._conn.commit()
        if cur.lastrowid:
            followup.id = int(cur.lastrowid)
            return followup
        # already existed: fetch
        with self._lock:
            row = self._conn.execute(
                """SELECT id, memory_ref, topic, due_at, question, created_at, delivered
                   FROM followups
                   WHERE memory_ref = ? AND topic = ?""",
                (followup.memory_ref, followup.topic),
            ).fetchone()
        return self._row_to_followup(row) if row else followup

    def _followup_exists(self, memory_ref: str, topic: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM followups WHERE memory_ref = ? AND topic = ? LIMIT 1",
                (memory_ref, topic),
            ).fetchone()
        return row is not None

    def _build_followup_question(self, topic: str, context: str) -> str:
        short = context.strip().replace("\n", " ")
        short = short[:40]
        if short:
            return f"你之前提到「{topic}」（{short}...），最近怎么样了？"
        return f"你之前提到过「{topic}」，最近有新进展吗？"

    def _is_duplicate(self, kind: str, content: str, window_hours: int) -> bool:
        since = time.time() - max(1, window_hours) * 3600
        with self._lock:
            row = self._conn.execute(
                """SELECT 1 FROM insights
                   WHERE type = ? AND content = ? AND created_at >= ?
                   LIMIT 1""",
                (kind, content, since),
            ).fetchone()
        return row is not None

    @staticmethod
    def _row_to_insight(row: tuple) -> InsightRecord:
        return InsightRecord(
            id=int(row[0]),
            type=str(row[1]),
            priority=float(row[2]),
            content=str(row[3]),
            created_at=float(row[4]),
            delivered=bool(row[5]),
        )

    @staticmethod
    def _row_to_followup(row: tuple) -> FollowUpRecord:
        return FollowUpRecord(
            id=int(row[0]),
            memory_ref=str(row[1]),
            topic=str(row[2]),
            due_at=float(row[3]),
            question=str(row[4]),
            created_at=float(row[5]),
            delivered=bool(row[6]),
        )


def _weekday_cn(weekday: int) -> str:
    mapping = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    if 0 <= weekday < len(mapping):
        return mapping[weekday]
    return f"周{weekday}"


def _extract_dates(text: str, today: dt.date) -> list[dt.date]:
    results: list[dt.date] = []
    seen: set[str] = set()

    for y, m, d in re.findall(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text):
        try:
            date = dt.date(int(y), int(m), int(d))
        except ValueError:
            continue
        key = date.isoformat()
        if key not in seen:
            seen.add(key)
            results.append(date)

    for m, d in re.findall(r"(?<!\d)(\d{1,2})[-/.月](\d{1,2})(?:日)?", text):
        try:
            month = int(m)
            day = int(d)
            date = dt.date(today.year, month, day)
        except ValueError:
            continue
        # If this year's date has passed, roll to next year.
        if date < today:
            try:
                date = dt.date(today.year + 1, month, day)
            except ValueError:
                continue
        key = date.isoformat()
        if key not in seen:
            seen.add(key)
            results.append(date)

    return sorted(results)
