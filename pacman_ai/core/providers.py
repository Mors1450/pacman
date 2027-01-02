"""Provider factories and the default provider catalog for Pakman Core.

Additional providers can register one factory without changing the model router. A backend
must implement the common Backend contract; individual failures remain isolated in router
health/model catalog calls.
"""
from __future__ import annotations

from collections.abc import Callable

from .brain import AnthropicBackend, Backend, GeminiBackend, OllamaBackend, OpenAIBackend, OpenAICompatibleBackend
from .offline import OfflineBackend


ProviderFactory = Callable[[object, object | None], Backend]


class ProviderRegistry:
    def __init__(self):
        self._factories: dict[str, ProviderFactory] = {}

    def register(self, name: str, factory: ProviderFactory) -> None:
        key = str(name).strip().lower()
        if not key or not key.replace("_", "").isalnum():
            raise ValueError("provider names must be simple letters, digits, and underscores")
        if key in self._factories:
            raise ValueError(f"provider already registered: {key}")
        if not callable(factory):
            raise TypeError("provider factory must be callable")
        self._factories[key] = factory

    def names(self) -> tuple[str, ...]:
        return tuple(self._factories)

    def build(self, cfg, vault=None) -> dict[str, Backend]:
        result = {}
        for name, factory in self._factories.items():
            backend = factory(cfg, vault)
            if not isinstance(backend, Backend):
                raise TypeError(f"provider factory {name} did not return a Backend")
            backend.name = name
            result[name] = backend
        return result


def default_provider_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    registry.register("ollama", lambda cfg, vault: OllamaBackend(cfg))
    registry.register("openai_compatible", lambda cfg, vault: OpenAICompatibleBackend(cfg, vault))
    registry.register("openai", lambda cfg, vault: OpenAIBackend(cfg, vault))
    registry.register("gemini", lambda cfg, vault: GeminiBackend(cfg, vault))
    registry.register("anthropic_fast", lambda cfg, vault: AnthropicBackend(cfg, vault, fast=True))
    registry.register("anthropic", lambda cfg, vault: AnthropicBackend(cfg, vault))
    from .catalog import register_catalog
    register_catalog(registry)                            # DeepSeek, xAI Grok, Mistral, OpenRouter, LM Studio (core/catalog.py)
    registry.register("offline", lambda cfg, vault: OfflineBackend())
    return registry
