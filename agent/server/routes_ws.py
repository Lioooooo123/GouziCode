"""WebSocket handler for real-time chat, streaming, and tool approval."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from agent.server.bridge import Bridge

router = APIRouter()
logger = logging.getLogger("gouzi.ws")

# Connected WebSocket clients
_clients: set[WebSocket] = set()


async def broadcast(msg: dict[str, Any]) -> None:
    """Send a JSON message to all connected WebSocket clients."""
    dead: list[WebSocket] = []
    for ws in _clients:
        try:
            await ws.send_json(msg)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _clients.discard(ws)


async def push_proactive(text: str, source: str = "") -> None:
    """Broadcast a proactive-care message to all currently connected clients."""
    await broadcast({"type": "proactive", "text": text, "source": source})


@router.websocket("/ws/chat")
async def ws_chat(websocket: WebSocket):
    """Main WebSocket endpoint for chat interaction."""
    from agent.server.app import get_holder

    holder = get_holder()
    bridge = holder.bridge

    await websocket.accept()
    _clients.add(websocket)
    logger.info("Client connected (%d total)", len(_clients))

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid JSON"})
                continue

            msg_type = msg.get("type")

            if msg_type == "message":
                await _handle_chat(websocket, holder, bridge, msg)
            elif msg_type == "approval_response":
                _handle_approval(bridge, msg)
            elif msg_type == "command":
                await _handle_command(websocket, holder, msg)
            else:
                await websocket.send_json(
                    {"type": "error", "message": f"Unknown message type: {msg_type}"}
                )

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.exception("WebSocket error: %s", exc)
    finally:
        _clients.discard(websocket)
        logger.info("Client disconnected (%d remaining)", len(_clients))


# ── Handlers ──────────────────────────────────────────────────


async def _handle_chat(
    websocket: WebSocket,
    holder,
    bridge: Bridge,
    msg: dict,
) -> None:
    """Run an agent turn, streaming tokens and approval requests back."""
    text = msg.get("text", "").strip()
    if not text:
        await websocket.send_json({"type": "error", "message": "Empty message"})
        return

    holder.mark_user_activity()
    session = holder.session
    if session is None:
        await websocket.send_json({"type": "error", "message": "Session not ready"})
        return

    # Run the synchronous agent turn in a background thread
    turn_task = asyncio.get_event_loop().run_in_executor(
        None, session.run_turn, text
    )

    # Concurrently drain token queue and approval requests while turn runs
    while not turn_task.done():
        # Drain tokens
        token_msg = await bridge.wait_token(timeout=0.05)
        if token_msg:
            if token_msg.get("type") == "_turn_done":
                break
            await broadcast(token_msg)

        # Check for approval requests
        approval_msg = await bridge.get_approval_request()
        if approval_msg:
            await broadcast(approval_msg)

    # Drain any remaining tokens
    remaining = await bridge.drain_tokens()
    for item in remaining:
        if item.get("type") != "_turn_done":
            await broadcast(item)

    # Get the final result
    try:
        result = await asyncio.wrap_future(turn_task) if not turn_task.done() else turn_task.result()
    except Exception as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
        return

    # Send turn_complete to all clients
    await broadcast({
        "type": "turn_complete",
        "text": result.text,
        "tool_events": result.tool_events,
        "usage": result.usage,
    })


def _handle_approval(bridge: Bridge, msg: dict) -> None:
    """Resolve a pending tool approval."""
    request_id = msg.get("request_id", "")
    approved = bool(msg.get("approved", False))
    bridge.resolve(request_id, approved)


async def _handle_command(websocket: WebSocket, holder, msg: dict) -> None:
    """Handle slash-command-style operations."""
    name = msg.get("name", "")
    args = msg.get("args", {})

    try:
        if name == "compact":
            result = holder.session.manual_compact()
            await websocket.send_json({"type": "turn_complete", "text": result, "tool_events": []})

        elif name == "mode":
            mode_name = args.get("name", "")
            if holder.switch_mode(mode_name):
                await websocket.send_json({
                    "type": "turn_complete",
                    "text": f"已切换到「{mode_name}」模式",
                    "tool_events": [],
                })
            else:
                await websocket.send_json({"type": "error", "message": f"未知模式「{mode_name}」"})

        elif name == "model":
            spec = args.get("spec", "")
            desc = holder.switch_model(spec)
            await websocket.send_json({
                "type": "turn_complete",
                "text": f"已切换到 {desc}",
                "tool_events": [],
            })

        else:
            await websocket.send_json({"type": "error", "message": f"Unknown command: {name}"})

    except Exception as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
