from __future__ import annotations

import json
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

from agent.models import ProviderTurn, TextBlock, ToolCallBlock, ToolResultBlock
from agent.providers.base import Provider
from agent.cli import handle_slash_command
from agent.loop import AgentLoop
from agent.runtime import AgentSession
from agent.tools import ToolPolicy, ToolRegistry


class SequenceProvider(Provider):
    name = "fake"
    model = "fake-model"

    def __init__(self, turns: list[ProviderTurn]):
        self.turns = list(turns)

    def generate(self, system_prompt, messages, tools, on_token=None):
        if "总结" in system_prompt or "summarize" in system_prompt.lower():
            return ProviderTurn(blocks=[TextBlock(text="summary")])
        if self.turns:
            turn = self.turns.pop(0)
            if on_token:
                for block in turn.blocks:
                    if isinstance(block, TextBlock):
                        for char in block.text:
                            on_token(char)
            return turn
        return ProviderTurn(blocks=[TextBlock(text="done")])

    def set_model(self, model: str) -> None:
        self.model = model

    def set_api_key(self, api_key: str) -> None:
        pass


class DummyFactoryProvider(Provider):
    def __init__(self, name: str, model: str, api_key: str, **options):
        self.name = name
        self.model = model
        self.api_key = api_key
        self.options = options

    def generate(self, system_prompt, messages, tools, on_token=None):
        return ProviderTurn(blocks=[TextBlock(text="ok")])

    def set_model(self, model: str) -> None:
        self.model = model

    def set_api_key(self, api_key: str) -> None:
        self.api_key = api_key


class RuntimeApprovalTests(unittest.TestCase):
    def test_agent_loop_accepts_approval_callback(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = SequenceProvider([ProviderTurn(blocks=[TextBlock(text="ok")])])
            registry = ToolRegistry(Path(tmp))
            loop = AgentLoop(
                provider=provider,
                tool_registry=registry,
                approval_callback=lambda req: True,
            )
            result = loop.run_turn("你好")
            self.assertEqual(result.text, "ok")

    def test_tool_registry_blocks_unapproved_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(Path(tmp))
            registry.definitions["memory_save"].policy = ToolPolicy(approval_mode="always")

            result = registry.execute(
                tool_call_id="1",
                tool_name="memory_save",
                tool_input={"category": "profile", "key": "名字", "content": "小明"},
                approval_callback=lambda req: False,
            )

            self.assertIn("not approved", result.block.content)

    def test_tool_registry_executes_approved_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(Path(tmp))
            registry.definitions["memory_save"].policy = ToolPolicy(approval_mode="always")

            result = registry.execute(
                tool_call_id="1",
                tool_name="memory_save",
                tool_input={"category": "profile", "key": "名字", "content": "小明"},
                approval_callback=lambda req: True,
            )

            self.assertIn("已记住", result.block.content)

    def test_build_skills_prompt_uses_mode_command(self):
        from agent.skills_loader import build_skills_prompt_addendum

        prompt = build_skills_prompt_addendum()
        self.assertIn("/mode <name>", prompt)


# ── Memory tests ─────────────────────────────────────────────────────


class MemoryManagerTests(unittest.TestCase):
    def test_save_and_recall(self):
        from agent.memory import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            mm.save("profile", "名字", "小明")
            result = mm.recall("小明")
            self.assertIn("小明", result)

    def test_list_and_delete(self):
        from agent.memory import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            mm.save("people", "妈妈", "很关心我")
            listing = mm.list_memories("people")
            self.assertIn("妈妈", listing)

            mm.delete("people", "妈妈")
            listing = mm.list_memories("people")
            self.assertIn("还没有", listing)

    def test_invalid_category_raises(self):
        from agent.memory import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            with self.assertRaises(ValueError):
                mm.save("invalid_cat", "key", "val")

    def test_recall_no_match(self):
        from agent.memory import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            result = mm.recall("不存在的东西")
            self.assertIn("没有找到", result)

    def test_clear_category(self):
        from agent.memory import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            mm.save("people", "妈妈", "很关心我")
            mm.save("people", "朋友", "最近搬家了")

            result = mm.clear_category("people")

            self.assertIn("已清空", result)
            self.assertIn("还没有任何记忆", mm.list_memories("people"))


# ── SQLite store tests ───────────────────────────────────────────────


class MemoryStoreTests(unittest.TestCase):
    def test_save_and_retrieve(self):
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            mid = store.save("profile", "名字", "小明")
            entry = store.get(mid)
            self.assertIsNotNone(entry)
            self.assertEqual(entry.content, "小明")
            store.close()

    def test_upsert_on_same_key(self):
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            id1 = store.save("profile", "名字", "小明")
            id2 = store.save("profile", "名字", "小红")
            self.assertEqual(id1, id2)
            entry = store.get(id1)
            self.assertEqual(entry.content, "小红")
            self.assertEqual(store.count(), 1)
            store.close()

    def test_embedding_roundtrip(self):
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            emb = [0.1, 0.2, 0.3, 0.4]
            mid = store.save("topics", "test", "embedding test", embedding=emb)
            entry = store.get(mid)
            self.assertIsNotNone(entry.embedding)
            self.assertEqual(len(entry.embedding), 4)
            self.assertAlmostEqual(entry.embedding[0], 0.1, places=5)
            store.close()

    def test_by_category(self):
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            store.save("profile", "名字", "小明")
            store.save("people", "妈妈", "很关心我")
            store.save("profile", "年龄", "25")
            profiles = store.by_category("profile")
            self.assertEqual(len(profiles), 2)
            people = store.by_category("people")
            self.assertEqual(len(people), 1)
            store.close()

    def test_delete(self):
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            store.save("profile", "名字", "小明")
            self.assertTrue(store.delete("profile", "名字"))
            self.assertFalse(store.delete("profile", "名字"))
            self.assertEqual(store.count(), 0)
            store.close()

    def test_json_migration(self):
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Create old-style JSON file
            old_data = {"名字": {"content": "小明", "updated_at": 1000000.0}}
            (tmp_path / "profile.json").write_text(
                json.dumps(old_data, ensure_ascii=False), encoding="utf-8"
            )
            store = MemoryStore(tmp_path / "gouzi.db")
            entry = store.get_by_key("profile", "名字")
            self.assertIsNotNone(entry)
            self.assertEqual(entry.content, "小明")
            # Old file should be renamed to .bak
            self.assertFalse((tmp_path / "profile.json").exists())
            self.assertTrue((tmp_path / "profile.json.bak").exists())
            store.close()


# ── Embedding & similarity tests ─────────────────────────────────────


class EmbeddingTests(unittest.TestCase):
    def test_cosine_similarity_identical(self):
        from agent.memory.embeddings import cosine_similarity

        v = [1.0, 0.0, 0.0]
        self.assertAlmostEqual(cosine_similarity(v, v), 1.0, places=5)

    def test_cosine_similarity_orthogonal(self):
        from agent.memory.embeddings import cosine_similarity

        a = [1.0, 0.0]
        b = [0.0, 1.0]
        self.assertAlmostEqual(cosine_similarity(a, b), 0.0, places=5)

    def test_keyword_similarity_overlap(self):
        from agent.memory.embeddings import keyword_similarity

        # Chinese text with overlap
        score = keyword_similarity("工作压力", "最近工作压力大")
        self.assertGreater(score, 0.5)

    def test_keyword_similarity_no_overlap(self):
        from agent.memory.embeddings import keyword_similarity

        score = keyword_similarity("天气", "工作压力大")
        self.assertLessEqual(score, 0.5)

    def test_noop_embedding_returns_none(self):
        from agent.memory.embeddings import NoopEmbedding

        emb = NoopEmbedding()
        self.assertIsNone(emb.embed("hello"))


# ── Index tests ──────────────────────────────────────────────────────


class MemoryIndexTests(unittest.TestCase):
    def test_query_returns_scored(self):
        from agent.memory.index import MemoryIndex
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            store.save("profile", "名字", "小明")
            store.save("topics", "工作", "最近工作压力很大")
            index = MemoryIndex(store=store)
            results = index.query("工作压力", top_k=5)
            self.assertGreater(len(results), 0)
            # The work-related memory should score higher
            self.assertIn("工作", results[0].entry.content)
            store.close()

    def test_build_context_block_cold_start(self):
        from agent.memory.index import MemoryIndex
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            index = MemoryIndex(store=store)
            block = index.build_context_block("你好")
            self.assertIn("还没有", block)
            store.close()

    def test_build_context_block_with_memories(self):
        from agent.memory.index import MemoryIndex
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            store.save("profile", "名字", "小明")
            index = MemoryIndex(store=store)
            block = index.build_context_block("你好")
            self.assertIn("小明", block)
            store.close()

    def test_enforce_capacity(self):
        from agent.memory.index import MemoryIndex, _MAX_MEMORIES
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            # Add more than max
            for i in range(_MAX_MEMORIES + 10):
                store.save("topics", f"topic-{i}", f"content {i}")
            index = MemoryIndex(store=store)
            evicted = index.enforce_capacity()
            self.assertGreater(evicted, 0)
            self.assertLessEqual(store.count(), _MAX_MEMORIES)
            store.close()

    def test_find_duplicate(self):
        from agent.memory.index import MemoryIndex
        from agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "test.db")
            store.save("profile", "名字", "我叫小明今年25岁")
            index = MemoryIndex(store=store)
            dup = index.find_duplicate("profile", "我叫小明今年25岁", threshold=0.8)
            self.assertIsNotNone(dup)
            store.close()


# ── Extractor tests ──────────────────────────────────────────────────


class ExtractorTests(unittest.TestCase):
    def test_parse_extraction_valid(self):
        from agent.memory.extractor import MemoryExtractor
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            ext = MemoryExtractor(mm, SequenceProvider([]))
            items = ext._parse_extraction(
                '[{"category":"profile","key":"名字","content":"小明","importance":0.8}]'
            )
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["key"], "名字")

    def test_parse_extraction_empty(self):
        from agent.memory.extractor import MemoryExtractor
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            ext = MemoryExtractor(mm, SequenceProvider([]))
            self.assertEqual(ext._parse_extraction("[]"), [])

    def test_parse_extraction_with_markdown(self):
        from agent.memory.extractor import MemoryExtractor
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            ext = MemoryExtractor(mm, SequenceProvider([]))
            text = '```json\n[{"category":"profile","key":"年龄","content":"25岁","importance":0.6}]\n```'
            items = ext._parse_extraction(text)
            self.assertEqual(len(items), 1)

    def test_parse_extraction_invalid_json(self):
        from agent.memory.extractor import MemoryExtractor
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            ext = MemoryExtractor(mm, SequenceProvider([]))
            self.assertEqual(ext._parse_extraction("not json at all"), [])

    def test_parse_extraction_invalid_category(self):
        from agent.memory.extractor import MemoryExtractor
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            ext = MemoryExtractor(mm, SequenceProvider([]))
            items = ext._parse_extraction(
                '[{"category":"invalid","key":"x","content":"y"}]'
            )
            self.assertEqual(len(items), 0)


# ── Memory manager integration tests ────────────────────────────────


class MemoryManagerIntegrationTests(unittest.TestCase):
    def test_context_block_injection(self):
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            mm.save("profile", "名字", "小明")
            mm.save("people", "妈妈", "最近身体不好")
            block = mm.build_context_block("妈妈怎么样了")
            self.assertIn("小明", block)
            self.assertIn("妈妈", block)

    def test_semantic_recall(self):
        from agent.memory.manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            mm = MemoryManager(Path(tmp))
            mm.save("topics", "工作", "在字节跳动做后端开发压力很大")
            # Search with related but not identical terms
            result = mm.recall("工作压力")
            self.assertIn("字节跳动", result)


# ── Soul tests ───────────────────────────────────────────────────────


class SoulManagerTests(unittest.TestCase):
    def test_cold_start_creates_default(self):
        from agent.soul import SoulManager

        with tempfile.TemporaryDirectory() as tmp:
            sm = SoulManager(Path(tmp))
            self.assertTrue((Path(tmp) / "SOUL.md").exists())
            content = sm.read()
            self.assertIn("灵魂档案", content)
            self.assertIn("我是谁", content)

    def test_read(self):
        from agent.soul import SoulManager

        with tempfile.TemporaryDirectory() as tmp:
            sm = SoulManager(Path(tmp))
            content = sm.read()
            self.assertIsInstance(content, str)
            self.assertGreater(len(content), 0)

    def test_write_and_backup(self):
        from agent.soul import SoulManager

        with tempfile.TemporaryDirectory() as tmp:
            sm = SoulManager(Path(tmp))
            sm.write("# 新的灵魂\n\n我变了。")
            content = sm.read()
            self.assertIn("我变了", content)
            # Should have a backup
            history = list((Path(tmp) / "history").iterdir())
            self.assertEqual(len(history), 1)
            self.assertTrue(history[0].name.startswith("SOUL_"))

    def test_reset(self):
        from agent.soul import SoulManager

        with tempfile.TemporaryDirectory() as tmp:
            sm = SoulManager(Path(tmp))
            sm.write("# 完全不同的内容")
            sm.reset()
            content = sm.read()
            self.assertIn("我是谁", content)
            # Should have at least 1 backup
            history = list((Path(tmp) / "history").iterdir())
            self.assertGreaterEqual(len(history), 1)

    def test_build_prompt_block(self):
        from agent.soul import SoulManager

        with tempfile.TemporaryDirectory() as tmp:
            sm = SoulManager(Path(tmp))
            block = sm.build_prompt_block()
            self.assertIn("你的灵魂档案", block)
            self.assertIn("我是谁", block)

    def test_build_prompt_block_truncation(self):
        from agent.soul import SoulManager

        with tempfile.TemporaryDirectory() as tmp:
            sm = SoulManager(Path(tmp))
            # Write very long content
            long_content = "# 灵魂\n\n" + "这是一段很长的内容。" * 500
            sm.write(long_content)
            block = sm.build_prompt_block(token_budget=100)
            self.assertIn("更多内容已省略", block)


# ── Journal tests ────────────────────────────────────────────────────


class JournalManagerTests(unittest.TestCase):
    def test_write_and_read(self):
        from agent.journal import JournalManager

        with tempfile.TemporaryDirectory() as tmp:
            jm = JournalManager(Path(tmp))
            jm.write("今天很开心", date="2026-03-21")
            content = jm.read(date="2026-03-21")
            self.assertIn("今天很开心", content)

    def test_append_to_existing(self):
        from agent.journal import JournalManager

        with tempfile.TemporaryDirectory() as tmp:
            jm = JournalManager(Path(tmp))
            jm.write("上午不错", date="2026-03-21")
            jm.write("下午更好", date="2026-03-21")
            content = jm.read(date="2026-03-21")
            self.assertIn("上午不错", content)
            self.assertIn("下午更好", content)

    def test_list_entries(self):
        from agent.journal import JournalManager

        with tempfile.TemporaryDirectory() as tmp:
            jm = JournalManager(Path(tmp))
            jm.write("day1", date="2026-03-20")
            jm.write("day2", date="2026-03-21")
            listing = jm.list_entries(days=7)
            self.assertIn("2026-03-20", listing)
            self.assertIn("2026-03-21", listing)

    def test_read_nonexistent(self):
        from agent.journal import JournalManager

        with tempfile.TemporaryDirectory() as tmp:
            jm = JournalManager(Path(tmp))
            result = jm.read(date="1999-01-01")
            self.assertIn("还没有日记", result)


# ── Mood tests ───────────────────────────────────────────────────────


class MoodTrackerTests(unittest.TestCase):
    def test_log_and_trend(self):
        from agent.mood import MoodTracker

        with tempfile.TemporaryDirectory() as tmp:
            mt = MoodTracker(Path(tmp))
            result = mt.log("happy", 4, "考试通过了")
            self.assertIn("开心", result)
            self.assertIn("█", result)

            trend = mt.trend(days=1)
            self.assertIn("开心", trend)

    def test_invalid_mood_raises(self):
        from agent.mood import MoodTracker

        with tempfile.TemporaryDirectory() as tmp:
            mt = MoodTracker(Path(tmp))
            with self.assertRaises(ValueError):
                mt.log("confused", 3)

    def test_intensity_clamped(self):
        from agent.mood import MoodTracker

        with tempfile.TemporaryDirectory() as tmp:
            mt = MoodTracker(Path(tmp))
            result = mt.log("happy", 10)
            self.assertIn("█████", result)

    def test_today_empty(self):
        from agent.mood import MoodTracker

        with tempfile.TemporaryDirectory() as tmp:
            mt = MoodTracker(Path(tmp))
            result = mt.today()
            self.assertIn("还没有", result)


# ── Agent runtime tests ──────────────────────────────────────────────


class AgentRuntimeTests(unittest.TestCase):
    def test_memory_save_tool_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            registry = ToolRegistry(workdir=workdir)
            provider = SequenceProvider(
                [
                    ProviderTurn(
                        blocks=[
                            ToolCallBlock(
                                id="call-1",
                                name="memory_save",
                                input={
                                    "category": "profile",
                                    "key": "名字",
                                    "content": "小明",
                                },
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    ProviderTurn(blocks=[TextBlock(text="记住啦！")]),
                ]
            )
            session = AgentSession(provider=provider, tool_registry=registry)
            result = session.run_turn("我叫小明")
            self.assertEqual(result.text, "记住啦！")
            self.assertIn("memory_save", "\n".join(result.tool_events))
            # Verify persisted in SQLite
            self.assertTrue((workdir / ".memory" / "gouzi.db").exists())

    def test_mood_log_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            registry = ToolRegistry(workdir=workdir)
            provider = SequenceProvider(
                [
                    ProviderTurn(
                        blocks=[
                            ToolCallBlock(
                                id="call-1",
                                name="mood_log",
                                input={"mood": "happy", "intensity": 4},
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    ProviderTurn(blocks=[TextBlock(text="心情不错呢！")]),
                ]
            )
            session = AgentSession(provider=provider, tool_registry=registry)
            result = session.run_turn("今天好开心")
            self.assertEqual(result.text, "心情不错呢！")

    def test_soul_update_tool_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            registry = ToolRegistry(workdir=workdir)
            new_soul = "# 我的灵魂\n\n我已经了解了用户，他叫小明。"
            provider = SequenceProvider(
                [
                    ProviderTurn(
                        blocks=[
                            ToolCallBlock(
                                id="call-1",
                                name="soul_update",
                                input={"content": new_soul},
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    ProviderTurn(blocks=[TextBlock(text="我更新了灵魂档案。")]),
                ]
            )
            session = AgentSession(
                provider=provider,
                tool_registry=registry,
                soul_manager=registry._handlers.soul,
                approval_callback=lambda req: True,
            )
            result = session.run_turn("我叫小明")
            self.assertEqual(result.text, "我更新了灵魂档案。")
            # Verify SOUL.md was updated
            soul_content = (workdir / ".soul" / "SOUL.md").read_text(encoding="utf-8")
            self.assertIn("小明", soul_content)

    def test_unknown_tool_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            result = registry.execute("1", "nonexistent_tool", {})
            self.assertIn("Unknown tool", result.block.content)

    def test_manual_compact(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            provider = SequenceProvider([])
            session = AgentSession(provider=provider, tool_registry=registry)
            session.run_turn("hello")
            message = session.manual_compact()
            self.assertIn("Conversation compacted", message)
            self.assertEqual(len(session.messages), 2)
            self.assertTrue((Path(tmp) / ".transcripts").exists())

    def test_mode_persists_after_compact(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            provider = SequenceProvider([])
            session = AgentSession(provider=provider, tool_registry=registry)

            session.set_mode("倾听", "只倾听，不给建议。")
            session.run_turn("你好")
            session.manual_compact()

            self.assertIn("当前场景模式：倾听", session._base_system_prompt)
            self.assertIn("只倾听，不给建议。", session._base_system_prompt)


class CliCommandTests(unittest.TestCase):
    def test_forget_command_clears_category(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            registry._handlers.memory.save("people", "妈妈", "很关心我")
            session = AgentSession(provider=SequenceProvider([]), tool_registry=registry)

            buf = io.StringIO()
            with redirect_stdout(buf):
                handled = handle_slash_command("/forget people", session)

            self.assertTrue(handled)
            self.assertIn("已清空分类", buf.getvalue())
            self.assertIn("还没有任何记忆", registry._handlers.memory.list_memories("people"))

    def test_approval_callback_can_reject_write_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            provider = SequenceProvider(
                [
                    ProviderTurn(
                        blocks=[
                            ToolCallBlock(
                                id="call-1",
                                name="journal_write",
                                input={"content": "今天很开心"},
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    ProviderTurn(blocks=[TextBlock(text="好的，那我先不写。")]),
                ]
            )
            session = AgentSession(
                provider=provider,
                tool_registry=registry,
                approval_callback=lambda req: False,
            )

            result = session.run_turn("帮我记日记")

            self.assertIn("was not approved", "\n".join(result.tool_events))
            self.assertFalse(any((Path(tmp) / ".journal").glob("*.md")))


# ── Skills loader tests ──────────────────────────────────────────────


class SkillsLoaderTests(unittest.TestCase):
    def test_load_skills_index_from_real_skills_dir(self):
        from agent.skills_loader import load_skills_index, _DEFAULT_SKILLS_DIR

        if not _DEFAULT_SKILLS_DIR.is_dir():
            self.skipTest("skills/ directory not found")

        skills = load_skills_index()
        self.assertIsInstance(skills, list)
        for skill in skills:
            self.assertIn("name", skill)
            self.assertIn("description", skill)
            self.assertIn("path", skill)

    def test_load_skill_body_returns_content(self):
        from agent.skills_loader import load_skill_body, load_skills_index, _DEFAULT_SKILLS_DIR

        if not _DEFAULT_SKILLS_DIR.is_dir():
            self.skipTest("skills/ directory not found")

        skills = load_skills_index()
        if not skills:
            self.skipTest("No skills found")

        first_name = skills[0]["name"]
        body = load_skill_body(first_name)
        self.assertIsNotNone(body)
        self.assertGreater(len(body), 0)

    def test_load_skills_from_custom_dir(self):
        from agent.skills_loader import load_skills_index, load_skill_body

        with tempfile.TemporaryDirectory() as tmp:
            skills_dir = Path(tmp) / "skills"
            (skills_dir / "my-skill").mkdir(parents=True)
            skill_md = skills_dir / "my-skill" / "SKILL.md"
            skill_md.write_text(
                "---\nname: my-skill\ndescription: A test skill\n---\n\n# Instructions\n\nDo stuff.\n",
                encoding="utf-8",
            )

            index = load_skills_index(skills_dir)
            self.assertEqual(len(index), 1)
            self.assertEqual(index[0]["name"], "my-skill")

            body = load_skill_body("my-skill", skills_dir)
            self.assertIsNotNone(body)
            self.assertIn("Instructions", body)


# ── Streaming tests ──────────────────────────────────────────────────


class StreamingTests(unittest.TestCase):
    def test_streaming_callback_invoked(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            provider = SequenceProvider(
                [ProviderTurn(blocks=[TextBlock(text="hello world")])]
            )
            received = []
            session = AgentSession(
                provider=provider,
                tool_registry=registry,
                on_token=received.append,
            )
            result = session.run_turn("hi")
            self.assertTrue(result.streamed)
            self.assertEqual("".join(received), "hello world")

    def test_no_streaming_when_on_token_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ToolRegistry(workdir=Path(tmp))
            provider = SequenceProvider(
                [ProviderTurn(blocks=[TextBlock(text="hello")])]
            )
            session = AgentSession(provider=provider, tool_registry=registry)
            result = session.run_turn("hi")
            self.assertFalse(result.streamed)
            self.assertEqual(result.text, "hello")


# ── Credential store tests ───────────────────────────────────────────


class CredentialStoreTests(unittest.TestCase):
    def test_store_and_resolve(self):
        from agent.providers.auth import CredentialStore

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            self.assertIsNone(store.resolve("anthropic"))
            store.store("anthropic", "sk-test-123")
            self.assertEqual(store.resolve("anthropic"), "sk-test-123")
            self.assertIn("anthropic", store.list_providers())
            self.assertTrue(store.remove("anthropic"))
            self.assertIsNone(store.resolve("anthropic"))

    def test_env_var_takes_precedence(self):
        from agent.providers.auth import CredentialStore
        import os

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            store.store("anthropic", "file-key")
            old = os.environ.get("ANTHROPIC_API_KEY")
            try:
                os.environ["ANTHROPIC_API_KEY"] = "env-key"
                self.assertEqual(store.resolve("anthropic"), "env-key")
            finally:
                if old is None:
                    os.environ.pop("ANTHROPIC_API_KEY", None)
                else:
                    os.environ["ANTHROPIC_API_KEY"] = old

    def test_file_permissions_restricted(self):
        from agent.providers.auth import CredentialStore

        with tempfile.TemporaryDirectory() as tmp:
            cred_path = Path(tmp) / "creds.json"
            store = CredentialStore(path=cred_path)
            store.store("openai", "sk-test")
            mode = cred_path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


# ── Model catalog tests ──────────────────────────────────────────────


class ModelCatalogTests(unittest.TestCase):
    def test_resolve_alias(self):
        from agent.providers.catalog import resolve_model

        info = resolve_model("sonnet")
        self.assertEqual(info.provider, "anthropic")
        self.assertIn("claude-sonnet", info.model_id)

    def test_resolve_provider_slash_model(self):
        from agent.providers.catalog import resolve_model

        info = resolve_model("openai/gpt-4o-mini")
        self.assertEqual(info.provider, "openai")
        self.assertEqual(info.model_id, "gpt-4o-mini")

    def test_resolve_unknown_raises(self):
        from agent.providers.catalog import resolve_model

        with self.assertRaises(ValueError):
            resolve_model("unknown-model-xyz")

    def test_list_models(self):
        from agent.providers.catalog import list_models

        models = list_models()
        self.assertTrue(len(models) > 0)
        providers = {m.provider for m in models}
        self.assertIn("anthropic", providers)
        self.assertIn("openai", providers)
        self.assertIn("gemini", providers)


class ModelSwitchingTests(unittest.TestCase):
    def test_switch_model_same_provider(self):
        provider = SequenceProvider([])
        provider.name = "anthropic"
        provider.model = "claude-sonnet-4-20250514"

        from agent.providers.factory import switch_provider
        from agent.providers.auth import CredentialStore

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            store.store("anthropic", "sk-test")
            result = switch_provider(provider, "anthropic/claude-opus-4-20250514", credential_store=store)
            self.assertIs(result, provider)
            self.assertEqual(provider.model, "claude-opus-4-20250514")

    def test_switch_model_no_key_raises(self):
        provider = SequenceProvider([])
        provider.name = "anthropic"
        provider.model = "claude-sonnet-4-20250514"

        from agent.providers.factory import switch_provider
        from agent.providers.auth import CredentialStore
        import os

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            old_key = os.environ.pop("OPENAI_API_KEY", None)
            try:
                with self.assertRaises(RuntimeError):
                    switch_provider(provider, "openai/gpt-4o", credential_store=store)
            finally:
                if old_key is not None:
                    os.environ["OPENAI_API_KEY"] = old_key


class ProviderFactoryRegistryTests(unittest.TestCase):
    def test_build_provider_uses_explicit_model_spec(self):
        from agent.providers.auth import CredentialStore
        from agent.providers.factory import ProviderDefinition, build_provider

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            store.store("openai", "sk-openai")
            registry = {
                "openai": ProviderDefinition(
                    factory=lambda model, api_key, options: DummyFactoryProvider(
                        "openai", model, api_key, **options
                    ),
                    env_options={"base_url": "OPENAI_BASE_URL"},
                )
            }
            with mock.patch.dict("agent.providers.factory.PROVIDER_REGISTRY", registry, clear=True):
                with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": "https://example.test"}, clear=False):
                    provider = build_provider("openai/gpt-4o-mini", credential_store=store)

        self.assertEqual(provider.name, "openai")
        self.assertEqual(provider.model, "gpt-4o-mini")
        self.assertEqual(provider.api_key, "sk-openai")
        self.assertEqual(provider.options["base_url"], "https://example.test")

    def test_build_provider_uses_model_id_env(self):
        from agent.providers.auth import CredentialStore
        from agent.providers.factory import ProviderDefinition, build_provider

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            store.store("anthropic", "sk-anthropic")
            registry = {
                "anthropic": ProviderDefinition(
                    factory=lambda model, api_key, options: DummyFactoryProvider(
                        "anthropic", model, api_key, **options
                    )
                )
            }
            with mock.patch.dict("agent.providers.factory.PROVIDER_REGISTRY", registry, clear=True):
                with mock.patch.dict(os.environ, {"MODEL_ID": "sonnet"}, clear=False):
                    provider = build_provider(credential_store=store)

        self.assertEqual(provider.name, "anthropic")
        self.assertIn("claude-sonnet", provider.model)

    def test_build_provider_uses_default_provider_when_unset(self):
        from agent.providers.auth import CredentialStore
        from agent.providers.factory import ProviderDefinition, build_provider

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            store.store("gemini", "sk-gemini")
            registry = {
                "gemini": ProviderDefinition(
                    factory=lambda model, api_key, options: DummyFactoryProvider(
                        "gemini", model, api_key, **options
                    )
                )
            }
            with mock.patch.dict("agent.providers.factory.PROVIDER_REGISTRY", registry, clear=True):
                with mock.patch.dict(os.environ, {}, clear=True):
                    provider = build_provider(credential_store=store)

        self.assertEqual(provider.name, "gemini")
        self.assertEqual(provider.model, "gemini-2.5-flash")

    def test_switch_provider_creates_new_provider_via_registry(self):
        from agent.providers.auth import CredentialStore
        from agent.providers.factory import ProviderDefinition, switch_provider

        current = SequenceProvider([])
        current.name = "anthropic"
        current.model = "claude-sonnet-4-20250514"

        with tempfile.TemporaryDirectory() as tmp:
            store = CredentialStore(path=Path(tmp) / "creds.json")
            store.store("openai", "sk-openai")
            registry = {
                "openai": ProviderDefinition(
                    factory=lambda model, api_key, options: DummyFactoryProvider(
                        "openai", model, api_key, **options
                    )
                )
            }
            with mock.patch.dict("agent.providers.factory.PROVIDER_REGISTRY", registry, clear=True):
                provider = switch_provider(current, "openai/gpt-4o", credential_store=store)

        self.assertIsInstance(provider, DummyFactoryProvider)
        self.assertEqual(provider.name, "openai")
        self.assertEqual(provider.model, "gpt-4o")


class ManagedProviderTests(unittest.TestCase):
    def test_managed_provider_rebuilds_client_on_key_update(self):
        from agent.providers.base import ManagedProvider

        class FakeManagedProvider(ManagedProvider):
            name = "fake"

            def __init__(self):
                self.builds = []
                super().__init__(model="m1", api_key="k1", base_url="https://base.test")

            def _build_client(self, api_key: str, base_url: str | None = None):
                client = {"api_key": api_key, "base_url": base_url}
                self.builds.append(client)
                return client

            def _generate_batch(self, system_prompt, messages, tools):
                return ProviderTurn(blocks=[])

            def _generate_streaming(self, system_prompt, messages, tools, on_token):
                return ProviderTurn(blocks=[])

        provider = FakeManagedProvider()
        provider.set_model("m2")
        provider.set_api_key("k2")

        self.assertEqual(provider.model, "m2")
        self.assertEqual(provider.client["api_key"], "k2")
        self.assertEqual(provider.client["base_url"], "https://base.test")
        self.assertEqual(provider.builds, [
            {"api_key": "k1", "base_url": "https://base.test"},
            {"api_key": "k2", "base_url": "https://base.test"},
        ])


class ProviderAdapterTests(unittest.TestCase):
    def _import_provider_module(self, module_name: str) -> ModuleType:
        saved = {name: sys.modules.get(name) for name in (
            "openai",
            "anthropic",
            "google",
            "google.genai",
        )}
        for name in ("agent.providers.openai_provider", "agent.providers.anthropic_provider", "agent.providers.gemini_provider"):
            sys.modules.pop(name, None)

        openai_module = ModuleType("openai")
        openai_module.OpenAI = lambda *args, **kwargs: SimpleNamespace(chat=None, embeddings=None)

        anthropic_module = ModuleType("anthropic")
        anthropic_module.Anthropic = lambda *args, **kwargs: SimpleNamespace(messages=None)

        google_module = ModuleType("google")
        genai_module = ModuleType("google.genai")

        class StubPart:
            def __init__(self, text=None, functionCall=None, functionResponse=None, thoughtSignature=None):
                self.text = text
                self.function_call = functionCall
                self.functionCall = functionCall
                self.function_response = functionResponse
                self.functionResponse = functionResponse
                self.thought_signature = thoughtSignature
                self.thoughtSignature = thoughtSignature

        class StubContent:
            def __init__(self, role, parts):
                self.role = role
                self.parts = parts

        class StubFunctionCall:
            def __init__(self, id=None, name=None, args=None):
                self.id = id
                self.name = name
                self.args = args or {}

        class StubFunctionResponse:
            def __init__(self, id=None, name=None, response=None):
                self.id = id
                self.name = name
                self.response = response or {}

        class StubFunctionDeclaration:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)

        class StubTool:
            def __init__(self, function_declarations):
                self.function_declarations = function_declarations

        class StubAutomaticFunctionCallingConfig:
            def __init__(self, disable):
                self.disable = disable

        class StubGenerateContentConfig:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)

        genai_module.Client = lambda *args, **kwargs: SimpleNamespace(models=None)
        genai_module.types = SimpleNamespace(
            Part=StubPart,
            Content=StubContent,
            FunctionCall=StubFunctionCall,
            FunctionResponse=StubFunctionResponse,
            FunctionDeclaration=StubFunctionDeclaration,
            Tool=StubTool,
            AutomaticFunctionCallingConfig=StubAutomaticFunctionCallingConfig,
            GenerateContentConfig=StubGenerateContentConfig,
        )
        google_module.genai = genai_module

        try:
            with mock.patch.dict(
                sys.modules,
                {
                    "openai": openai_module,
                    "anthropic": anthropic_module,
                    "google": google_module,
                    "google.genai": genai_module,
                },
                clear=False,
            ):
                imported_module = __import__(module_name, fromlist=["dummy"])
        finally:
            for name, saved_module in saved.items():
                if saved_module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = saved_module

        return imported_module

    def test_openai_message_conversion_and_stream_parsing(self):
        module = self._import_provider_module("agent.providers.openai_provider")
        provider = object.__new__(module.OpenAIProvider)

        messages = [
            SimpleNamespace(role="user", blocks=[TextBlock(text="你好")]),
            SimpleNamespace(
                role="assistant",
                blocks=[
                    TextBlock(text="先试试"),
                    ToolCallBlock(id="call_1", name="memory_save", input={"k": "v"}),
                ],
            ),
            SimpleNamespace(
                role="tool",
                blocks=[ToolResultBlock(tool_call_id="call_1", name="memory_save", content="ok")],
            ),
        ]
        converted = provider._convert_messages("system", messages)
        blocks = provider._stream_accumulator_to_blocks(
            "done",
            {0: {"id": "call_1", "name": "memory_save", "arguments": "{\"k\":\"v\"}"}},
        )

        self.assertEqual(converted[0], {"role": "system", "content": "system"})
        self.assertEqual(converted[1], {"role": "user", "content": "你好"})
        self.assertEqual(converted[2]["tool_calls"][0]["function"]["name"], "memory_save")
        self.assertEqual(converted[3]["tool_call_id"], "call_1")
        self.assertEqual(blocks[0].text, "done")
        self.assertEqual(blocks[1].input, {"k": "v"})

    def test_anthropic_message_conversion_and_block_parsing(self):
        module = self._import_provider_module("agent.providers.anthropic_provider")
        provider = object.__new__(module.AnthropicProvider)

        messages = [
            SimpleNamespace(role="user", blocks=[TextBlock(text="你好")]),
            SimpleNamespace(
                role="assistant",
                blocks=[
                    TextBlock(text="先试试"),
                    ToolCallBlock(id="tool_1", name="memory_save", input={"city": "SZ"}),
                ],
            ),
            SimpleNamespace(
                role="tool",
                blocks=[ToolResultBlock(tool_call_id="tool_1", name="memory_save", content="ok")],
            ),
        ]
        converted = provider._convert_messages(messages)
        blocks = provider._blocks_from_content([
            SimpleNamespace(type="text", text="hello"),
            SimpleNamespace(type="tool_use", id="tool_1", name="memory_save", input={"city": "SZ"}),
        ])

        self.assertEqual(converted[0]["role"], "user")
        self.assertEqual(converted[1]["content"][1]["type"], "tool_use")
        self.assertEqual(converted[2]["content"][0]["type"], "tool_result")
        self.assertEqual(blocks[0].text, "hello")
        self.assertEqual(blocks[1].name, "memory_save")

    def test_gemini_parts_parsing_and_stop_reason(self):
        module = self._import_provider_module("agent.providers.gemini_provider")
        provider = object.__new__(module.GeminiProvider)

        part_text = module.types.Part(text="hello")
        part_call = module.types.Part(
            functionCall=module.types.FunctionCall(id="call_1", name="memory_save", args={"mood": "good"}),
            thoughtSignature=b"sig",
        )
        blocks = provider._parts_to_blocks([part_text, part_call])

        self.assertEqual(blocks[0].text, "hello")
        self.assertEqual(blocks[1].input, {"mood": "good"})
        self.assertEqual(blocks[1].thought_signature, b"sig")
        self.assertEqual(provider._infer_stop_reason(blocks), "tool_use")

    def test_stop_reason_normalization(self):
        from agent.providers.base import normalize_stop_reason

        self.assertEqual(normalize_stop_reason("tool_calls", tool_call_reason="tool_calls"), "tool_use")
        self.assertEqual(normalize_stop_reason(None, tool_call_reason="tool_calls"), "end_turn")


if __name__ == "__main__":
    unittest.main()
