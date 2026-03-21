"""Proactive care engine.

Chooses when to send proactive check-ins and generates messages with LLM.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from agent.temporal import FollowUpRecord, InsightRecord, TemporalEngine


@dataclass
class ProactiveMessage:
    text: str
    source: str
    created_at: float
    insight_id: int | None = None
    followup_id: int | None = None


class ProactiveEngine:
    def __init__(
        self,
        temporal: TemporalEngine,
        llm_generate: Callable[[str], str],
        get_last_user_activity: Callable[[], float | None],
        state_dir: Path,
    ) -> None:
        self.temporal = temporal
        self._llm_generate = llm_generate
        self._get_last_user_activity = get_last_user_activity

        self._state_path = state_dir / "proactive_state.json"
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()

        self.enabled = True
        self.max_per_day = 1
        self.quiet_start_hour = 23
        self.quiet_end_hour = 8
        self.recent_chat_hours = 4
        self.base_interval_hours = 4
        self.absence_hours = 48

    def check_triggers(self, now: float | None = None) -> ProactiveMessage | None:
        if not self.enabled:
            return None
        now_ts = now or time.time()
        local = time.localtime(now_ts)

        self.temporal.detect_follow_ups(hours=48, now=now_ts)
        self._refresh_ignore_state(now_ts)

        if self._in_quiet_hours(local.tm_hour):
            return None
        if self._sent_too_often(now_ts):
            return None
        if self._has_recent_chat(now_ts):
            return None

        chosen_insight: InsightRecord | None = None
        chosen_followup: FollowUpRecord | None = None
        source = "fallback"

        followups = self.temporal.list_due_followups(limit=1, now=now_ts)
        if followups:
            chosen_followup = followups[0]
            source = "follow_up"
        else:
            milestones = self.temporal.list_insights(
                limit=3, include_delivered=False, kinds=["milestone"]
            )
            if milestones:
                chosen_insight = milestones[0]
                source = "milestone"
            else:
                mood_risks = self.temporal.list_insights(
                    limit=3, include_delivered=False, kinds=["mood_pattern"]
                )
                if mood_risks and mood_risks[0].priority >= 0.75:
                    chosen_insight = mood_risks[0]
                    source = "mood_anomaly"
                else:
                    absence = self._build_absence_insight(now_ts)
                    if absence:
                        chosen_insight = absence
                        source = "absence"
                    elif self._allow_daily_checkin(local):
                        chosen_insight = InsightRecord(
                            type="daily_checkin",
                            priority=0.35,
                            content="轻量日常关心：问候近况，不制造压力。",
                            created_at=now_ts,
                        )
                        source = "daily_checkin"

        if not chosen_followup and not chosen_insight:
            return None

        payload = self._build_generation_payload(
            insight=chosen_insight,
            followup=chosen_followup,
            source=source,
            now=now_ts,
        )
        text = self._safe_generate(payload, fallback=self._fallback_text(chosen_insight, chosen_followup))
        if not text:
            return None

        # Mark as delivered and update anti-disturb state.
        if chosen_insight and chosen_insight.id is not None:
            self.temporal.mark_insight_delivered(chosen_insight.id)
        if chosen_followup and chosen_followup.id is not None:
            self.temporal.mark_followup_delivered(chosen_followup.id)

        self._state["last_sent_at"] = now_ts
        self._state["last_sent_day"] = _day_key(now_ts)
        self._state["sent_today_count"] = int(self._state.get("sent_today_count", 0)) + 1
        self._state["last_sent_source"] = source
        self._save_state()

        return ProactiveMessage(
            text=text.strip(),
            source=source,
            created_at=now_ts,
            insight_id=chosen_insight.id if chosen_insight else None,
            followup_id=chosen_followup.id if chosen_followup else None,
        )

    def on_user_activity(self, at: float | None = None) -> None:
        ts = at or time.time()
        self._state["last_user_activity"] = ts
        # User回复说明不是忽略，重置降频
        self._state["consecutive_ignored"] = 0
        self._state["sent_today_count"] = 0 if _day_key(ts) != self._state.get("last_sent_day") else self._state.get("sent_today_count", 0)
        self._save_state()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _safe_generate(self, payload: str, fallback: str) -> str:
        try:
            text = self._llm_generate(payload).strip()
            return text or fallback
        except Exception:
            return fallback

    def _build_generation_payload(
        self,
        insight: InsightRecord | None,
        followup: FollowUpRecord | None,
        source: str,
        now: float,
    ) -> str:
        data = {
            "source": source,
            "now": int(now),
            "tone": "温暖、自然、不过度热情，像熟悉的朋友",
            "constraints": [
                "1~2句话",
                "避免说教和模板感",
                "不复述隐私细节",
                "不要假装你知道用户实时状态",
                "默认中文",
            ],
            "insight": {
                "type": insight.type if insight else None,
                "priority": insight.priority if insight else None,
                "content": insight.content if insight else None,
            },
            "follow_up": {
                "topic": followup.topic if followup else None,
                "question": followup.question if followup else None,
            },
            "output": "只输出最终要发送给用户的一段话，不要解释。",
        }
        return json.dumps(data, ensure_ascii=False)

    def _fallback_text(
        self,
        insight: InsightRecord | None,
        followup: FollowUpRecord | None,
    ) -> str:
        if followup:
            return followup.question
        if insight and insight.type == "milestone":
            return f"想起一件快到的事：{insight.content} 需要的话我们可以一起提前准备下。"
        if insight and insight.type == "absence":
            return "这两天没见你，我来轻轻问候一下。最近还好吗？"
        return "路过来问候你一下，今天还好吗？"

    def _in_quiet_hours(self, hour: int) -> bool:
        # Quiet window: [23, 24) U [0, 8)
        if self.quiet_start_hour <= hour <= 23:
            return True
        if 0 <= hour < self.quiet_end_hour:
            return True
        return False

    def _has_recent_chat(self, now_ts: float) -> bool:
        last_activity = self._get_last_user_activity() or self._state.get("last_user_activity")
        if not last_activity:
            return False
        return (now_ts - float(last_activity)) < self.recent_chat_hours * 3600

    def _sent_too_often(self, now_ts: float) -> bool:
        if _day_key(now_ts) != self._state.get("last_sent_day"):
            self._state["last_sent_day"] = _day_key(now_ts)
            self._state["sent_today_count"] = 0

        if int(self._state.get("sent_today_count", 0)) >= self.max_per_day:
            return True

        last_sent = float(self._state.get("last_sent_at", 0) or 0)
        if last_sent <= 0:
            return False
        ignored = int(self._state.get("consecutive_ignored", 0))
        interval_hours = self.base_interval_hours * max(1, 1 + ignored)
        return (now_ts - last_sent) < interval_hours * 3600

    def _refresh_ignore_state(self, now_ts: float) -> None:
        last_sent = float(self._state.get("last_sent_at", 0) or 0)
        if last_sent <= 0:
            return
        last_user = self._get_last_user_activity() or self._state.get("last_user_activity")
        if last_user and float(last_user) > last_sent:
            self._state["consecutive_ignored"] = 0
            self._save_state()
            return
        # 24h后仍无互动，判定为一次忽略（只加一次）
        mark = float(self._state.get("last_ignore_mark_at", 0) or 0)
        if (now_ts - last_sent) >= 24 * 3600 and mark < last_sent:
            self._state["consecutive_ignored"] = int(self._state.get("consecutive_ignored", 0)) + 1
            self._state["last_ignore_mark_at"] = now_ts
            self._save_state()

    def _build_absence_insight(self, now_ts: float) -> InsightRecord | None:
        last_activity = self._get_last_user_activity() or self._state.get("last_user_activity")
        if not last_activity:
            return None
        gap_hours = (now_ts - float(last_activity)) / 3600
        if gap_hours < self.absence_hours:
            return None
        return InsightRecord(
            type="absence",
            priority=min(0.9, 0.55 + (gap_hours / 240)),
            content=f"已约 {gap_hours:.0f} 小时未联系，适合发送低压力问候。",
            created_at=now_ts,
            delivered=False,
            id=None,
        )

    @staticmethod
    def _allow_daily_checkin(local: time.struct_time) -> bool:
        return 9 <= local.tm_hour <= 21

    def _load_state(self) -> dict:
        if not self._state_path.exists():
            return {
                "last_sent_at": 0.0,
                "last_sent_day": "",
                "sent_today_count": 0,
                "consecutive_ignored": 0,
                "last_user_activity": 0.0,
                "last_ignore_mark_at": 0.0,
                "last_sent_source": "",
            }
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {
                "last_sent_at": 0.0,
                "last_sent_day": "",
                "sent_today_count": 0,
                "consecutive_ignored": 0,
                "last_user_activity": 0.0,
                "last_ignore_mark_at": 0.0,
                "last_sent_source": "",
            }

    def _save_state(self) -> None:
        self._state_path.write_text(
            json.dumps(self._state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def _day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))
