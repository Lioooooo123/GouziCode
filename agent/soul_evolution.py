"""SOUL.md auto-evolution based on temporal insights."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

from agent.soul import SoulManager
from agent.temporal import TemporalEngine


class SoulEvolutionEngine:
    def __init__(
        self,
        soul_manager: SoulManager,
        temporal: TemporalEngine,
        llm_generate: Callable[[str], str],
        state_path: Path,
    ) -> None:
        self.soul = soul_manager
        self.temporal = temporal
        self._llm_generate = llm_generate
        self._state_path = state_path
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()

    def maybe_evolve(self, now: float | None = None, force: bool = False) -> bool:
        now_ts = now or time.time()
        day_key = time.strftime("%Y-%m-%d", time.localtime(now_ts))
        if not force and self._state.get("last_day") == day_key:
            return False

        insights = self.temporal.list_insights(limit=8, include_delivered=True)
        patterns = self.temporal.list_patterns(days=60)
        if not insights and not patterns:
            self._state["last_day"] = day_key
            self._save_state()
            return False

        current = self.soul.read()
        payload = self._build_payload(current=current, insights=insights, patterns=patterns, now=now_ts)
        updated = self._safe_generate(payload, fallback=current)
        if not self._should_write(current, updated):
            self._state["last_day"] = day_key
            self._state["last_changed_at"] = self._state.get("last_changed_at", 0.0)
            self._save_state()
            return False

        self.soul.write(updated)
        self._state["last_day"] = day_key
        self._state["last_changed_at"] = now_ts
        self._save_state()
        return True

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _build_payload(self, current: str, insights: list, patterns: list[str], now: float) -> str:
        insight_rows = []
        for r in insights:
            insight_rows.append(
                {
                    "type": r.type,
                    "priority": round(float(r.priority), 3),
                    "content": r.content,
                    "created_at": int(r.created_at),
                }
            )
        data = {
            "now": int(now),
            "task": "根据最新时间洞察，温和更新 SOUL.md。保留核心人格与关系基调，不要大改风格。",
            "constraints": [
                "输出完整 Markdown 文档",
                "保持 5 个一级/二级结构（我是谁、关系、用户需要、沟通风格、稳定线索）",
                "仅做增量更新，不编造事实",
                "语气温暖、克制、具体",
                "长度 200-500 字",
            ],
            "current_soul_markdown": current,
            "temporal_insights": insight_rows,
            "temporal_patterns": patterns[:8],
            "output": "只输出更新后的 SOUL.md 内容，不要额外解释。",
        }
        return json.dumps(data, ensure_ascii=False)

    def _safe_generate(self, payload: str, fallback: str) -> str:
        try:
            text = self._llm_generate(payload).strip()
            if not text:
                return fallback
            return text
        except Exception:
            return fallback

    @staticmethod
    def _should_write(current: str, updated: str) -> bool:
        if not updated.strip():
            return False
        if not updated.lstrip().startswith("#"):
            return False
        if updated.strip() == current.strip():
            return False
        # Avoid accidental huge / tiny response
        if len(updated) < 80:
            return False
        if len(updated) > 5000:
            return False
        return True

    def _load_state(self) -> dict:
        if not self._state_path.exists():
            return {"last_day": "", "last_changed_at": 0.0}
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"last_day": "", "last_changed_at": 0.0}

    def _save_state(self) -> None:
        self._state_path.write_text(
            json.dumps(self._state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
