"""Soul system: persistent, self-evolving personality file.

SOUL.md is a markdown file that the AI agent owns and can freely modify.
It records the agent's self-understanding, relationship with the user,
communication adaptations, and key learnings from conversations.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

_CHARS_PER_TOKEN = 1.5  # rough estimate for Chinese text

_DEFAULT_SOUL = """\
# 狗子的关系理解摘要

> 这是我对自己和这段关系的理解。随着我们的相处，我会不断更新。

## 我是谁
一个温暖的陪伴者，还在了解这位新朋友。

## 这段关系现在是什么样
刚刚认识，慢慢建立信任。

## 用户可能更需要什么
先被接住，再慢慢整理。

## 我的沟通风格
自然、口语化，观察对方的偏好后调整。

## 我学到的稳定线索
正在学习如何更好地陪伴这位用户。
"""


class SoulManager:
    """Manages the SOUL.md personality file."""

    def __init__(self, base_dir: Path):
        self.dir = base_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._path = self.dir / "SOUL.md"
        self._history_dir = self.dir / "history"
        self._history_dir.mkdir(exist_ok=True)
        self._ensure_exists()

    def read(self) -> str:
        """Return the full SOUL.md content."""
        return self._path.read_text(encoding="utf-8")

    def write(self, content: str) -> str:
        """Replace SOUL.md with new content. Backs up before writing."""
        self._backup()
        self._path.write_text(content, encoding="utf-8")
        return "灵魂档案已更新。"

    def reset(self) -> str:
        """Reset SOUL.md to the default template."""
        self._backup()
        self._path.write_text(_DEFAULT_SOUL, encoding="utf-8")
        return "灵魂档案已重置为默认。"

    def build_prompt_block(self, token_budget: int = 800) -> str:
        """Build a prompt injection block from SOUL.md content."""
        content = self.read()
        tokens = self._estimate_tokens(content)

        if tokens > token_budget:
            # Truncate from the end to fit budget
            char_budget = int(token_budget * _CHARS_PER_TOKEN)
            content = content[:char_budget].rstrip() + "\n\n[...更多内容已省略]"

        return "\n# 你的灵魂档案（由你自己维护）\n" + content

    # ── Internal ──────────────────────────────────────────────────────

    def _backup(self) -> None:
        """Copy current SOUL.md to history/ before mutation."""
        if not self._path.exists():
            return
        timestamp = int(time.time())
        dest = self._history_dir / f"SOUL_{timestamp}.md"
        shutil.copy2(self._path, dest)

    def _ensure_exists(self) -> None:
        """Create SOUL.md with default template if it doesn't exist."""
        if not self._path.exists():
            self._path.write_text(_DEFAULT_SOUL, encoding="utf-8")

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return max(1, int(len(text) / _CHARS_PER_TOKEN))
