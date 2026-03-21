from __future__ import annotations

import html.parser
import subprocess
import urllib.request
import urllib.error
from pathlib import Path
from typing import Optional

from agent.journal import JournalManager
from agent.memory.embeddings import EmbeddingProvider
from agent.memory.manager import MemoryManager
from agent.mood import MoodTracker
from agent.soul import SoulManager


class _HTMLTextExtractor(html.parser.HTMLParser):
    """Minimal HTML-to-text converter."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "head"})

    def __init__(self) -> None:
        super().__init__()
        self._pieces: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._pieces.append(data)

    def get_text(self) -> str:
        raw = " ".join(self._pieces)
        # collapse whitespace
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


class Handlers:
    """Tool implementations for the emotional companion agent."""

    def __init__(
        self,
        workdir: Path,
        embedding_provider: Optional[EmbeddingProvider] = None,
    ):
        self.workdir = workdir
        self.memory = MemoryManager(
            workdir / ".memory",
            embedding_provider=embedding_provider,
        )
        self.journal = JournalManager(workdir / ".journal")
        self.mood = MoodTracker(workdir / ".mood")
        self.soul = SoulManager(workdir / ".soul")

    # ── Core agent tools ─────────────────────────────────────────────

    def read_file(self, data: dict) -> str:
        path = self._resolve_path(str(data["path"]))
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {path}")
        if not path.is_file():
            raise ValueError(f"不是文件: {path}")

        text = path.read_text(encoding="utf-8")
        start_line = int(data.get("start_line", 1))
        end_line = data.get("end_line")
        if start_line < 1:
            raise ValueError("start_line 必须大于等于 1")

        lines = text.splitlines()
        if end_line is None:
            end_line = min(len(lines), start_line + 199)
        end_line = int(end_line)
        if end_line < start_line:
            raise ValueError("end_line 不能小于 start_line")

        selected = lines[start_line - 1:end_line]
        if not selected and lines:
            return f"[read_file] {path}\n(no lines in requested range)"

        numbered = "\n".join(
            f"{idx}: {line}" for idx, line in enumerate(selected, start=start_line)
        )
        return f"[read_file] {path}\n{numbered}" if numbered else f"[read_file] {path}\n"

    def write_file(self, data: dict) -> str:
        path = self._resolve_path(str(data["path"]))
        content = str(data["content"])
        append = bool(data.get("append", False))

        path.parent.mkdir(parents=True, exist_ok=True)
        if append and path.exists():
            with path.open("a", encoding="utf-8") as handle:
                handle.write(content)
        else:
            path.write_text(content, encoding="utf-8")

        action = "追加写入" if append else "写入"
        return f"{action}成功: {path}"

    def edit_file(self, data: dict) -> str:
        path = self._resolve_path(str(data["path"]))
        if not path.exists():
            raise FileNotFoundError(f"文件不存在: {path}")
        if not path.is_file():
            raise ValueError(f"不是文件: {path}")

        old_text = str(data["old_text"])
        new_text = str(data["new_text"])
        replace_all = bool(data.get("replace_all", False))
        content = path.read_text(encoding="utf-8")

        occurrences = content.count(old_text)
        if occurrences == 0:
            raise ValueError("未找到要替换的内容")
        if occurrences > 1 and not replace_all:
            raise ValueError("匹配到多处内容；如需全部替换，请设置 replace_all=true")

        updated = content.replace(old_text, new_text) if replace_all else content.replace(old_text, new_text, 1)
        path.write_text(updated, encoding="utf-8")

        replaced = occurrences if replace_all else 1
        return f"编辑成功: {path} (替换 {replaced} 处)"

    def bash(self, data: dict) -> str:
        command = str(data["command"])
        cwd_raw = data.get("cwd")
        timeout = int(data.get("timeout", 120))
        cwd = self._resolve_path(str(cwd_raw)) if cwd_raw else self.workdir
        if not cwd.exists() or not cwd.is_dir():
            raise ValueError(f"无效目录: {cwd}")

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
        return output[:50000]

    # ── Memory tools ─────────────────────────────────────────────────

    def memory_save(self, data: dict) -> str:
        return self.memory.save(
            category=str(data["category"]),
            key=str(data["key"]),
            content=str(data["content"]),
        )

    def memory_recall(self, data: dict) -> str:
        return self.memory.recall(query=str(data["query"]))

    def memory_list(self, data: dict) -> str:
        return self.memory.list_memories(category=data.get("category"))

    def memory_delete(self, data: dict) -> str:
        return self.memory.delete(
            category=str(data["category"]),
            key=str(data["key"]),
        )

    # ── Journal tools ────────────────────────────────────────────────

    def journal_write(self, data: dict) -> str:
        return self.journal.write(
            content=str(data["content"]),
            date=data.get("date"),
        )

    def journal_read(self, data: dict) -> str:
        return self.journal.read(date=data.get("date"))

    def journal_list(self, data: dict) -> str:
        return self.journal.list_entries(days=int(data.get("days", 7)))

    # ── Mood tools ───────────────────────────────────────────────────

    def mood_log(self, data: dict) -> str:
        return self.mood.log(
            mood=str(data["mood"]),
            intensity=int(data["intensity"]),
            note=str(data.get("note", "")),
        )

    def mood_trend(self, data: dict) -> str:
        return self.mood.trend(days=int(data.get("days", 7)))

    # ── Soul tools ──────────────────────────────────────────────────

    def soul_read(self, data: dict) -> str:
        return self.soul.read()

    def soul_update(self, data: dict) -> str:
        return self.soul.write(content=str(data["content"]))

    # ── Web tools ─────────────────────────────────────────────────────

    def web_search(self, data: dict) -> str:
        query = str(data["query"])
        max_results = int(data.get("max_results", 5))

        try:
            from duckduckgo_search import DDGS
        except ImportError:
            return "Error: duckduckgo-search 未安装，请运行 pip install duckduckgo-search"

        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(query, max_results=max_results))
        except Exception as exc:
            return f"搜索失败: {exc}"

        if not results:
            return f"没有找到关于「{query}」的结果。"

        parts = [f"搜索「{query}」的结果：\n"]
        for i, r in enumerate(results, 1):
            title = r.get("title", "")
            href = r.get("href", "")
            body = r.get("body", "")
            parts.append(f"{i}. {title}\n   {href}\n   {body}\n")
        return "\n".join(parts)

    def web_fetch(self, data: dict) -> str:
        url = str(data["url"])
        max_chars = int(data.get("max_chars", 20000))

        if not url.startswith(("http://", "https://")):
            return "Error: URL 必须以 http:// 或 https:// 开头"

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Gouzi/1.0 (companion agent)"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                content_type = resp.headers.get("Content-Type", "")
                raw = resp.read(500_000)  # cap at 500KB
        except urllib.error.HTTPError as exc:
            return f"HTTP 错误 {exc.code}: {exc.reason}"
        except urllib.error.URLError as exc:
            return f"请求失败: {exc.reason}"
        except Exception as exc:
            return f"请求失败: {exc}"

        # Decode
        encoding = "utf-8"
        if "charset=" in content_type:
            encoding = content_type.split("charset=")[-1].split(";")[0].strip()
        try:
            text = raw.decode(encoding, errors="replace")
        except (LookupError, UnicodeDecodeError):
            text = raw.decode("utf-8", errors="replace")

        # If HTML, extract text
        if "html" in content_type.lower():
            extractor = _HTMLTextExtractor()
            try:
                extractor.feed(text)
                text = extractor.get_text()
            except Exception:
                pass  # fall back to raw text

        if len(text) > max_chars:
            text = text[:max_chars] + f"\n\n[内容已截断，共 {len(text)} 字符，只显示前 {max_chars} 字符]"

        return f"[web_fetch] {url}\n\n{text}"

    # ── Internal helpers ─────────────────────────────────────────────

    def _resolve_path(self, raw_path: str) -> Path:
        path = Path(raw_path)
        resolved = (self.workdir / path).resolve() if not path.is_absolute() else path.resolve()
        try:
            resolved.relative_to(self.workdir)
        except ValueError as exc:
            raise ValueError(f"路径超出工作区范围: {raw_path}") from exc
        return resolved
