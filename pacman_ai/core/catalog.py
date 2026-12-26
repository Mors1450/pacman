"""The provider catalog: every AI service Pakman can use beyond the built-in Ollama/OpenAI/Gemini/Anthropic adapters.

Adding a provider that speaks the OpenAI Chat Completions protocol is ONE entry in CATALOG - no new class, no router edit:
its URL, key name, a sensible default model, what it's good at, and price estimates. Each provider then gets:
  - its own settings under brain.providers.<id>.{url, model, vision, enabled} and its key in the encrypted Vault (<id>_api_key)
  - a live model list from the provider itself (GET /models), so new model names show up without a Pakman update
  - routing strengths per task type, used by automatic routing
Prices are ESTIMATES copied from the providers' public pricing pages (PRICES_AS_OF); they change often, so the Providers
page shows them as estimates and brain.prices overrides any of them."""
from __future__ import annotations

from dataclasses import dataclass, field

from .brain import OpenAICompatibleBackend

PRICES_AS_OF = "December 2026"


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    base_url: str
    env_key: str
    default_model: str = ""
    local: bool = False
    native_tools: bool = False
    docs: str = ""
    strengths: dict = field(default_factory=dict)      # task domain -> routing bonus (code, math, web, study, general, personal)
    prices: dict = field(default_factory=dict)         # model id prefix -> (USD per 1M input tokens, USD per 1M output tokens)
    note: str = ""
    stream_usage: bool = False                          # documented support for stream_options.include_usage (real token counts while streaming)
    region: str = ""                                    # where requests are processed, as the provider documents it (privacy label)


CATALOG: tuple[ProviderSpec, ...] = (
    ProviderSpec("deepseek", "DeepSeek", "https://api.deepseek.com", "DEEPSEEK_API_KEY", "deepseek-v4-flash",
                 native_tools=True, docs="https://api-docs.deepseek.com/quick_start/pricing",
                 strengths={"code": 0.35, "math": 0.3, "general": 0.15},
                 prices={"deepseek-v4-flash": (0.14, 0.28), "deepseek-v4-pro": (1.74, 3.48), "deepseek-flash": (0.14, 0.28)},
                 note="Very low cost; strong at code and reasoning. Hosted in China - check that fits your privacy needs.",
                 stream_usage=True, region="China"),
    ProviderSpec("xai", "xAI Grok", "https://api.x.ai/v1", "XAI_API_KEY", "grok-4.3",
                 native_tools=True, docs="https://docs.x.ai/docs/pricing",
                 strengths={"web": 0.25, "general": 0.25, "personal": 0.2, "math": 0.2},
                 prices={"grok-4.3": (1.25, 2.50), "grok-4.7": (2.00, 6.00), "grok-4-1-fast": (0.20, 0.50), "grok-build": (1.00, 2.00)},
                 stream_usage=True, region="United States"),
    ProviderSpec("mistral", "Mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-small-latest",
                 native_tools=True, docs="https://docs.mistral.ai/inference/pricing",
                 strengths={"code": 0.2, "general": 0.2, "study": 0.15},
                 prices={"mistral-small": (0.15, 0.60), "mistral-large": (0.50, 1.50), "mistral-medium": (1.50, 7.50),
                         "codestral": (0.30, 0.90), "devstral-small": (0.10, 0.30), "ministral": (0.15, 0.15)},
                 note="European provider (France).", region="European Union (France)"),
    ProviderSpec("openrouter", "OpenRouter (many models, one key)", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "",
                 docs="https://openrouter.ai/models", strengths={"general": 0.1},
                 note="A gateway to hundreds of models from many companies; pick a model from its live list.",
                 stream_usage=True, region="United States gateway, then the model's own provider"),
    ProviderSpec("lmstudio", "LM Studio (local)", "http://127.0.0.1:1234/v1", "LMSTUDIO_API_KEY", "", local=True,
                 docs="https://lmstudio.ai", strengths={"general": 0.1},
                 note="Runs models on this PC, like Ollama. Nothing leaves your computer."),
)

# Built-in adapters that live in brain.py: shown on the same Providers page and routed with the same rules.
BUILTIN_LABELS = {"ollama": "Ollama (local)", "openai": "OpenAI", "gemini": "Google Gemini", "anthropic": "Anthropic Claude",
                  "anthropic_fast": "Anthropic Claude (fast)", "openai_compatible": "Custom OpenAI-compatible endpoint"}
BUILTIN_STRENGTHS = {"anthropic": {"code": 0.3, "study": 0.25, "general": 0.25}, "openai": {"general": 0.25, "code": 0.25, "math": 0.2},
                     "gemini": {"web": 0.2, "study": 0.2, "general": 0.2}, "ollama": {"personal": 0.2, "system": 0.2}}


# Estimates for the built-in adapters' common model families (USD per 1M input / output tokens, list prices from the providers'
# pricing pages; they change). Longest matching prefix wins; brain.prices overrides. Unknown models are NOT treated as free:
# core/usage.py charges them at brain.unpriced_usd_per_mtok so the daily/monthly budget still stops spending.
BUILTIN_PRICES_AS_OF = "2025 list prices"
BUILTIN_PRICES = {
    "openai": {"gpt-4o-mini": (0.15, 0.60), "gpt-4o": (2.50, 10.00), "gpt-4.1-nano": (0.10, 0.40), "gpt-4.1-mini": (0.40, 1.60),
               "gpt-4.1": (2.00, 8.00), "gpt-5-nano": (0.05, 0.40), "gpt-5-mini": (0.25, 2.00), "gpt-5": (1.25, 10.00),
               "o4-mini": (1.10, 4.40), "o3": (2.00, 8.00)},
    "gemini": {"gemini-2.5-pro": (1.25, 10.00), "gemini-2.5-flash-lite": (0.10, 0.40), "gemini-2.5-flash": (0.30, 2.50),
               "gemini-2.0-flash": (0.10, 0.40)},
    "anthropic": {"claude-3-5-haiku": (0.80, 4.00), "claude-haiku-4-5": (1.00, 5.00), "claude-sonnet": (3.00, 15.00),
                  "claude-opus-4-1": (15.00, 75.00), "claude-opus-4-2025": (15.00, 75.00), "claude-opus-4-5": (5.00, 25.00)},
}
BUILTIN_PRICES["anthropic_fast"] = BUILTIN_PRICES["anthropic"]
BUILTIN_REGION = {"openai": "United States", "gemini": "Google (global)", "anthropic": "United States", "anthropic_fast": "United States"}

# Prices a provider published itself in its live model list (OpenRouter's /models has per-token "pricing"): exact, not estimates.
DISCOVERED_PRICES: dict[tuple[str, str], tuple[float, float]] = {}


def spec(pid: str) -> ProviderSpec | None:
    return next((s for s in CATALOG if s.id == pid), None)


def label(pid: str) -> str:
    s = spec(pid)
    return s.label if s else BUILTIN_LABELS.get(pid, pid)


def strengths(pid: str) -> dict:
    s = spec(pid)
    return dict(s.strengths) if s else dict(BUILTIN_STRENGTHS.get(pid, {}))


def price(cfg, provider: str, model: str) -> tuple[float, float] | None:
    """USD per 1M (input, output) tokens: the user's own override first, then the catalog estimate. None = unknown."""
    over = cfg.get("brain.prices", {}) or {}
    for key in (f"{provider}:{model}", model):
        v = over.get(key)
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return float(v[0]), float(v[1])
    if (provider, model) in DISCOVERED_PRICES:
        return DISCOVERED_PRICES[(provider, model)]
    s = spec(provider)
    table = s.prices if s else BUILTIN_PRICES.get(provider, {})
    if table and model:
        best = max((k for k in table if model.startswith(k)), key=len, default=None)
        if best:
            return table[best]
    return None


def region(pid: str) -> str:
    s = spec(pid)
    return (s.region if s else BUILTIN_REGION.get(pid, "")) or ""


class CatalogBackend(OpenAICompatibleBackend):
    """A catalog provider on the shared OpenAI-compatible adapter (streaming, tools, vision, health and model list included)."""

    def __init__(self, cfg, vault, sp: ProviderSpec):
        base = f"brain.providers.{sp.id}"
        super().__init__(cfg, vault, name=sp.id, url_key=f"{base}.url", model_key=f"{base}.model",
                         key_name_key=f"{base}.key_name", env_key=sp.env_key, vision_key=f"{base}.vision")
        self.spec = sp
        self.native_tools = sp.native_tools

    @property
    def base_url(self) -> str:
        return str(self.cfg.get(self.url_key, "") or self.spec.base_url).strip().rstrip("/")

    def _model(self) -> str:
        return str(self.override_model or self.cfg.get(self.model_key, "") or self.spec.default_model).strip()

    def _key(self) -> str | None:
        import os
        from ..util import register_secret
        key = os.environ.get(self.env_key)
        if not key and self.vault is not None:
            try:
                key = self.vault.get(self.cfg.get(self.key_name_key, "") or f"{self.spec.id}_api_key")
            except Exception:  # noqa: BLE001 - a locked vault means "no key", never a crash
                key = None
        if key:
            register_secret(key)
        return key

    def available(self) -> bool:
        if not self.cfg.get(f"brain.providers.{self.spec.id}.enabled", True):
            return False
        return super().available()

    def stream_usage(self) -> bool:
        return bool(self.cfg.get(f"brain.providers.{self.spec.id}.stream_usage", self.spec.stream_usage))

    def _on_model_rows(self, rows: list) -> None:
        """OpenRouter publishes exact per-token prices in its /models list: remember them (no second request)."""
        if self.spec.id != "openrouter":
            return
        for m in rows:
            p = m.get("pricing") if isinstance(m, dict) else None
            try:
                if p and m.get("id"):
                    DISCOVERED_PRICES[(self.spec.id, str(m["id"]))] = (float(p["prompt"]) * 1e6, float(p["completion"]) * 1e6)
            except (KeyError, TypeError, ValueError):
                continue


def register_catalog(registry) -> None:
    for sp in CATALOG:
        registry.register(sp.id, lambda cfg, vault, sp=sp: CatalogBackend(cfg, vault, sp))
