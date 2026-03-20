from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

from mvp_agent.tasks import TaskManager


def detect_repo_root(cwd: Path) -> Path | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:
        return None
    if result.returncode != 0:
        return None
    root = Path(result.stdout.strip())
    return root if root.exists() else None


class WorktreeManager:
    def __init__(self, workdir: Path, task_manager: TaskManager):
        self.workdir = workdir
        self.task_manager = task_manager
        self.repo_root = detect_repo_root(workdir)
        self.base_dir = (self.repo_root or workdir) / ".worktrees"
        self.index_path = self.base_dir / "index.json"
        self.events_path = self.base_dir / "events.jsonl"
        if self.repo_root:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            if not self.index_path.exists():
                self._save_index({"worktrees": []})
            if not self.events_path.exists():
                self.events_path.write_text("", encoding="utf-8")

    def create(self, task_id: int, name: str) -> str:
        self._ensure_repo()
        if not self.task_manager.exists(task_id):
            raise ValueError(f"Task {task_id} not found")
        self._validate_name(name)
        index = self._load_index()
        if any(item["name"] == name and item["status"] != "removed" for item in index["worktrees"]):
            raise ValueError(f"Worktree '{name}' already exists")

        path = self.base_dir / name
        branch = f"wt/{name}"
        self._emit("worktree.create.before", task={"id": task_id}, worktree={"name": name, "branch": branch})
        try:
            self._run_git(["worktree", "add", "-b", branch, str(path), "HEAD"])
        except Exception as exc:
            self._emit(
                "worktree.create.failed",
                task={"id": task_id},
                worktree={"name": name, "branch": branch},
                error=str(exc),
            )
            raise

        record = {
            "name": name,
            "path": str(path),
            "branch": branch,
            "task_id": task_id,
            "status": "active",
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        index["worktrees"].append(record)
        self._save_index(index)
        self.task_manager.bind_worktree(task_id, name)
        self._emit("worktree.create.after", task={"id": task_id}, worktree=record)
        return json.dumps(record, ensure_ascii=False, indent=2)

    def run(self, name: str, command: str) -> str:
        worktree = self._get_active_worktree(name)
        result = subprocess.run(
            command,
            shell=True,
            cwd=worktree["path"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = (result.stdout + result.stderr).strip() or "(no output)"
        if result.returncode != 0:
            output = f"[exit {result.returncode}]\n{output}"
        return output[:50000]

    def keep(self, name: str) -> str:
        worktree, index = self._get_worktree_with_index(name)
        worktree["status"] = "kept"
        worktree["updated_at"] = time.time()
        self._save_index(index)
        self._emit("worktree.keep", task={"id": worktree["task_id"]}, worktree=worktree)
        return json.dumps(worktree, ensure_ascii=False, indent=2)

    def remove(self, name: str, complete_task: bool = True) -> str:
        worktree, index = self._get_worktree_with_index(name)
        self._emit(
            "worktree.remove.before",
            task={"id": worktree["task_id"]},
            worktree=worktree,
        )
        try:
            self._run_git(["worktree", "remove", worktree["path"]])
        except Exception as exc:
            self._emit(
                "worktree.remove.failed",
                task={"id": worktree["task_id"]},
                worktree=worktree,
                error=str(exc),
            )
            raise

        worktree["status"] = "removed"
        worktree["updated_at"] = time.time()
        self._save_index(index)
        self.task_manager.unbind_worktree(worktree["task_id"])
        if complete_task:
            self.task_manager.update(worktree["task_id"], status="completed")
            self._emit("task.completed", task={"id": worktree["task_id"]}, worktree=worktree)
        self._emit("worktree.remove.after", task={"id": worktree["task_id"]}, worktree=worktree)
        return json.dumps(worktree, ensure_ascii=False, indent=2)

    def list_all(self) -> str:
        self._ensure_repo()
        items = self._load_index()["worktrees"]
        if not items:
            return "No worktrees."
        lines = []
        for item in items:
            lines.append(
                f"{item['name']}: [{item['status']}] task={item['task_id']} branch={item['branch']}"
            )
        return "\n".join(lines)

    def events(self, limit: int = 20) -> str:
        self._ensure_repo()
        lines = self.events_path.read_text(encoding="utf-8").splitlines()
        items = []
        for line in lines[-max(1, min(limit, 200)):]:
            try:
                items.append(json.loads(line))
            except Exception:
                items.append({"event": "parse_error", "raw": line})
        return json.dumps(items, ensure_ascii=False, indent=2)

    def _get_active_worktree(self, name: str) -> dict:
        worktree = self._get_worktree(name)
        if worktree["status"] == "removed":
            raise ValueError(f"Worktree '{name}' has been removed")
        return worktree

    def _get_worktree(self, name: str) -> dict:
        worktree, _ = self._get_worktree_with_index(name)
        return worktree

    def _get_worktree_with_index(self, name: str) -> tuple[dict, dict]:
        self._ensure_repo()
        index = self._load_index()
        for item in index["worktrees"]:
            if item["name"] == name:
                return item, index
        raise ValueError(f"Unknown worktree '{name}'")

    def _load_index(self) -> dict:
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def _save_index(self, payload: dict):
        self.index_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _emit(
        self,
        event: str,
        task: dict | None = None,
        worktree: dict | None = None,
        error: str | None = None,
    ):
        self._ensure_repo()
        payload = {
            "event": event,
            "ts": time.time(),
            "task": task or {},
            "worktree": worktree or {},
        }
        if error:
            payload["error"] = error
        with self.events_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def _run_git(self, args: list[str]):
        result = subprocess.run(
            ["git"] + args,
            cwd=self.repo_root,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            output = (result.stderr or result.stdout).strip() or "git command failed"
            raise RuntimeError(output)

    def _validate_name(self, name: str):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ValueError("Worktree name must match [A-Za-z0-9][A-Za-z0-9._-]*")

    def _ensure_repo(self):
        if not self.repo_root:
            raise RuntimeError("Worktree support requires a git repository.")
