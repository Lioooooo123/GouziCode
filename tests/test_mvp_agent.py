from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from mvp_agent.models import ProviderTurn, TextBlock, ToolCallBlock
from mvp_agent.providers.base import Provider
from mvp_agent.runtime import AgentSession
from mvp_agent.tools import ToolRegistry
from mvp_agent.worktree import WorktreeManager


class SequenceProvider(Provider):
    name = "fake"
    model = "fake-model"

    def __init__(self, turns: list[ProviderTurn]):
        self.turns = list(turns)

    def generate(self, system_prompt, messages, tools):
        if "summarize coding-agent conversations" in system_prompt.lower():
            return ProviderTurn(blocks=[TextBlock(text="summary")])
        if self.turns:
            return self.turns.pop(0)
        return ProviderTurn(blocks=[TextBlock(text="done")])


class AgentRuntimeTests(unittest.TestCase):
    def test_task_creation_loop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workdir = Path(temp_dir)
            registry = ToolRegistry(workdir=workdir)
            provider = SequenceProvider(
                [
                    ProviderTurn(
                        blocks=[
                            ToolCallBlock(
                                id="call-1",
                                name="task_create",
                                input={"subject": "demo task"},
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    ProviderTurn(blocks=[TextBlock(text="done")]),
                ]
            )
            session = AgentSession(provider=provider, tool_registry=registry)
            result = session.run_turn("start")
            self.assertEqual(result.text, "done")
            self.assertTrue((workdir / ".tasks" / "task_1.json").exists())
            self.assertIn("task_create", "\n".join(result.tool_events))

    def test_bash_approval_policy(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ToolRegistry(workdir=Path(temp_dir))
            approvals = []

            def deny(request):
                approvals.append(request.summary)
                return False

            readonly = registry.execute("1", "bash", {"command": "pwd"}, approval_callback=deny)
            denied = registry.execute(
                "2",
                "bash",
                {"command": "echo hi > out.txt"},
                approval_callback=deny,
            )
            dangerous = registry.execute(
                "3",
                "bash",
                {"command": "sudo ls"},
                approval_callback=deny,
            )

            self.assertNotIn("User denied approval", readonly.block.content)
            self.assertEqual(len(approvals), 1)
            self.assertIn("User denied approval", denied.block.content)
            self.assertIn("Dangerous action blocked", dangerous.block.content)

    def test_readonly_detection_blocks_sed_inplace_and_find_exec(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ToolRegistry(workdir=Path(temp_dir))
            approvals = []

            def deny(request):
                approvals.append(request.summary)
                return False

            sed_inplace = registry.execute(
                "1",
                "bash",
                {"command": "sed -i '' 's/a/b/' demo.txt"},
                approval_callback=deny,
            )
            find_exec = registry.execute(
                "2",
                "bash",
                {"command": "find . -name '*.tmp' -exec rm {} +"},
                approval_callback=deny,
            )

            self.assertIn("User denied approval", sed_inplace.block.content)
            self.assertIn("User denied approval", find_exec.block.content)
            self.assertEqual(len(approvals), 2)

    def test_manual_compact(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ToolRegistry(workdir=Path(temp_dir))
            provider = SequenceProvider([])
            session = AgentSession(provider=provider, tool_registry=registry)
            session.run_turn("hello")
            message = session.manual_compact()
            self.assertIn("Conversation compacted", message)
            self.assertEqual(len(session.messages), 2)
            self.assertTrue((Path(temp_dir) / ".transcripts").exists())

    def test_task_update_add_blocked_by_requires_existing_task(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ToolRegistry(workdir=Path(temp_dir))
            registry.task_manager.create("task A")
            with self.assertRaises(ValueError):
                registry.task_manager.update(1, add_blocked_by=[999])

    def test_task_update_add_blocked_by_updates_reverse_links(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ToolRegistry(workdir=Path(temp_dir))
            registry.task_manager.create("task A")
            registry.task_manager.create("task B")
            registry.task_manager.update(2, add_blocked_by=[1])

            task_a = json.loads(registry.task_manager.get(1))
            task_b = json.loads(registry.task_manager.get(2))
            self.assertIn(2, task_a["blocks"])
            self.assertIn(1, task_b["blockedBy"])


class WorktreeManagerTests(unittest.TestCase):
    def test_worktree_lifecycle(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            self._init_repo(repo)
            registry = ToolRegistry(workdir=repo)
            registry.task_manager.create("demo task")

            created = json.loads(registry.worktree_manager.create(1, "demo-wt"))
            self.assertTrue(Path(created["path"]).exists())

            output = registry.worktree_manager.run("demo-wt", "git status --short")
            self.assertEqual(output, "(no output)")

            kept = json.loads(registry.worktree_manager.keep("demo-wt"))
            self.assertEqual(kept["status"], "kept")

            removed = json.loads(registry.worktree_manager.remove("demo-wt"))
            self.assertEqual(removed["status"], "removed")

            events = json.loads(registry.worktree_manager.events(20))
            event_names = {item["event"] for item in events}
            self.assertIn("worktree.create.after", event_names)
            self.assertIn("worktree.remove.after", event_names)

    def _init_repo(self, repo: Path):
        subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True, text=True)
        (repo / "README.md").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True, text=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test User",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "init",
            ],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        )


if __name__ == "__main__":
    unittest.main()
