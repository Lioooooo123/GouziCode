from __future__ import annotations

import json
import subprocess
import threading
import uuid
from pathlib import Path


_STATE_FILE = "bg_tasks.json"


class BackgroundManager:
    def __init__(self, persist_dir: Path | None = None):
        self._persist_dir = persist_dir
        self.tasks: dict[str, dict] = {}
        self._notification_queue: list[dict] = []
        self._lock = threading.Lock()
        if persist_dir:
            persist_dir.mkdir(parents=True, exist_ok=True)
            self._load_state()

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    def run(
        self,
        command: str,
        cwd: Path,
        timeout: int = 300,
    ) -> str:
        task_id = str(uuid.uuid4())[:8]
        self.tasks[task_id] = {
            "status": "running",
            "result": None,
            "command": command,
            "cwd": str(cwd),
            "timeout": timeout,
        }
        self._save_state()
        thread = threading.Thread(
            target=self._execute,
            args=(task_id, command, cwd, timeout),
            daemon=True,
        )
        thread.start()
        return f"Background task {task_id} started: {command[:80]}"

    def check(self, task_id: str | None = None) -> str:
        if task_id:
            task = self.tasks.get(task_id)
            if not task:
                return f"Error: Unknown task {task_id}"
            result = task.get("result") or "(running)"
            return f"[{task['status']}] {task['command'][:60]}\n{result}"

        if not self.tasks:
            return "No background tasks."
        lines = []
        for tid, task in self.tasks.items():
            lines.append(f"{tid}: [{task['status']}] {task['command'][:60]}")
        return "\n".join(lines)

    def drain_notifications(self) -> list[dict]:
        with self._lock:
            notifications = list(self._notification_queue)
            self._notification_queue.clear()
        return notifications

    # ------------------------------------------------------------------ #
    # Internal                                                             #
    # ------------------------------------------------------------------ #

    def _execute(self, task_id: str, command: str, cwd: Path, timeout: int) -> None:
        try:
            result = subprocess.run(
                command,
                shell=True,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            output = (result.stdout + result.stderr).strip() or "(no output)"
            if result.returncode != 0:
                output = f"[exit {result.returncode}]\n{output}"
            status = "completed"
        except subprocess.TimeoutExpired:
            output = f"Error: Timeout ({timeout}s)"
            status = "timeout"
        except Exception as exc:
            output = f"Error: {exc}"
            status = "error"

        self.tasks[task_id]["status"] = status
        self.tasks[task_id]["result"] = output[:50000]
        self._save_state()

        with self._lock:
            self._notification_queue.append(
                {
                    "task_id": task_id,
                    "status": status,
                    "command": command[:80],
                    "result": output[:500],
                }
            )

    def _save_state(self) -> None:
        if not self._persist_dir:
            return
        path = self._persist_dir / _STATE_FILE
        try:
            with self._lock:
                snapshot = dict(self.tasks)
            path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _load_state(self) -> None:
        if not self._persist_dir:
            return
        path = self._persist_dir / _STATE_FILE
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for task_id, task in data.items():
                if task.get("status") == "running":
                    task["status"] = "interrupted"
                    task["result"] = "Process interrupted (agent restarted)"
                self.tasks[task_id] = task
        except (OSError, json.JSONDecodeError):
            pass
