from __future__ import annotations

import subprocess
import threading
import uuid
from pathlib import Path


class BackgroundManager:
    def __init__(self):
        self.tasks: dict[str, dict] = {}
        self._notification_queue: list[dict] = []
        self._lock = threading.Lock()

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
        thread = threading.Thread(
            target=self._execute,
            args=(task_id, command, cwd, timeout),
            daemon=True,
        )
        thread.start()
        return f"Background task {task_id} started: {command[:80]}"

    def _execute(self, task_id: str, command: str, cwd: Path, timeout: int):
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
        with self._lock:
            self._notification_queue.append(
                {
                    "task_id": task_id,
                    "status": status,
                    "command": command[:80],
                    "result": output[:500],
                }
            )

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
        for task_id_key, task in self.tasks.items():
            lines.append(f"{task_id_key}: [{task['status']}] {task['command'][:60]}")
        return "\n".join(lines)

    def drain_notifications(self) -> list[dict]:
        with self._lock:
            notifications = list(self._notification_queue)
            self._notification_queue.clear()
        return notifications
