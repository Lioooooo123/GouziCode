"""Provider factory with credential resolution and model catalog support."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable

from agent.providers.auth import CredentialStore
from agent.providers.base import Provider
from agent.providers.catalog import (
    ModelInfo,
    get_default_model,
    resolve_model,
)


ProviderFactory = Callable[[str, str, dict[str, str]], Provider]


@dataclass(frozen=True)
class ProviderDefinition:
    factory: ProviderFactory
    env_options: dict[str, str] = field(default_factory=dict)


def _create_anthropic_provider(model_id: str, api_key: str, options: dict[str, str]) -> Provider:
    from agent.providers.anthropic_provider import AnthropicProvider

    return AnthropicProvider(
        model=model_id,
        api_key=api_key,
        base_url=options.get("base_url"),
    )


def _create_openai_provider(model_id: str, api_key: str, options: dict[str, str]) -> Provider:
    from agent.providers.openai_provider import OpenAIProvider

    return OpenAIProvider(
        model=model_id,
        api_key=api_key,
        base_url=options.get("base_url"),
    )


def _create_gemini_provider(model_id: str, api_key: str, options: dict[str, str]) -> Provider:
    from agent.providers.gemini_provider import GeminiProvider

    return GeminiProvider(
        model=model_id,
        api_key=api_key,
        base_url=options.get("base_url"),
    )


PROVIDER_REGISTRY: dict[str, ProviderDefinition] = {
    "anthropic": ProviderDefinition(
        factory=_create_anthropic_provider,
        env_options={"base_url": "ANTHROPIC_BASE_URL"},
    ),
    "openai": ProviderDefinition(
        factory=_create_openai_provider,
        env_options={"base_url": "OPENAI_BASE_URL"},
    ),
    "gemini": ProviderDefinition(
        factory=_create_gemini_provider,
    ),
}


def build_provider(
    model_spec: str | None = None,
    credential_store: CredentialStore | None = None,
) -> Provider:
    """Build a provider instance.

    Resolution order for model:
      1. model_spec argument  (e.g. "sonnet", "openai/gpt-4o-mini")
      2. MODEL_ID env var     (e.g. "claude-sonnet-4-20250514")
      3. Default model for the chosen provider

    Resolution order for provider name:
      1. Inferred from model_spec / MODEL_ID
      2. AGENT_PROVIDER env var
      3. "gemini" (fallback)

    Resolution order for API key:
      1. Environment variable (ANTHROPIC_API_KEY, etc.)
      2. Credential file (~/.gouzi/credentials.json)
    """
    store = credential_store or CredentialStore()

    # Resolve provider + model
    info = _resolve_model_info(model_spec)
    provider_name = info.provider
    model_id = info.model_id

    api_key = store.resolve(provider_name)
    if not api_key:
        raise RuntimeError(
            f"No API key found for '{provider_name}'. "
            f"Set the environment variable or run /login {provider_name}."
        )

    return _create_provider(provider_name, model_id, api_key)


def switch_provider(
    current: Provider,
    model_spec: str,
    credential_store: CredentialStore | None = None,
) -> Provider:
    """Switch model (and possibly provider) at runtime.

    If only the model changes (same provider), updates in-place.
    If the provider changes, returns a new Provider instance.
    """
    store = credential_store or CredentialStore()
    info = resolve_model(model_spec)

    if info.provider == current.name:
        # Same provider — just switch model
        current.set_model(info.model_id)
        return current

    # Different provider — need new instance
    api_key = store.resolve(info.provider)
    if not api_key:
        raise RuntimeError(
            f"No API key found for '{info.provider}'. "
            f"Set the environment variable or run /login {info.provider}."
        )
    return _create_provider(info.provider, info.model_id, api_key)


def _resolve_model_info(model_spec: str | None) -> ModelInfo:
    """Resolve model spec to ModelInfo, using env vars as fallback."""
    # 1. Explicit spec
    if model_spec:
        return resolve_model(model_spec)

    # 2. MODEL_ID env var
    model_id = os.getenv("MODEL_ID")
    if model_id:
        return resolve_model(model_id)

    # 3. Default for the provider
    provider_name = os.getenv("AGENT_PROVIDER", "gemini").lower()
    default_model = get_default_model(provider_name)
    return ModelInfo(provider=provider_name, model_id=default_model, display_name=default_model)


def _create_provider(provider_name: str, model_id: str, api_key: str) -> Provider:
    """Instantiate a concrete provider."""
    definition = PROVIDER_REGISTRY.get(provider_name)
    if definition is None:
        raise ValueError(
            f"Unsupported provider '{provider_name}'. "
            f"Expected one of: {', '.join(PROVIDER_REGISTRY)}."
        )

    options = {
        option_name: value
        for option_name, env_name in definition.env_options.items()
        if (value := os.getenv(env_name))
    }
    return definition.factory(model_id, api_key, options)
