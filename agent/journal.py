"""Daily journal system for the emotional companion agent.

Stores one markdown file per day under `.journal/`, supports writing,
reading, and listing recent entries.
"""

from __future__ import annotations

import datetime
from pathlib import Path


def _today() -> str:
    return datetime.date.today().isoformat()


class JournalManager:
    def __init__(self, base_dir: Path):
        self.dir = base_dir
        self.dir.mkdir(parents=True, exist_ok=True)

    def write(self, content: str, date: str | None = None) -> str:
        date = date or _today()
        path = self._path(date)
        if path.exists():
            existing = path.read_text(encoding="utf-8")
            content = existing.rstrip() + "\n\n---\n\n" + content
        path.write_text(content, encoding="utf-8")
        return f"日记已写入 ({date})"

    def read(self, date: str | None = None) -> str:
        date = date or _today()
        path = self._path(date)
        if not path.exists():
            return f"{date} 还没有日记。要现在写一篇吗？"
        return f"── {date} 的日记 ──\n{path.read_text(encoding='utf-8')}"

    def list_entries(self, days: int = 7) -> str:
        files = sorted(self.dir.glob("*.md"), reverse=True)
        if not files:
            return "还没有任何日记。"
        lines: list[str] = []
        for f in files[:days]:
            date = f.stem
            text = f.read_text(encoding="utf-8")
            preview = text.replace("\n", " ")[:50]
            lines.append(f"  {date}: {preview}...")
        return "── 最近的日记 ──\n" + "\n".join(lines)

    def get_entries(self, since_date: str | None = None) -> list[dict]:
        """Return raw journal entries since date (inclusive)."""
        files = sorted(self.dir.glob("*.md"))
        if not files:
            return []
        floor = since_date or "0000-01-01"
        entries: list[dict] = []
        for f in files:
            date = f.stem
            if date < floor:
                continue
            entries.append(
                {
                    "date": date,
                    "content": f.read_text(encoding="utf-8"),
                }
            )
        return entries

    def _path(self, date: str) -> Path:
        return self.dir / f"{date}.md"
