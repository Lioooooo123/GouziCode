"""Sync ↔ async bridge for tool approval and token streaming.

The agent loop (AgentSession.run_turn) is synchronous and runs in a
background thread.  The FastAPI WebSocket handler is async.  This module
bridges the two worlds:

* **Token streaming** — the agent's ``on_token`` callback pushes tokens
  into an ``asyncio.Queue`` that the WebSocket handler drains.
* **Tool approval** — when ToolRegistry needs human approval it calls
  ``sync_approval_callback`` which blocks the agent thread; the
  WebSocket handler calls ``resolve`` to unblock it.
"""
from __future__ import annotations

import asyncio
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from agent.tools.models import ApprovalRequest


@dataclass
class PendingApproval:
    request_id: str
    request: ApprovalRequest
    event: threading.Event = field(default_factory=threading.Event)
    result: bool = False


class Bridge:
    """Bridges the sync agent thread with the async WebSocket layer."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        # Token streaming
        self._token_queue: asyncio.Queue[dict[str, Any]] | None = None
        # Approval
        self._pending: dict[str, PendingApproval] = {}
        self._lock = threading.Lock()
        # Approval requests that need to be broadcast to clients
        self._approval_queue: asyncio.Queue[dict[str, Any]] | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Call once from the async side to bind the running event loop."""
        self._loop = loop
        self._token_queue = asyncio.Queue()
        self._approval_queue = asyncio.Queue()

    # ── Token streaming (called from agent thread) ────────────

    def on_token(self, token: str) -> None:
        """on_token callback for AgentSession — thread-safe."""
        if self._loop and self._token_queue is not None:
            asyncio.run_coroutine_threadsafe(
                self._token_queue.put({"type": "token", "text": token}),
                self._loop,
            )

    async def drain_tokens(self) -> list[dict[str, Any]]:
        """Drain all currently queued tokens (non-blocking)."""
        items: list[dict[str, Any]] = []
        if self._token_queue is None:
            return items
        while not self._token_queue.empty():
            try:
                items.append(self._token_queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        return items

    async def wait_token(self, timeout: float = 0.1) -> dict[str, Any] | None:
        """Wait for a single token with timeout."""
        if self._token_queue is None:
            return None
        try:
            return await asyncio.wait_for(self._token_queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None

    # ── Tool approval (called from agent thread) ──────────────

    def sync_approval_callback(self, request: ApprovalRequest) -> bool:
        """Blocks the agent thread until a client responds or timeout."""
        request_id = uuid.uuid4().hex[:12]
        pending = PendingApproval(request_id=request_id, request=request)

        with self._lock:
            self._pending[request_id] = pending

        # Push approval request to async queue for broadcast
        if self._loop and self._approval_queue is not None:
            asyncio.run_coroutine_threadsafe(
                self._approval_queue.put({
                    "type": "approval_request",
                    "request_id": request_id,
                    "tool_name": request.tool_name,
                    "summary": request.summary,
                    "details": request.details,
                }),
                self._loop,
            )

        # Block until resolved (2 min timeout → deny)
        if not pending.event.wait(timeout=120):
            with self._lock:
                self._pending.pop(request_id, None)
            return False

        with self._lock:
            self._pending.pop(request_id, None)
        return pending.result

    async def get_approval_request(self) -> dict[str, Any] | None:
        """Wait for the next approval request from the agent thread."""
        if self._approval_queue is None:
            return None
        try:
            return await asyncio.wait_for(self._approval_queue.get(), timeout=0.1)
        except asyncio.TimeoutError:
            return None

    def resolve(self, request_id: str, approved: bool) -> bool:
        """Called from async WebSocket handler to unblock the agent thread.

        Returns True if the request was found and resolved.
        """
        with self._lock:
            pending = self._pending.get(request_id)
        if pending is None:
            return False
        pending.result = approved
        pending.event.set()
        return True

    # ── Turn completion signal ────────────────────────────────

    async def signal_turn_done(self) -> None:
        """Push a sentinel so the WebSocket handler knows the turn ended."""
        if self._token_queue is not None:
            await self._token_queue.put({"type": "_turn_done"})
