"""Format messages for Telegram (4096 char limit, plain text)."""
from __future__ import annotations

import re

# Telegram message limit
MAX_LEN = 4096


def strip_markdown(text: str) -> str:
    """Remove common Markdown formatting, producing clean plain text."""
    # Code blocks: ```lang\ncode\n``` → code
    text = re.sub(r"```\w*\n?(.*?)```", r"\1", text, flags=re.DOTALL)
    # Inline code: `code` → code
    text = re.sub(r"`(.+?)`", r"\1", text)
    # Bold/italic: **text**, __text__, *text*, _text_
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"\1", text)
    # Strikethrough: ~~text~~
    text = re.sub(r"~~(.+?)~~", r"\1", text)
    # Links: [text](url) → text (url)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    # Images: ![alt](url) → alt
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    # Headers: ### text → text
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    # Blockquotes: > text → text
    text = re.sub(r"^>\s?", "", text, flags=re.MULTILINE)
    # Horizontal rules
    text = re.sub(r"^[-*_]{3,}\s*$", "---", text, flags=re.MULTILINE)
    return text.strip()


def escape_md(text: str) -> str:
    """Escape Telegram MarkdownV2 special characters."""
    specials = r"_*[]()~`>#+-=|{}.!"
    return re.sub(f"([{re.escape(specials)}])", r"\\\1", text)


def split_message(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split long text into chunks that fit Telegram's limit."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break

        # Try to split at newline
        idx = text.rfind("\n", 0, limit)
        if idx == -1:
            # Try space
            idx = text.rfind(" ", 0, limit)
        if idx == -1:
            idx = limit

        chunks.append(text[:idx])
        text = text[idx:].lstrip("\n")

    return chunks


def format_tool_events(events: list) -> str:
    """Format tool events as a compact summary."""
    if not events:
        return ""

    lines = []
    for ev in events:
        if isinstance(ev, str):
            lines.append(f"  > {ev}")
        elif isinstance(ev, dict):
            name = ev.get("name", "unknown")
            approved = ev.get("approved", True)
            icon = "+" if approved else "x"
            lines.append(f"  [{icon}] {name}")

    return "\n".join(lines)


def format_approval(tool_name: str, summary: str, details: str) -> str:
    """Format an approval request for display."""
    msg = f"[Tool Request] {tool_name}\n{summary}"
    if details:
        # Truncate long details
        if len(details) > 500:
            details = details[:500] + "..."
        msg += f"\n\n{details}"
    return msg
