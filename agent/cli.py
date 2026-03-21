from __future__ import annotations

import argparse
import builtins
import getpass
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import InMemoryHistory

from agent.mcp_client import McpManager, load_mcp_config
from agent.memory.embeddings import create_embedding_provider
from agent.providers.auth import CredentialStore
from agent.providers.catalog import MODEL_ALIASES, list_models
from agent.providers.factory import build_provider, switch_provider
from agent.runtime import AgentSession
from agent.scenes import SCENE_MODES, SCENE_SHORTCUTS
from agent.skills_loader import load_skill_body, load_skills_index
from agent.tools import ToolRegistry


# ── Slash-command definitions for autocomplete ───────────────────────

SLASH_COMMANDS: dict[str, str] = {
    "/help": "看看狗子现在能怎么陪你",
    "/mood": "看看最近的心情变化",
    "/journal": "翻翻最近写下的日记",
    "/memory": "看看狗子记住了什么",
    "/forget": "清空某类记忆",
    "/mode": "切换陪伴场景 (倾听/解压/复盘/鼓励/深夜/日记)",
    "/mcp": "查看 MCP 服务器连接状态",
    "/model": "查看或切换模型",
    "/models": "列出可用模型",
    "/login": "保存 API Key",
    "/logout": "移除 API Key",
    "/soul": "查看狗子的关系理解摘要",
    "/status": "查看当前会话状态",
    "/compact": "压缩对话上下文",
    "/clear": "清屏",
    "/quit": "退出",
}

_PROVIDER_NAMES = ("anthropic", "openai", "gemini")

_SCENE_MODES = SCENE_MODES
_SCENE_SHORTCUTS = SCENE_SHORTCUTS


class SlashCompleter(Completer):
    """Autocomplete slash commands with context-aware sub-options."""

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/"):
            return

        parts = text.split(None, 1)
        cmd = parts[0]
        has_space = " " in text

        if not has_space:
            for name, desc in SLASH_COMMANDS.items():
                if name.startswith(cmd):
                    yield Completion(
                        name,
                        start_position=-len(cmd),
                        display=name,
                        display_meta=desc,
                    )
        else:
            arg = parts[1] if len(parts) > 1 else ""
            if cmd in ("/login", "/logout"):
                for p in _PROVIDER_NAMES:
                    if p.startswith(arg.lower()):
                        yield Completion(p, start_position=-len(arg))
            elif cmd == "/model":
                for alias in MODEL_ALIASES:
                    if alias.startswith(arg.lower()):
                        provider, model_id = MODEL_ALIASES[alias]
                        yield Completion(
                            alias,
                            start_position=-len(arg),
                            display=alias,
                            display_meta=f"{provider}/{model_id}",
                        )
            elif cmd == "/mode":
                for mode_name, mode_desc in _SCENE_MODES.items():
                    if mode_name.startswith(arg):
                        yield Completion(
                            mode_name,
                            start_position=-len(arg),
                            display=mode_name,
                            display_meta=mode_desc,
                        )
            elif cmd == "/forget":
                for cat in ("profile", "people", "milestones", "preferences", "topics"):
                    if cat.startswith(arg.lower()):
                        yield Completion(cat, start_position=-len(arg))
            elif cmd == "/soul":
                if "reset".startswith(arg.lower()):
                    yield Completion("reset", start_position=-len(arg), display_meta="重置灵魂档案")


# ── Styling ──────────────────────────────────────────────────────────

ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "cyan": "\033[36m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "red": "\033[31m",
    "magenta": "\033[35m",
}

_COLOR_ENABLED = False


def _supports_color() -> bool:
    return bool(sys.stdout.isatty() and os.getenv("NO_COLOR") is None)


def style(text: str, *styles: str) -> str:
    if not _COLOR_ENABLED or not styles:
        return text
    prefix = "".join(ANSI.get(s, "") for s in styles)
    return f"{prefix}{text}{ANSI['reset']}"


def ui_label(name: str, color: str = "blue") -> str:
    return style(f"[{name}]", "bold", color)


# ── Parser ───────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gouzi - 你的情感陪伴 AI")
    parser.add_argument("--workdir", default=".", help="数据存储目录")
    parser.add_argument("--model", default=None, help="模型 (sonnet, flash, gpt-4o ...)")
    parser.add_argument("--show-tools", action="store_true", help="显示工具调用详情")
    parser.add_argument("--show-usage", action="store_true", help="显示 token 用量")
    parser.add_argument("--no-color", action="store_true", help="禁用颜色")
    parser.add_argument("--no-stream", action="store_true", help="禁用流式输出")
    return parser


# ── Help & Banner ────────────────────────────────────────────────────

def print_help():
    print(style("我能怎么陪你", "bold", "cyan"))
    print("  今天怎么样       想随便聊聊、说说现在的状态")
    print("  睡前复盘         想把今天慢慢收住，理一理感受")
    print("  低落陪伴         想先被接住，不想听太多建议")
    print()
    print(style("你也可以直接说：", "bold", "magenta"))
    print("  我今天有点累")
    print("  帮我整理成今天的日记")
    print("  你还记得我上次提过的那件事吗")
    print()
    print(style("如果你想主动使用命令：", "bold", "green"))
    print("  /mood             看看最近的心情变化")
    print("  /journal          翻翻最近写下的日记")
    print("  /memory           看看狗子记住了什么")
    print("  /forget <分类>    清空某个分类的记忆")
    print("  /mode <模式>      切换陪伴场景")
    print("  /mcp              查看 MCP 服务器状态")
    print("  /soul             查看关系理解摘要")
    print("  /soul reset       重置关系理解摘要")
    print("  /model [名称]     查看或切换模型")
    print("  /models           列出所有可用模型")
    print("  /login <provider> 保存 API Key (anthropic/openai/gemini)")
    print("  /logout <provider> 移除 API Key")
    print("  /status           查看当前会话状态")
    print("  /compact          压缩对话上下文")
    print("  /clear            清屏")
    print("  /quit             退出")


def print_banner(session: AgentSession):
    print(style("=" * 52, "cyan"))
    print(style("  嗨，我是狗子", "bold", "cyan") + style("  会记住你、陪你复盘、接住情绪的本地伙伴", "dim"))
    print(style("  不用先学命令，直接把今天的状态告诉我就行", "dim"))
    print()
    print(f"  {ui_label('model', 'green')} {session.provider.name} ({session.provider.model})")
    # Show today's mood if available
    mood_today = session.tool_registry._handlers.mood.today()
    if "还没有" not in mood_today:
        print(f"  {ui_label('mood', 'yellow')} {mood_today}")
    else:
        print(f"  {ui_label('mood', 'yellow')} 今天还没有记录心情")
    mcp = getattr(session.tool_registry, "_mcp", None)
    if mcp and mcp._started and mcp._sessions:
        servers = ", ".join(mcp._sessions.keys())
        tool_count = len(mcp._tool_map)
        print(f"  {ui_label('mcp', 'cyan')} {servers} ({tool_count} tools)")
    skills = load_skills_index()
    if skills:
        names = ", ".join(s["name"] for s in skills)
        print(f"  {ui_label('modes', 'magenta')} {names}")
    print()
    print(style("  你可以这样开始：", "bold", "cyan"))
    print("    今天怎么样")
    print("    睡前复盘")
    print("    低落陪伴")
    print()
    print(f"  {style('Tip:', 'dim')} 输入 /help 看陪伴入口；直接打字也能开始")
    print(style("=" * 52, "cyan"))


def maybe_handle_scene_shortcut(query: str, session: AgentSession) -> bool:
    normalized = " ".join(query.strip().split())
    matched = _SCENE_SHORTCUTS.get(normalized)
    if not matched:
        return False

    mode_name, starter_prompt, intro = matched
    body = load_skill_body(mode_name)
    if body is None:
        return False

    session.set_mode(mode_name, body)
    print(ui_label("scene", "magenta") + f" 已进入「{mode_name}」场景")
    print(style(intro, "dim"))
    print()

    result = session.run_turn(starter_prompt)
    if result.text:
        print(result.text)
    print()
    return True


# ── Credential store ─────────────────────────────────────────────────

_credential_store = CredentialStore()


# ── Slash command handler ────────────────────────────────────────────

def handle_slash_command(raw: str, session: AgentSession) -> bool:
    command = raw.strip()

    if command == "/help":
        print_help()
        return True

    if command == "/mood":
        trend = session.tool_registry._handlers.mood.trend(days=7)
        print(ui_label("mood", "yellow"))
        print(trend)
        return True

    if command == "/journal":
        entries = session.tool_registry._handlers.journal.list_entries(days=7)
        print(ui_label("journal", "cyan"))
        print(entries)
        return True

    if command == "/memory":
        memories = session.tool_registry._handlers.memory.list_memories()
        print(ui_label("memory", "magenta"))
        print(memories)
        return True

    if command.startswith("/forget"):
        parts = command.split(None, 1)
        if len(parts) < 2:
            print("用法: /forget <分类>  (profile, people, milestones, preferences, topics)")
            print("这会清空该分类下的所有记忆。")
            return True
        category = parts[1].strip().lower()
        result = session.tool_registry._handlers.memory.clear_category(category)
        print(ui_label("forget", "yellow"))
        print(result)
        return True

    if command == "/soul" or command.startswith("/soul "):
        parts = command.split(None, 1)
        arg = parts[1].strip() if len(parts) > 1 else None
        if arg == "reset":
            result = session.tool_registry._handlers.soul.reset()
            print(ui_label("soul", "magenta") + f" {result}")
            return True
        content = session.tool_registry._handlers.soul.read()
        print(ui_label("soul", "magenta"))
        print(content)
        return True

    if command == "/compact":
        print(ui_label("compact", "cyan"))
        print(session.manual_compact())
        return True

    # ── /mode <name> ─────────────────────────────────────────────
    if command == "/mode" or command.startswith("/mode "):
        parts = command.split(None, 1)
        mode_name = parts[1].strip() if len(parts) > 1 else None
        if not mode_name:
            print(ui_label("mode", "magenta") + " 可用陪伴场景:")
            for name, desc in _SCENE_MODES.items():
                print(f"  {style(name, 'bold', 'magenta')}: {desc}")
            return True
        # Try loading as a skill
        body = load_skill_body(mode_name)
        if body is None:
            print(ui_label("error", "red") + f" 未知模式「{mode_name}」。可选: {', '.join(_SCENE_MODES)}")
            return True
        session.set_mode(mode_name, body)
        print(ui_label("mode", "magenta") + f" 已切换到「{mode_name}」模式")
        if mode_name in _SCENE_MODES:
            print(style(_SCENE_MODES[mode_name], "dim"))
        return True

    # ── /mcp ──────────────────────────────────────────────────────
    if command == "/mcp":
        mcp = getattr(session.tool_registry, "_mcp", None)
        print(ui_label("mcp", "cyan"))
        if mcp:
            print(mcp.status())
        else:
            print("  MCP 未启用（工作区下无 mcp.json）")
        return True

    # ── /model [spec] ────────────────────────────────────────────
    if command == "/model":
        print(ui_label("model", "cyan") + f" {session.provider.name}: {session.provider.model}")
        return True
    if command.startswith("/model "):
        spec = command[7:].strip()
        if not spec:
            print(ui_label("model", "cyan") + f" {session.provider.name}: {session.provider.model}")
            return True
        try:
            new_provider = switch_provider(
                current=session.provider,
                model_spec=spec,
                credential_store=_credential_store,
            )
            session.provider = new_provider
            print(
                ui_label("model", "cyan")
                + f" 已切换到 {style(new_provider.name, 'bold', 'green')}"
                + f": {style(new_provider.model, 'bold')}"
            )
        except (ValueError, RuntimeError) as exc:
            print(ui_label("error", "red") + f" {exc}")
        return True

    if command == "/models":
        print(ui_label("models", "cyan") + " 可用模型:")
        for info in list_models():
            marker = " *" if (
                info.provider == session.provider.name
                and info.model_id == session.provider.model
            ) else ""
            print(f"  {style(info.display_name, 'bold', 'green'):16s} -> {info.provider}/{info.model_id}{marker}")
        print()
        print(style("Tip:", "dim") + " 使用 /model <别名> 切换")
        return True

    # ── /login [provider] ────────────────────────────────────────
    if command == "/login" or command.startswith("/login "):
        parts = command.split(None, 1)
        provider_name = parts[1].strip().lower() if len(parts) > 1 else None
        if not provider_name:
            print("用法: /login <provider>  (anthropic, openai, gemini)")
            return True
        if provider_name not in _PROVIDER_NAMES:
            print(ui_label("error", "red") + f" 未知 provider「{provider_name}」")
            return True
        try:
            api_key = getpass.getpass(f"请输入 {provider_name} 的 API Key: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消。")
            return True
        if not api_key:
            print("未输入 Key。")
            return True
        _credential_store.store(provider_name, api_key)
        print(ui_label("login", "green") + f" {provider_name} 的 API Key 已保存")
        if session.provider.name == provider_name:
            session.provider.set_api_key(api_key)
        return True

    # ── /logout [provider] ───────────────────────────────────────
    if command == "/logout" or command.startswith("/logout "):
        parts = command.split(None, 1)
        provider_name = parts[1].strip().lower() if len(parts) > 1 else None
        if not provider_name:
            print("用法: /logout <provider>  (anthropic, openai, gemini)")
            return True
        if _credential_store.remove(provider_name):
            print(ui_label("logout", "yellow") + f" 已移除 {provider_name} 的凭证")
        else:
            print(f"没有保存 {provider_name} 的凭证。")
        return True

    if command == "/status":
        print(ui_label("status", "cyan"))
        print(f"  消息数: {len(session.messages)}")
        print(f"  模型: {session.provider.name}/{session.provider.model}")
        print(f"  约 tokens: {session._estimate_tokens()}")
        stored = _credential_store.list_providers()
        if stored:
            print(f"  已保存凭证: {', '.join(stored)}")
        return True

    if command == "/clear":
        print("\033c", end="")
        return True

    if command == "/quit":
        return False

    print("未知命令，输入 /help 查看可用命令。")
    return True


# ── Main ─────────────────────────────────────────────────────────────

def main() -> None:
    global _COLOR_ENABLED
    load_dotenv(override=True)
    args = build_parser().parse_args()
    workdir = Path(args.workdir).resolve()
    _COLOR_ENABLED = _supports_color() and not args.no_color

    use_streaming = _supports_color() and not args.no_stream

    provider = build_provider(
        model_spec=args.model,
        credential_store=_credential_store,
    )
    emb_provider = create_embedding_provider(provider)

    # ── MCP ───────────────────────────────────────────────────
    mcp_configs = load_mcp_config(workdir)
    mcp_manager: McpManager | None = None
    if mcp_configs:
        mcp_manager = McpManager()
        mcp_errors = mcp_manager.start(mcp_configs)
        for err in mcp_errors:
            print(style(f"  ⚠ {err}", "yellow"))

    registry = ToolRegistry(
        workdir=workdir,
        embedding_provider=emb_provider,
        mcp_manager=mcp_manager,
    )

    on_token = None
    if use_streaming:
        def on_token(token: str) -> None:
            print(token, end="", flush=True)

    def approval_callback(request) -> bool:
        print()
        print(ui_label("approval", "yellow") + f" {request.summary}")
        if request.details:
            print(request.details)
        while True:
            answer = builtins.input("允许吗？[y/N]: ").strip().lower()
            if answer in {"y", "yes"}:
                return True
            if answer in {"", "n", "no"}:
                return False
            print("请输入 y 或 n。")

    session = AgentSession(
        provider=provider,
        tool_registry=registry,
        on_token=on_token,
        memory_manager=registry._handlers.memory,
        soul_manager=registry._handlers.soul,
        approval_callback=approval_callback,
    )

    print_banner(session)

    prompt_session = PromptSession(
        history=InMemoryHistory(),
        completer=SlashCompleter(),
        complete_while_typing=False,
    )

    while True:
        try:
            if _COLOR_ENABLED:
                query = prompt_session.prompt(
                    HTML("<b><ansigreen>狗子 &gt; </ansigreen></b>"),
                ).strip()
            else:
                query = prompt_session.prompt("狗子 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not query:
            continue
        if query.startswith("/"):
            should_continue = handle_slash_command(query, session)
            if not should_continue:
                break
            print()
            continue

        if maybe_handle_scene_shortcut(query, session):
            continue

        result = session.run_turn(query)

        if args.show_tools and result.tool_events:
            if result.streamed:
                print()
            print(ui_label("tools", "yellow"))
            for event in result.tool_events:
                print(f"  {event}")

        if result.streamed:
            print()
        elif result.text:
            print(result.text)

        if args.show_usage and result.usage:
            usage = result.usage
            usage_text = (
                f"in={usage.get('input_tokens')} "
                f"out={usage.get('output_tokens')} "
                f"total={usage.get('total_tokens')}"
            )
            print(ui_label("usage", "green") + f" {usage_text}")
        print()


if __name__ == "__main__":
    main()
