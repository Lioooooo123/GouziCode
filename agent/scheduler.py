"""Background scheduler for temporal analysis and proactive checks."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from agent.proactive import ProactiveEngine, ProactiveMessage
from agent.temporal import TemporalEngine


@dataclass
class SchedulerState:
    last_trigger_check: float = 0.0
    last_daily_analysis_day: str = ""
    started_at: float = 0.0
    updated_at: float = 0.0


class ProactiveScheduler:
    def __init__(
        self,
        temporal: TemporalEngine,
        proactive: ProactiveEngine,
        notify_callback: Callable[[ProactiveMessage], None],
        state_path: Path,
        daily_callback: Callable[[float], None] | None = None,
    ) -> None:
        self.temporal = temporal
        self.proactive = proactive
        self._notify_callback = notify_callback
        self._daily_callback = daily_callback
        self._state_path = state_path
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

        self.trigger_interval_sec = 15 * 60
        self.loop_sleep_sec = 20

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._state.started_at = time.time()
        self._save_state()
        self._thread = threading.Thread(target=self._run_loop, name="proactive-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    def run_once(self, now: float | None = None) -> None:
        now_ts = now or time.time()
        self._maybe_daily_analysis(now_ts)
        self._maybe_trigger_check(now_ts)
        self._state.updated_at = now_ts
        self._save_state()

    # ------------------------------------------------------------------
    # Internal loop
    # ------------------------------------------------------------------

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:
                # best-effort background loop; keep running
                pass
            self._stop.wait(self.loop_sleep_sec)

    def _maybe_trigger_check(self, now_ts: float) -> None:
        if (now_ts - self._state.last_trigger_check) < self.trigger_interval_sec:
            return
        self._state.last_trigger_check = now_ts

        msg = self.proactive.check_triggers(now=now_ts)
        if msg is None:
            return
        self._notify_callback(msg)

    def _maybe_daily_analysis(self, now_ts: float) -> None:
        day_key = time.strftime("%Y-%m-%d", time.localtime(now_ts))
        if self._state.last_daily_analysis_day == day_key:
            return
        # Day changed -> run one daily analysis.
        self.temporal.run_daily_analysis(now=now_ts)
        if self._daily_callback is not None:
            self._daily_callback(now_ts)
        self._state.last_daily_analysis_day = day_key

    def _load_state(self) -> SchedulerState:
        if not self._state_path.exists():
            return SchedulerState()
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            return SchedulerState(
                last_trigger_check=float(data.get("last_trigger_check", 0.0)),
                last_daily_analysis_day=str(data.get("last_daily_analysis_day", "")),
                started_at=float(data.get("started_at", 0.0)),
                updated_at=float(data.get("updated_at", 0.0)),
            )
        except (json.JSONDecodeError, OSError, ValueError):
            return SchedulerState()

    def _save_state(self) -> None:
        with self._lock:
            self._state_path.write_text(
                json.dumps(asdict(self._state), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
