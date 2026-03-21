"""Mood tracking system for the emotional companion agent.

Records mood entries with emotion label, intensity (1-5), and optional note.
Persists to a single JSON file and supports trend queries.
"""

from __future__ import annotations

import datetime
import json
import time
from pathlib import Path

VALID_MOODS = (
    "happy", "sad", "anxious", "angry", "tired",
    "calm", "excited", "lonely", "grateful", "neutral",
)


def _today() -> str:
    return datetime.date.today().isoformat()


class MoodTracker:
    def __init__(self, base_dir: Path):
        self.dir = base_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._path = self.dir / "log.json"

    def log(self, mood: str, intensity: int, note: str = "") -> str:
        mood = mood.strip().lower()
        if mood not in VALID_MOODS:
            raise ValueError(
                f"未知情绪「{mood}」，可选: {', '.join(VALID_MOODS)}"
            )
        intensity = max(1, min(5, int(intensity)))
        entries = self._load()
        entry = {
            "mood": mood,
            "intensity": intensity,
            "note": note,
            "timestamp": time.time(),
            "date": _today(),
        }
        entries.append(entry)
        self._save(entries)
        label = self._mood_label(mood)
        bar = "█" * intensity + "░" * (5 - intensity)
        return f"心情已记录: {label} [{bar}] {note}".strip()

    def trend(self, days: int = 7) -> str:
        entries = self._load()
        if not entries:
            return "还没有心情记录。"
        cutoff = datetime.date.today() - datetime.timedelta(days=days)
        cutoff_str = cutoff.isoformat()
        recent = [e for e in entries if e.get("date", "") >= cutoff_str]
        if not recent:
            return f"最近 {days} 天没有心情记录。"

        # Group by date
        by_date: dict[str, list[dict]] = {}
        for e in recent:
            by_date.setdefault(e["date"], []).append(e)

        lines = [f"── 最近 {days} 天的心情 ──"]
        for date in sorted(by_date):
            day_entries = by_date[date]
            moods = ", ".join(
                f"{self._mood_label(e['mood'])}({'█' * e['intensity']})"
                for e in day_entries
            )
            lines.append(f"  {date}: {moods}")

        # Average intensity
        avg = sum(e["intensity"] for e in recent) / len(recent)
        lines.append(f"  平均强度: {avg:.1f}/5")
        return "\n".join(lines)

    def today(self) -> str:
        entries = self._load()
        today_str = _today()
        today_entries = [e for e in entries if e.get("date") == today_str]
        if not today_entries:
            return "今天还没有记录心情。"
        moods = ", ".join(
            f"{self._mood_label(e['mood'])}({'█' * e['intensity']})"
            for e in today_entries
        )
        return f"今天的心情: {moods}"

    def get_entries(self, since: float = 0.0) -> list[dict]:
        """Return raw mood entries since a Unix timestamp."""
        entries = self._load()
        since_ts = float(since or 0.0)
        if since_ts <= 0:
            return entries
        return [
            e for e in entries
            if float(e.get("timestamp", 0.0)) >= since_ts
        ]

    def _mood_label(self, mood: str) -> str:
        labels = {
            "happy": "开心", "sad": "难过", "anxious": "焦虑",
            "angry": "生气", "tired": "疲惫", "calm": "平静",
            "excited": "兴奋", "lonely": "孤单", "grateful": "感恩",
            "neutral": "平淡",
        }
        return labels.get(mood, mood)

    def _load(self) -> list[dict]:
        if not self._path.exists():
            return []
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, entries: list[dict]) -> None:
        self._path.write_text(
            json.dumps(entries, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
