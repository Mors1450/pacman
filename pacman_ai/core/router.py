"""Model router: picks the best available brain per request.

 simple tasks  -> local first (free, private, fast)
 normal / hard -> cloud first (smarter), local as fallback
 everything fails -> offline rule-based brain

Choices are re-ranked with measured success rates (strategy optimizer) and a daily cloud-call cap."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from .analyzer import TaskProfile, analyze
from .brain import Backend, BackendError


@dataclass
class Completion:
    text: str
    backend: str
    secs: float
    complexity: str
    model: str = ""            # concrete model used (Ollama), if known
    native: bool = False       # answered via native tool calling


HARD = re.compile(r"research|analy[sz]e|debug|refactor|write (?:a |the |me )?(?:code|script|program|function|class)|"
                  r"\bplan\b|compare|investigate|design|architecture|audit|step by step|explain why|summari[sz]e|report|"
                  r"improve yourself|self.?improve|fix (?:the |this )?(?:bug|error)", re.I)


class ModelRouter:
    def __init__(self, cfg, backends: dict[str, Backend], strategy, audit=None):
        self.cfg, self.backends, self.strategy, self.audit = cfg, backends, strategy, audit
        self.last: Completion | None = None
        self.last_profile: TaskProfile | None = None

    def profile(self, text: str, has_images: bool = False, history_len: int = 0) -> TaskProfile:
        return analyze(text, has_images, history_len)

    def classify(self, text: str) -> str:
        return analyze(text).complexity

    def arms(self, complexity: str, need_vision: bool = False, local_only: bool = False) -> list[str]:
        mode = self.cfg.get("brain.mode", "auto")
        cap = int(self.cfg.get("brain.max_cloud_calls_per_day", 500))
        over_cap = self.strategy.calls_today("cloud:") + self.strategy.calls_today("anthropic") >= cap
        names = []
        for n, b in self.backends.items():
            if b.kind == "offline" or not b.available():
                continue
            if (mode == "local" or local_only) and b.kind != "local":
                continue
            if mode == "cloud" and b.kind != "cloud":
                continue
            # Paid/remote models never enter automatic selection. Cloud must be selected
            # explicitly and its separate opt-in must be enabled before remote inference.
            if b.kind == "cloud" and (mode != "cloud" or not self.cfg.get("brain.allow_paid_calls", False)):
                continue
            if b.kind == "cloud" and over_cap:
                continue
            if need_vision and not b.supports_vision:
                continue
            names.append(n)
        priors = {
            "simple": {"ollama": 0.4, "openai_compatible": 0.2, "openai": 0.15, "gemini": 0.2, "anthropic_fast": 0.3, "anthropic": 0.0},
            "normal": {"anthropic": 0.3, "anthropic_fast": 0.15, "openai": 0.25, "gemini": 0.25, "ollama": 0.1, "openai_compatible": 0.1},
            "hard": {"anthropic": 0.5, "openai": 0.35, "gemini": 0.25, "anthropic_fast": -0.2, "ollama": 0.0, "openai_compatible": 0.0},
        }[complexity]
        ranked = self.strategy.rank(complexity, names, priors)
        preferred = str(self.cfg.get("brain.preferred_provider", "auto") or "auto").strip()
        if preferred != "auto" and preferred in ranked:
            ranked.remove(preferred)
            ranked.insert(0, preferred)
        return ranked

    def complete(self, messages, system, hint: str = "", images=None, max_tokens: int | None = None,
                 temperature: float | None = None, json_mode: bool = False, local_only: bool = False,
                 tools: list | None = None, profile: TaskProfile | None = None, stream=None) -> Completion:
        if profile is None and hint not in ("simple", "normal", "hard"):
            profile = self.profile(hint or messages[-1]["content"], bool(images), max(0, len(messages) - 1))
        complexity = hint if hint in ("simple", "normal", "hard") else profile.complexity
        if profile is not None:
            self.last_profile = profile
        order = self.arms(complexity, need_vision=bool(images) or bool(profile and profile.needs_vision and images),
                          local_only=local_only)
        errors = []
        for arm in order:
            b = self.backends[arm]
            t0 = time.time()
            if hasattr(b, "want"):
                b.want = {"complexity": complexity, "domain": profile.domain if profile else "general", "lean": bool(profile and getattr(profile, "lean", False))}
            kw = {"tools": tools} if (tools and getattr(b, "native_tools", False)) else {}
            if stream is not None and getattr(b, "streams", False):
                kw["stream"] = stream
            try:
                text = b.complete(messages, system,
                                  max_tokens or int(self.cfg.get("brain.max_tokens", 2048)),
                                  temperature if temperature is not None else float(self.cfg.get("brain.temperature", 0.3)),
                                  images, json_mode, **kw)
            except BackendError as e:
                errors.append(f"{arm}: {e}")
                self.strategy.record_arm(complexity, arm, False, time.time() - t0)
                continue
            if b.kind == "cloud":
                self.strategy.count_call("cloud:" + arm)
            self.last = Completion(text, arm, time.time() - t0, complexity,
                                   getattr(b, "last_model", ""), bool(getattr(b, "last_native", False)))
            return self.last
        self.last_errors = errors
        if errors and self.audit:
            self.audit.log("brain_fallback", errors=errors[-3:])
        off = self.backends["offline"]
        t0 = time.time()
        self.last = Completion(off.complete(messages, system), "offline", time.time() - t0, complexity)
        return self.last

    def feedback(self, comp: Completion, ok: bool) -> None:
        """Quality signal from the orchestrator (valid JSON + tool success) feeds the optimizer."""
        if comp.backend != "offline":
            self.strategy.record_arm(comp.complexity, comp.backend, ok, comp.secs)

    def status(self) -> dict:
        out = {}
        for n, b in self.backends.items():
            out[n] = {"kind": b.kind, "available": b.available()}
        return out

    def provider_health(self) -> dict:
        """One provider-neutral health report per configured backend."""
        out = {}
        for name, backend in self.backends.items():
            try:
                out[name] = backend.health()
            except Exception as e:  # provider diagnostics must not take down the assistant
                out[name] = {"ok": False, "provider": name, "kind": backend.kind,
                             "error": f"{type(e).__name__}: {str(e)[:200]}"}
        return out

    def model_catalog(self) -> list[dict]:
        """Aggregate normalized model records while isolating individual provider failures."""
        out = []
        for name, backend in self.backends.items():
            try:
                out.extend(backend.list_models())
            except Exception:
                continue
        return out

    def model_info(self, provider: str, model: str | None = None) -> dict:
        backend = self.backends.get(provider)
        if backend is None:
            raise ValueError(f"unknown provider: {provider}")
        return backend.model_info(model)

    def active_label(self) -> str:
        if self.last:
            return self.last.backend
        if self.cfg.get("brain.mode", "auto") == "cloud" and self.cfg.get("brain.allow_paid_calls", False):
            names = ("anthropic", "openai", "gemini", "anthropic_fast", "openai_compatible")
        else:
            names = ("ollama", "openai", "gemini", "openai_compatible")
        for n in names:
            b = self.backends.get(n)
            if b and b.available() and (b.kind != "cloud" or (self.cfg.get("brain.mode") == "cloud" and self.cfg.get("brain.allow_paid_calls", False))):
                return n
        return "offline"


def why_no_model(router) -> str:
    """Explain the configured provider failure without assuming every installation uses Ollama."""
    raw = list(getattr(router, "last_errors", None) or [])
    errs = " ".join(raw).lower()
    if "repeat" in errs:
        return "my AI got stuck repeating itself on that one (I already retried with different settings). Ask again, or ask for a smaller piece"
    if "timed out" in errs or "timeout" in errs:
        return "my AI took too long. A smaller or faster model may help"
    if raw:
        attempted = str(raw[0]).split(":", 1)[0].strip()
        labels = {
            "ollama": "Ollama",
            "openai": "OpenAI",
            "gemini": "Gemini",
            "anthropic": "Claude",
            "anthropic_fast": "Claude",
            "openai_compatible": "your configured OpenAI-compatible provider",
        }
        provider = labels.get(attempted.lower(), attempted or "configured AI provider")
        if any(word in errs for word in ("connection", "refused", "not running", "unreachable")):
            return f"{provider} isn't responding. Check that provider's connection and settings, then try again"
        return f"{provider} couldn't finish that ({errs[:120]})"
    mode = str(router.cfg.get("brain.mode", "auto") or "auto").lower()
    if mode == "cloud" and router.cfg.get("brain.allow_paid_calls", False):
        return "your selected cloud AI providers aren't responding. Check the provider connection and settings, then try again"
    return "your local AI model isn't responding. Check that your selected local provider is running and configured, then try again"
