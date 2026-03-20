from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from mvp_agent.providers.factory import build_provider
from mvp_agent.runtime import AgentSession
from mvp_agent.tools import ApprovalRequest, ToolRegistry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Claude Code style single-agent CLI MVP")
    parser.add_argument(
        "--workdir",
        default=".",
        help="Workspace directory for file, task, and shell tools.",
    )
    parser.add_argument(
        "--show-tools",
        action="store_true",
        help="Print tool calls and tool result previews while the agent runs.",
    )
    parser.add_argument(
        "--show-usage",
        action="store_true",
        help="Print token usage after each completed turn when available.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI colors even when running in a TTY.",
    )
    return parser


def approval_prompt(request: ApprovalRequest) -> bool:
    print(ui_label("approval", "yellow") + f" {request.summary}")
    print(request.details.strip())
    answer = input("Allow? [y/N] ").strip().lower()
    return answer in {"y", "yes"}


ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "cyan": "\033[36m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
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


def print_help():
    print(style("Commands", "bold", "cyan"))
    print("  /help       Show available slash commands")
    print("  /tasks      Show persistent task board")
    print("  /bg         Show background tasks")
    print("  /worktrees  Show worktrees")
    print("  /compact    Compact the active conversation")
    print("  /model      Show current provider and model")
    print("  /status     Show quick runtime status")
    print("  /clear      Clear terminal screen")
    print("  /quit       Exit")


def print_banner(session: AgentSession, workdir: Path):
    print(style("=" * 72, "cyan"))
    print(style("MVP Agent CLI", "bold", "cyan"))
    print(style("Claude-style terminal workflow", "dim"))
    print(f"{ui_label('provider', 'green')} {session.provider.name} ({session.provider.model})")
    print(f"{ui_label('workdir', 'green')} {workdir}")
    print(f"{ui_label('hint', 'yellow')} Type /help for commands, /quit to exit")
    print(style("=" * 72, "cyan"))


def handle_slash_command(raw: str, session: AgentSession) -> bool:
    command = raw.strip()
    if command == "/help":
        print_help()
        return True
    if command == "/tasks":
        print(ui_label("tasks", "cyan"))
        print(session.tool_registry.task_manager.list_all())
        return True
    if command == "/bg":
        print(ui_label("background", "cyan"))
        print(session.tool_registry.background_manager.check())
        return True
    if command == "/worktrees":
        try:
            print(ui_label("worktrees", "cyan"))
            print(session.tool_registry.worktree_manager.list_all())
        except Exception as exc:
            print(f"Error: {exc}")
        return True
    if command == "/compact":
        print(ui_label("compact", "cyan"))
        print(session.manual_compact())
        return True
    if command == "/model":
        print(ui_label("model", "cyan") + f" {session.provider.name}: {session.provider.model}")
        return True
    if command == "/status":
        print(ui_label("status", "cyan"))
        print(f"messages={len(session.messages)}")
        print(f"provider={session.provider.name}")
        print(f"model={session.provider.model}")
        print(f"approx_tokens={session._estimate_tokens()}")
        return True
    if command == "/clear":
        print("\033c", end="")
        return True
    if command == "/quit":
        return False
    print("Unknown command. Use /help.")
    return True


def main() -> None:
    global _COLOR_ENABLED
    load_dotenv(override=True)
    args = build_parser().parse_args()
    workdir = Path(args.workdir).resolve()
    _COLOR_ENABLED = _supports_color() and not args.no_color

    provider = build_provider()
    registry = ToolRegistry(workdir=workdir)
    session = AgentSession(
        provider=provider,
        tool_registry=registry,
        approval_callback=approval_prompt,
    )

    print_banner(session, workdir)

    while True:
        try:
            query = input(style("mvp > ", "bold", "green")).strip()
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
        result = session.run_turn(query)
        if args.show_tools:
            print(ui_label("tools", "yellow"))
            for event in result.tool_events:
                print(f"- {event}")
        if result.text:
            print(ui_label("assistant", "blue"))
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
