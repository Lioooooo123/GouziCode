"""Credential store for persistent API key management.

Resolves credentials in order: environment variable → credential file → None.
Credential file location: ~/.gouzi/credentials.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path

CREDENTIALS_DIR = Path.home() / ".gouzi"
CREDENTIALS_FILE = CREDENTIALS_DIR / "credentials.json"

# Environment variable names per provider
ENV_KEY_MAP: dict[str, list[str]] = {
    "anthropic": ["ANTHROPIC_API_KEY"],
    "openai": ["OPENAI_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
}


class CredentialStore:
    """Manages API key resolution and persistence."""

    def __init__(self, path: Path | None = None):
        self.path = path or CREDENTIALS_FILE

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        # Restrict file permissions (owner-only read/write)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def resolve(self, provider: str) -> str | None:
        """Resolve API key: env var → credential file → None."""
        provider = provider.lower()
        # 1. Check environment variables
        for env_var in ENV_KEY_MAP.get(provider, []):
            value = os.getenv(env_var)
            if value:
                return value
        # 2. Check credential file
        data = self._load()
        return data.get(provider, {}).get("api_key")

    def store(self, provider: str, api_key: str) -> None:
        """Save an API key to the credential file."""
        provider = provider.lower()
        data = self._load()
        if provider not in data:
            data[provider] = {}
        data[provider]["api_key"] = api_key
        self._save(data)

    def remove(self, provider: str) -> bool:
        """Remove stored credentials for a provider. Returns True if removed."""
        provider = provider.lower()
        data = self._load()
        if provider in data:
            del data[provider]
            self._save(data)
            return True
        return False

    def list_providers(self) -> list[str]:
        """List providers that have stored credentials."""
        data = self._load()
        return [k for k, v in data.items() if v.get("api_key")]

    def has_credential(self, provider: str) -> bool:
        """Check if a credential is available (from any source)."""
        return self.resolve(provider) is not None
