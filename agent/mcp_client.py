"""MCP (Model Context Protocol) client — connects to external tool servers."""
from __future__ import annotations

import asyncio
import json
import threading
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent.models import ToolSpec


# ── Config ────────────────────────────────────────────────────────────


@dataclass
class McpServerConfig:
    """One MCP server entry from mcp.json."""

    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None


def load_mcp_config(path: Path) -> list[McpServerConfig]:
    """Read *path*/mcp.json and return server configs (empty list if absent)."""
    config_file = path / "mcp.json"
    if not config_file.exists():
        return []
    raw = json.loads(config_file.read_text("utf-8"))
    servers = raw.get("mcpServers", {})
    return [
        McpServerConfig(
            name=name,
            command=spec["command"],
            args=spec.get("args", []),
            env=spec.get("env"),
        )
        for name, spec in servers.items()
    ]


# ── Manager ───────────────────────────────────────────────────────────


class McpManager:
    """Manages long-lived connections to MCP servers in a background event-loop.

    * ``start(configs)`` — spins up a daemon thread, connects to every server,
      discovers tools.  Blocks until ready (up to 30 s).
    * ``list_tool_specs()`` — returns all discovered tools as ``ToolSpec`` objects
      that slot straight into ``ToolRegistry``.
    * ``call_tool(name, arguments)`` — synchronous wrapper that forwards the
      call to the right MCP session via ``run_coroutine_threadsafe``.
    * ``shutdown()`` — tears everything down gracefully.
    """

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stack: AsyncExitStack | None = None
        self._sessions: dict[str, Any] = {}  # server_name -> ClientSession
        # full_tool_name -> (server_name, original_name, mcp Tool object)
        self._tool_map: dict[str, tuple[str, str, Any]] = {}
        self._server_names: list[str] = []
        self._started = False

    # ── public lifecycle ──────────────────────────────────────

    def start(self, configs: list[McpServerConfig]) -> list[str]:
        """Connect to all servers.  Returns a list of error strings (may be empty)."""
        if not configs:
            return []
        errors: list[str] = []
        self._loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _run() -> None:
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._init(configs, ready, errors))

        self._thread = threading.Thread(target=_run, daemon=True, name="mcp-loop")
        self._thread.start()
        ready.wait(timeout=30)
        self._started = True
        return errors

    def shutdown(self) -> None:
        if self._loop and self._started:
            asyncio.run_coroutine_threadsafe(self._cleanup(), self._loop)
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread:
                self._thread.join(timeout=5)
            self._started = False

    # ── tool interface ────────────────────────────────────────

    def list_tool_specs(self) -> list[ToolSpec]:
        specs: list[ToolSpec] = []
        for full_name, (_, _, tool) in self._tool_map.items():
            schema = (
                tool.inputSchema
                if hasattr(tool, "inputSchema") and tool.inputSchema
                else {"type": "object", "properties": {}}
            )
            specs.append(
                ToolSpec(
                    name=full_name,
                    description=getattr(tool, "description", "") or full_name,
                    input_schema=schema,
                )
            )
        return specs

    def has_tool(self, name: str) -> bool:
        return name in self._tool_map

    def call_tool(self, name: str, arguments: dict) -> str:
        if not self._loop or name not in self._tool_map:
            return f"Error: Unknown MCP tool '{name}'"
        server_name, orig_name, _ = self._tool_map[name]
        session = self._sessions.get(server_name)
        if session is None:
            return f"Error: MCP server '{server_name}' not connected"

        future = asyncio.run_coroutine_threadsafe(
            session.call_tool(orig_name, arguments), self._loop
        )
        try:
            result = future.result(timeout=60)
            if result.isError:
                parts = []
                for block in result.content:
                    if hasattr(block, "text"):
                        parts.append(block.text)
                return f"MCP tool error: {''.join(parts)}"
            parts = []
            for block in result.content:
                if hasattr(block, "text"):
                    parts.append(block.text)
                elif hasattr(block, "data"):
                    parts.append(f"[binary: {len(block.data)} bytes]")
            return "\n".join(parts) or "(no output)"
        except Exception as exc:
            return f"MCP tool error: {exc}"

    def status(self) -> str:
        """Human-readable status string."""
        if not self._started or not self._sessions:
            return "未连接任何 MCP 服务器"
        lines: list[str] = []
        for name in self._server_names:
            connected = name in self._sessions
            tools = [
                full
                for full, (sn, _, _) in self._tool_map.items()
                if sn == name
            ]
            mark = "●" if connected else "○"
            lines.append(f"  {mark} {name}  ({len(tools)} tools)")
            for t in tools:
                lines.append(f"      - {t}")
        return "\n".join(lines)

    # ── async internals ───────────────────────────────────────

    async def _init(
        self,
        configs: list[McpServerConfig],
        ready: threading.Event,
        errors: list[str],
    ) -> None:
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client, StdioServerParameters

        self._stack = AsyncExitStack()
        await self._stack.__aenter__()

        for cfg in configs:
            self._server_names.append(cfg.name)
            try:
                env = dict(cfg.env) if cfg.env else None
                params = StdioServerParameters(
                    command=cfg.command,
                    args=cfg.args,
                    env=env,
                )
                transport = await self._stack.enter_async_context(
                    stdio_client(params)
                )
                read_stream, write_stream = transport
                session: ClientSession = await self._stack.enter_async_context(
                    ClientSession(read_stream, write_stream)
                )
                await session.initialize()
                self._sessions[cfg.name] = session

                tools_result = await session.list_tools()
                for tool in tools_result.tools:
                    full_name = f"mcp__{cfg.name}__{tool.name}"
                    self._tool_map[full_name] = (cfg.name, tool.name, tool)
            except Exception as exc:
                errors.append(f"MCP '{cfg.name}': {exc}")

        ready.set()

        # Keep the event-loop alive so connections stay open.
        try:
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass

    async def _cleanup(self) -> None:
        if self._stack:
            try:
                await self._stack.aclose()
            except Exception:
                pass
