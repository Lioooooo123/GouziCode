from __future__ import annotations

import os

from mvp_agent.providers.base import Provider


def build_provider() -> Provider:
    provider_name = os.getenv("AGENT_PROVIDER", "gemini").lower()
    model = os.getenv("MODEL_ID")
    if not model:
        raise KeyError("MODEL_ID")

    if provider_name == "gemini":
        from mvp_agent.providers.gemini_provider import GeminiProvider

        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise KeyError("GEMINI_API_KEY")
        return GeminiProvider(model=model, api_key=api_key)

    if provider_name == "anthropic":
        from mvp_agent.providers.anthropic_provider import AnthropicProvider

        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise KeyError("ANTHROPIC_API_KEY")
        return AnthropicProvider(
            model=model,
            api_key=api_key,
            base_url=os.getenv("ANTHROPIC_BASE_URL"),
        )

    if provider_name == "openai":
        from mvp_agent.providers.openai_provider import OpenAIProvider

        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise KeyError("OPENAI_API_KEY")
        return OpenAIProvider(
            model=model,
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL"),
        )

    raise ValueError(
        f"Unsupported AGENT_PROVIDER '{provider_name}'. "
        "Expected one of: gemini, anthropic, openai."
    )
