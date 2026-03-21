"""Model catalog: defaults, aliases, and validation per provider."""

from __future__ import annotations

from dataclasses import dataclass

PROVIDER_NAMES = ("anthropic", "openai", "gemini")


@dataclass
class ModelInfo:
    provider: str
    model_id: str
    display_name: str


# Default model per provider (used when MODEL_ID is not set)
DEFAULT_MODELS: dict[str, str] = {
    "anthropic": "claude-sonnet-4-20250514",
    "openai": "gpt-4o",
    "gemini": "gemini-2.5-flash",
}

# Short aliases → (provider, model_id)
MODEL_ALIASES: dict[str, tuple[str, str]] = {
    # Anthropic
    "sonnet": ("anthropic", "claude-sonnet-4-20250514"),
    "opus": ("anthropic", "claude-opus-4-20250514"),
    "haiku": ("anthropic", "claude-haiku-4-5-20251001"),
    "claude-sonnet": ("anthropic", "claude-sonnet-4-20250514"),
    "claude-opus": ("anthropic", "claude-opus-4-20250514"),
    "claude-haiku": ("anthropic", "claude-haiku-4-5-20251001"),
    # OpenAI
    "gpt-4o": ("openai", "gpt-4o"),
    "gpt-4o-mini": ("openai", "gpt-4o-mini"),
    "o3": ("openai", "o3"),
    "o3-mini": ("openai", "o3-mini"),
    "o4-mini": ("openai", "o4-mini"),
    # Gemini 2.5 (stable)
    "gemini-flash": ("gemini", "gemini-2.5-flash"),
    "gemini-pro": ("gemini", "gemini-2.5-pro"),
    "flash": ("gemini", "gemini-2.5-flash"),
    # Gemini 3.x (preview)
    "gemini-3": ("gemini", "gemini-3.1-pro-preview"),
    "gemini-3-pro": ("gemini", "gemini-3.1-pro-preview"),
    "gemini-3-flash": ("gemini", "gemini-3-flash-preview"),
    "gemini-3.1": ("gemini", "gemini-3.1-pro-preview"),
    "gemini-3.1-pro": ("gemini", "gemini-3.1-pro-preview"),
    "gemini-3.1-flash-lite": ("gemini", "gemini-3.1-flash-lite-preview"),
}


def resolve_model(spec: str) -> ModelInfo:
    """Resolve a model spec into provider + model_id.

    Accepted formats:
      - alias:           "sonnet"  → anthropic / claude-sonnet-4-20250514
      - provider/model:  "openai/gpt-4o-mini"
      - full model id:   "claude-sonnet-4-20250514" (inferred from prefix)
    """
    spec = spec.strip()

    # 1. Check aliases first (case-insensitive)
    alias_key = spec.lower()
    if alias_key in MODEL_ALIASES:
        provider, model_id = MODEL_ALIASES[alias_key]
        return ModelInfo(provider=provider, model_id=model_id, display_name=spec)

    # 2. provider/model format
    if "/" in spec:
        provider, model_id = spec.split("/", 1)
        provider = provider.lower()
        if provider not in PROVIDER_NAMES:
            raise ValueError(
                f"Unknown provider '{provider}'. Expected one of: {', '.join(PROVIDER_NAMES)}"
            )
        return ModelInfo(provider=provider, model_id=model_id, display_name=spec)

    # 3. Infer provider from model id prefix
    lower = spec.lower()
    if lower.startswith("claude"):
        return ModelInfo(provider="anthropic", model_id=spec, display_name=spec)
    if lower.startswith("gpt") or lower.startswith("o1") or lower.startswith("o3") or lower.startswith("o4"):
        return ModelInfo(provider="openai", model_id=spec, display_name=spec)
    if lower.startswith("gemini"):
        return ModelInfo(provider="gemini", model_id=spec, display_name=spec)

    raise ValueError(
        f"Cannot resolve model '{spec}'. Use alias (sonnet, gpt-4o, flash), "
        f"provider/model format (openai/gpt-4o-mini), or a known model id."
    )


def get_default_model(provider: str) -> str:
    """Get the default model id for a provider."""
    provider = provider.lower()
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"Unknown provider '{provider}'.")
    return DEFAULT_MODELS[provider]


def list_models() -> list[ModelInfo]:
    """List all known model aliases for display."""
    seen = set()
    result = []
    for alias, (provider, model_id) in MODEL_ALIASES.items():
        key = (provider, model_id)
        if key not in seen:
            seen.add(key)
            result.append(ModelInfo(provider=provider, model_id=model_id, display_name=alias))
    return result
