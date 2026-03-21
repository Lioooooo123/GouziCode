"""FastAPI application — entry point for the Gouzi API server."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agent.server.routes_rest import router as rest_router, _holder as _rest_holder
from agent.server.routes_ws import push_proactive, router as ws_router
from agent.server.session_holder import SessionHolder

logger = logging.getLogger("gouzi.server")

_session_holder: Optional[SessionHolder] = None


def get_holder() -> SessionHolder:
    """Get the global SessionHolder (used by routes)."""
    if _session_holder is None:
        raise RuntimeError("Server not started")
    return _session_holder


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    global _session_holder

    workdir = Path(app.state.workdir) if hasattr(app.state, "workdir") else Path(".")
    _session_holder = SessionHolder(workdir=workdir)

    logger.info("Starting Gouzi server (workdir=%s)", _session_holder.workdir)
    mcp_errors = _session_holder.start()
    for err in mcp_errors:
        logger.warning("MCP: %s", err)

    # Bind to event loop and wire proactive delivery to all connected WS clients.
    loop = asyncio.get_event_loop()
    _session_holder.bind_loop(loop)

    def _on_proactive(message) -> None:
        asyncio.run_coroutine_threadsafe(
            push_proactive(text=message.text, source=message.source),
            loop,
        )

    _session_holder.set_proactive_callback(_on_proactive)
    _session_holder.start_scheduler()

    logger.info(
        "Ready — model=%s/%s, tools=%d",
        _session_holder.provider.name,
        _session_holder.provider.model,
        len(_session_holder.registry.list_specs()),
    )

    yield

    logger.info("Shutting down…")
    _session_holder.shutdown()
    _session_holder = None


def create_app(workdir: str = ".") -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Gouzi API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.workdir = workdir

    # CORS — allow local clients (SwiftUI app, browser dev tools)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Override the REST dependency so routes can access the holder
    def holder_dependency():
        return get_holder()

    app.dependency_overrides[_rest_holder] = holder_dependency

    # Include routers
    app.include_router(rest_router)
    app.include_router(ws_router)

    return app


def start_server(workdir: str = ".", host: str = "127.0.0.1", port: int = 9741) -> None:
    """Start the server (blocking)."""
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    app = create_app(workdir=workdir)
    uvicorn.run(app, host=host, port=port, log_level="info")
