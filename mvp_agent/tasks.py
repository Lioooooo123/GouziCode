from __future__ import annotations

import json
import time
from pathlib import Path


VALID_TASK_STATUS = {"pending", "in_progress", "completed"}


class TaskManager:
    def __init__(self, tasks_dir: Path):
        self.dir = tasks_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._next_id = self._max_id() + 1

    def _max_id(self) -> int:
        ids = []
        for file_path in self.dir.glob("task_*.json"):
            try:
                ids.append(int(file_path.stem.split("_")[1]))
            except Exception:
                continue
        return max(ids) if ids else 0

    def _path(self, task_id: int) -> Path:
        return self.dir / f"task_{task_id}.json"

    def _load(self, task_id: int) -> dict:
        path = self._path(task_id)
        if not path.exists():
            raise ValueError(f"Task {task_id} not found")
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, task: dict):
        self._path(task["id"]).write_text(
            json.dumps(task, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def exists(self, task_id: int) -> bool:
        return self._path(task_id).exists()

    def create(self, subject: str, description: str = "") -> str:
        now = time.time()
        task = {
            "id": self._next_id,
            "subject": subject,
            "description": description,
            "status": "pending",
            "owner": "",
            "blockedBy": [],
            "blocks": [],
            "worktree": "",
            "created_at": now,
            "updated_at": now,
        }
        self._save(task)
        self._next_id += 1
        return json.dumps(task, ensure_ascii=False, indent=2)

    def get(self, task_id: int) -> str:
        return json.dumps(self._load(task_id), ensure_ascii=False, indent=2)

    def update(
        self,
        task_id: int,
        status: str | None = None,
        add_blocked_by: list[int] | None = None,
        add_blocks: list[int] | None = None,
        owner: str | None = None,
    ) -> str:
        task = self._load(task_id)
        if status:
            normalized = str(status).lower()
            if normalized not in VALID_TASK_STATUS:
                raise ValueError(f"Invalid status: {status}")
            task["status"] = normalized
            if normalized == "completed":
                self._clear_dependency(task_id)
        if add_blocked_by:
            blocked_by_ids = []
            for item in add_blocked_by:
                dep_id = int(item)
                self._load(dep_id)
                blocked_by_ids.append(dep_id)
            merged = set(task.get("blockedBy", []))
            merged.update(blocked_by_ids)
            merged.discard(task_id)
            task["blockedBy"] = sorted(merged)
            for blocker_id in task["blockedBy"]:
                blocker = self._load(blocker_id)
                if task_id not in blocker.get("blocks", []):
                    blocker["blocks"] = sorted(set(blocker.get("blocks", []) + [task_id]))
                    blocker["updated_at"] = time.time()
                    self._save(blocker)
        if add_blocks:
            merged = set(task.get("blocks", []))
            merged.update(int(item) for item in add_blocks)
            merged.discard(task_id)
            task["blocks"] = sorted(merged)
            for blocked_id in task["blocks"]:
                blocked = self._load(blocked_id)
                if task_id not in blocked.get("blockedBy", []):
                    blocked["blockedBy"].append(task_id)
                    blocked["blockedBy"] = sorted(set(blocked["blockedBy"]))
                    blocked["updated_at"] = time.time()
                    self._save(blocked)
        if owner is not None:
            task["owner"] = owner
        task["updated_at"] = time.time()
        self._save(task)
        return json.dumps(task, ensure_ascii=False, indent=2)

    def bind_worktree(self, task_id: int, worktree_name: str) -> str:
        task = self._load(task_id)
        task["worktree"] = worktree_name
        if task["status"] == "pending":
            task["status"] = "in_progress"
        task["updated_at"] = time.time()
        self._save(task)
        return json.dumps(task, ensure_ascii=False, indent=2)

    def unbind_worktree(self, task_id: int) -> str:
        task = self._load(task_id)
        task["worktree"] = ""
        task["updated_at"] = time.time()
        self._save(task)
        return json.dumps(task, ensure_ascii=False, indent=2)

    def _clear_dependency(self, completed_id: int):
        for file_path in self.dir.glob("task_*.json"):
            task = json.loads(file_path.read_text(encoding="utf-8"))
            if completed_id in task.get("blockedBy", []):
                task["blockedBy"].remove(completed_id)
                task["updated_at"] = time.time()
                self._save(task)

    def list_all(self) -> str:
        tasks = []
        for file_path in sorted(self.dir.glob("task_*.json")):
            tasks.append(json.loads(file_path.read_text(encoding="utf-8")))
        if not tasks:
            return "No tasks."
        lines = []
        for task in tasks:
            marker = {
                "pending": "[ ]",
                "in_progress": "[>]",
                "completed": "[x]",
            }.get(task["status"], "[?]")
            blocked = (
                f" blockedBy={task['blockedBy']}"
                if task.get("blockedBy")
                else ""
            )
            worktree = (
                f" wt={task['worktree']}"
                if task.get("worktree")
                else ""
            )
            lines.append(f"{marker} #{task['id']}: {task['subject']}{blocked}{worktree}")
        return "\n".join(lines)
