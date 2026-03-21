"""Background memory auto-extraction from conversations.

After each conversation turn, analyzes user and assistant messages to
extract facts worth remembering. Runs in a background thread to avoid
blocking the main conversation loop.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Optional

from agent.memory.manager import MemoryManager
from agent.memory.store import CATEGORIES
from agent.providers.base import Provider


# ── Trigger heuristics ────────────────────────────────────────────────

_FIRST_PERSON = re.compile(r"[我吾俺]|my |i |i'm |i've ", re.IGNORECASE)
_MIN_USER_LENGTH = 20
_EXTRACT_INTERVAL = 3  # turns between extractions
_COLD_START_THRESHOLD = 10  # memories below this → extract every turn

_EXTRACTION_PROMPT = """\
你是一个记忆提取器。分析以下对话片段，提取值得长期记住的信息。

只提取**事实性信息**，如：
- 用户的个人信息（名字、年龄、职业、所在地等）
- 重要的人（家人、朋友、同事、宠物）
- 重要日期（生日、纪念日）
- 偏好（喜欢/不喜欢什么）
- 正在经历的重要事情

**不要提取**：
- 闲聊内容、情绪表达（用 mood 工具记录）
- 已经在已有记忆中的信息
- 太笼统的信息（如"用户心情不好"）

已有记忆：
{existing_memories}

对话片段：
用户：{user_text}
助手：{assistant_text}

输出 JSON 数组，每个元素格式：
{{"category": "profile|people|milestones|preferences|topics", "key": "标识", "content": "具体内容", "importance": 0.3-1.0}}

如果没有值得提取的信息，返回空数组 []。
只输出 JSON，不要其他文字。"""


class MemoryExtractor:
    def __init__(
        self,
        memory_manager: MemoryManager,
        provider: Provider,
        provider_lock: threading.Lock | None = None,
    ):
        self._memory = memory_manager
        self._provider = provider
        self._turns_since_extract = 0
        self._lock = threading.Lock()
        self._provider_lock = provider_lock

    def maybe_extract(
        self,
        user_text: str,
        assistant_text: str,
    ) -> None:
        """Check trigger conditions and run extraction in background if needed."""
        if not self._should_extract(user_text):
            self._turns_since_extract += 1
            return

        self._turns_since_extract = 0
        thread = threading.Thread(
            target=self._extract_background,
            args=(user_text, assistant_text),
            daemon=True,
        )
        thread.start()

    def _should_extract(self, user_text: str) -> bool:
        # Too short — unlikely to contain extractable info
        if len(user_text.strip()) < _MIN_USER_LENGTH:
            return False

        # Cold start: extract more aggressively
        if self._memory.memory_count() < _COLD_START_THRESHOLD:
            return True

        # Normal: check interval and content heuristics
        if self._turns_since_extract < _EXTRACT_INTERVAL:
            return False

        # Contains first-person references — likely personal info
        return bool(_FIRST_PERSON.search(user_text))

    def _extract_background(self, user_text: str, assistant_text: str) -> None:
        """Run extraction in background thread."""
        try:
            with self._lock:
                self._do_extract(user_text, assistant_text)
        except Exception:
            pass  # Never crash the background thread

    def _do_extract(self, user_text: str, assistant_text: str) -> None:
        # Build existing memory summary for dedup context
        existing = self._memory.list_memories()
        if len(existing) > 2000:
            existing = existing[:2000] + "..."

        prompt = _EXTRACTION_PROMPT.format(
            existing_memories=existing,
            user_text=user_text,
            assistant_text=assistant_text,
        )

        from agent.models import user_text_message

        if self._provider_lock:
            with self._provider_lock:
                turn = self._provider.generate(
                    system_prompt="你是记忆提取器，只输出 JSON。",
                    messages=[user_text_message(prompt)],
                    tools=[],
                )
        else:
            turn = self._provider.generate(
                system_prompt="你是记忆提取器，只输出 JSON。",
                messages=[user_text_message(prompt)],
                tools=[],
            )

        # Parse response
        response_text = ""
        for block in turn.as_message().blocks:
            if hasattr(block, "text"):
                response_text += block.text

        items = self._parse_extraction(response_text)
        for item in items:
            self._save_extracted(item)

    def _parse_extraction(self, text: str) -> list[dict]:
        """Parse LLM extraction response into a list of memory items."""
        # Try to find JSON array in the response
        text = text.strip()
        # Remove markdown code fences if present
        if text.startswith("```"):
            text = re.sub(r"^```\w*\n?", "", text)
            text = re.sub(r"\n?```$", "", text)
            text = text.strip()

        try:
            items = json.loads(text)
        except json.JSONDecodeError:
            # Try to find JSON array within the text
            match = re.search(r"\[.*\]", text, re.DOTALL)
            if not match:
                return []
            try:
                items = json.loads(match.group())
            except json.JSONDecodeError:
                return []

        if not isinstance(items, list):
            return []

        valid = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if not all(k in item for k in ("category", "key", "content")):
                continue
            if item["category"] not in CATEGORIES:
                continue
            item.setdefault("importance", 0.5)
            valid.append(item)
        return valid

    def _save_extracted(self, item: dict) -> None:
        """Save an extracted memory, with duplicate detection."""
        category = item["category"]
        content = item["content"]

        # Check for duplicate
        dup = self._memory.index.find_duplicate(category, content, threshold=0.85)
        if dup:
            # Update existing if new content is richer
            if len(content) > len(dup.content):
                self._memory.save(
                    category=category,
                    key=dup.key,
                    content=content,
                    importance=max(dup.importance, item.get("importance", 0.5)),
                    source="auto",
                )
            return

        self._memory.save(
            category=category,
            key=item["key"],
            content=content,
            importance=item.get("importance", 0.5),
            source="auto",
        )
