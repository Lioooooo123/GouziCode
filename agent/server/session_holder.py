"""Singleton AgentSession manager for the server.

Initializes the same stack as cli.py:main() — provider, embedding,
MCP, ToolRegistry, AgentSession — but wired to the Bridge instead of
terminal I/O.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from dotenv import load_dotenv

from agent.mcp_client import McpManager, load_mcp_config
from agent.memory.embeddings import create_embedding_provider
from agent.models import TextBlock, user_text_message
from agent.proactive import ProactiveEngine, ProactiveMessage
from agent.providers.auth import CredentialStore
from agent.providers.catalog import list_models as catalog_list_models
from agent.providers.factory import build_provider, switch_provider
from agent.runtime import AgentSession
from agent.scheduler import ProactiveScheduler
from agent.server.bridge import Bridge
from agent.skills_loader import load_skill_body
from agent.soul_evolution import SoulEvolutionEngine
from agent.temporal import TemporalEngine
from agent.tools import ToolRegistry
from agent.exporter import ExportResult, export_report

logger = logging.getLogger("gouzi.session_holder")


class SessionHolder:
    """Holds a single AgentSession and its supporting infrastructure."""

    def __init__(self, workdir: Path | None = None):
        load_dotenv(override=True)
        self.workdir = (workdir or Path(".")).resolve()
        self.bridge = Bridge()
        self._credential_store = CredentialStore()
        self._provider_lock = threading.Lock()
        self._proactive_callback: Callable[[ProactiveMessage], None] | None = None
        self._last_user_activity_at = 0.0

        # Initialized in .start()
        self.provider = None
        self.registry: Optional[ToolRegistry] = None
        self.session: Optional[AgentSession] = None
        self._mcp_manager: Optional[McpManager] = None
        self.temporal: Optional[TemporalEngine] = None
        self.proactive: Optional[ProactiveEngine] = None
        self.scheduler: Optional[ProactiveScheduler] = None
        self.soul_evolution: Optional[SoulEvolutionEngine] = None

        # Auth token for client connections
        self.auth_token: str = secrets.token_urlsafe(32)

    # ── Lifecycle ──────────────────────────────────────────────

    def start(self) -> list[str]:
        """Initialize everything.  Returns list of MCP errors (may be empty)."""
        self.provider = build_provider(credential_store=self._credential_store)
        emb_provider = create_embedding_provider(self.provider)

        # MCP
        mcp_errors: list[str] = []
        mcp_configs = load_mcp_config(self.workdir)
        if mcp_configs:
            self._mcp_manager = McpManager()
            mcp_errors = self._mcp_manager.start(mcp_configs)

        self.registry = ToolRegistry(
            workdir=self.workdir,
            embedding_provider=emb_provider,
            mcp_manager=self._mcp_manager,
        )
        self.temporal = TemporalEngine(
            mood_tracker=self.registry.mood,
            journal_manager=self.registry.journal,
            memory_manager=self.registry.memory,
            base_dir=self.workdir / ".insights",
        )

        self.session = AgentSession(
            provider=self.provider,
            tool_registry=self.registry,
            on_token=self.bridge.on_token,
            memory_manager=self.registry.memory,
            soul_manager=self.registry.soul,
            temporal_engine=self.temporal,
            approval_callback=self.bridge.sync_approval_callback,
            provider_lock=self._provider_lock,
        )

        self.proactive = ProactiveEngine(
            temporal=self.temporal,
            llm_generate=self._generate_proactive_text,
            get_last_user_activity=self.get_last_user_activity,
            state_dir=self.workdir / ".scheduler",
        )
        self.soul_evolution = SoulEvolutionEngine(
            soul_manager=self.registry.soul,
            temporal=self.temporal,
            llm_generate=self._generate_soul_update,
            state_path=self.workdir / ".scheduler" / "soul_evolution_state.json",
        )
        self.scheduler = ProactiveScheduler(
            temporal=self.temporal,
            proactive=self.proactive,
            notify_callback=self._dispatch_proactive,
            state_path=self.workdir / ".scheduler" / "state.json",
            daily_callback=self._on_daily_analysis,
        )

        # Write auth token for clients to read
        token_path = self.workdir / ".gouzi_server_token"
        token_path.write_text(self.auth_token)

        return mcp_errors

    def shutdown(self) -> None:
        if self.scheduler:
            self.scheduler.stop()
        if self._mcp_manager:
            self._mcp_manager.shutdown()
        if self.temporal:
            self.temporal.close()
        if self.registry:
            self.registry.memory.close()
        # Clean up token file
        token_path = self.workdir / ".gouzi_server_token"
        if token_path.exists():
            token_path.unlink()

    # ── Convenience ────────────────────────────────────────────

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.bridge.bind_loop(loop)

    def set_proactive_callback(self, callback: Callable[[ProactiveMessage], None]) -> None:
        self._proactive_callback = callback

    def start_scheduler(self) -> None:
        if self.scheduler:
            self.scheduler.start()

    def mark_user_activity(self, at: float | None = None) -> None:
        ts = at or time.time()
        self._last_user_activity_at = ts
        if self.proactive:
            self.proactive.on_user_activity(ts)

    def get_last_user_activity(self) -> float | None:
        return self._last_user_activity_at or None

    def switch_model(self, spec: str) -> str:
        """Switch model, returns description string."""
        new_provider = switch_provider(
            current=self.provider,
            model_spec=spec,
            credential_store=self._credential_store,
        )
        with self._provider_lock:
            self.provider = new_provider
            self.session.provider = new_provider
            # Keep auto-memory extraction using the latest provider.
            if getattr(self.session, "_extractor", None):
                self.session._extractor._provider = new_provider  # noqa: SLF001
        return f"{new_provider.name}/{new_provider.model}"

    def switch_mode(self, mode_name: str) -> bool:
        """Switch scene mode. Returns True on success."""
        body = load_skill_body(mode_name)
        if body is None:
            return False
        self.session.set_mode(mode_name, body)
        return True

    def list_models(self) -> list[dict]:
        models = []
        for info in catalog_list_models():
            models.append({
                "display_name": info.display_name,
                "provider": info.provider,
                "model_id": info.model_id,
                "active": (
                    info.provider == self.provider.name
                    and info.model_id == self.provider.model
                ),
            })
        return models

    def export_report(self, days: int = 30) -> ExportResult:
        if self.registry is None or self.session is None:
            raise RuntimeError("Session not initialized")
        return export_report(
            workdir=self.workdir,
            registry=self.registry,
            session=self.session,
            temporal=self.temporal,
            days=days,
        )

    # ── Proactive generation + dispatch ────────────────────────

    def _dispatch_proactive(self, message: ProactiveMessage) -> None:
        if self._proactive_callback is None:
            logger.info("Proactive message skipped (no callback): %s", message.text)
            return
        try:
            self._proactive_callback(message)
        except Exception as exc:
            logger.warning("Proactive callback failed: %s", exc)

    def _generate_proactive_text(self, payload: str) -> str:
        if self.provider is None:
            raise RuntimeError("Provider not initialized")
        system = (
            "你是一个温暖克制的陪伴 AI，负责生成主动关怀消息。"
            "请根据输入上下文写一句自然、真诚、不打扰的问候。"
            "避免说教和模板感。"
        )
        with self._provider_lock:
            turn = self.provider.generate(
                system_prompt=system,
                messages=[user_text_message(payload)],
                tools=[],
            )
        text = "".join(
            block.text for block in turn.as_message().blocks if isinstance(block, TextBlock)
        ).strip()
        if text:
            return text
        return "我来轻轻问候你一下，今天还好吗？"

    def _generate_soul_update(self, payload: str) -> str:
        if self.provider is None:
            raise RuntimeError("Provider not initialized")
        system = (
            "你在维护一份关系理解文档 SOUL.md。"
            "请在原文基础上做小幅迭代，保持温暖、具体、诚实，不编造。"
            "输出完整 markdown。"
        )
        with self._provider_lock:
            turn = self.provider.generate(
                system_prompt=system,
                messages=[user_text_message(payload)],
                tools=[],
            )
        text = "".join(
            block.text for block in turn.as_message().blocks if isinstance(block, TextBlock)
        ).strip()
        return text

    def _on_daily_analysis(self, now_ts: float) -> None:
        if self.soul_evolution is None:
            return
        try:
            self.soul_evolution.maybe_evolve(now=now_ts)
        except Exception as exc:
            logger.warning("Soul evolution failed: %s", exc)
