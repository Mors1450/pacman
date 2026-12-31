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
from .brain import Backend, BackendError, Cancelled


@dataclass
class Completion:
    text: str
    backend: str
    secs: float
    complexity: str
    model: str = ""            # concrete model used (Ollama), if known
    native: bool = False       # answered via native tool calling
    reason: str = ""           # why this provider/model answered (shown on the Providers page; "what model did you use?")
    usage: dict | None = None  # the provider's own token counts for this call, when it sent them


HARD = re.compile(r"research|analy[sz]e|debug|refactor|write (?:a |the |me )?(?:code|script|program|function|class)|"
                  r"\bplan\b|compare|investigate|design|architecture|audit|step by step|explain why|summari[sz]e|report|"
                  r"improve yourself|self.?improve|fix (?:the |this )?(?:bug|error)", re.I)


class ModelRouter:
    def __init__(self, cfg, backends: dict[str, Backend], strategy, audit=None, usage=None):
        self.cfg, self.backends, self.strategy, self.audit = cfg, backends, strategy, audit
        self.usage = usage                                  # core/usage.Usage: cost ledger + daily cloud budget
        self.private_blocks = lambda: []                    # set by the app: the prompt blocks cloud providers must not see
        self.last: Completion | None = None
        self.last_profile: TaskProfile | None = None
        self.last_privacy = 0                               # private blocks held back from the last cloud call
        self.last_share = ""                                # what the last cloud call with images was shown (computer/screenshare.py)
        self.bus = None                                     # the app sets it: cloud_share events for the screen
        self.stats: dict[str, dict] = {}                    # per provider: calls, failures, last success/error, latency (health view)
        self.last_errors: list[str] = []

    def profile(self, text: str, has_images: bool = False, history_len: int = 0) -> TaskProfile:
        return analyze(text, has_images, history_len)

    def classify(self, text: str) -> str:
        return analyze(text).complexity

    def cloud_allowed(self, complexity: str = "normal") -> bool:
        """Cloud providers are NEVER used unless you opted in (brain.allow_paid_calls) AND the mode allows it:
        cloud = always cloud; hybrid = local first, cloud only for normal/hard tasks; auto/local = never cloud.
        The daily call cap and the daily spending budget stop cloud calls too."""
        mode = self.cfg.get("brain.mode", "auto")
        if not self.cfg.get("brain.allow_paid_calls", False) or mode not in ("cloud", "hybrid"):
            return False
        if mode == "hybrid" and complexity == "simple":
            return False
        cap = int(self.cfg.get("brain.max_cloud_calls_per_day", 500))
        if self.strategy.calls_today("cloud:") + self.strategy.calls_today("anthropic") >= cap:
            return False
        if self.usage is not None and self.usage.over_budget():
            return False
        return True

    def arms(self, complexity: str, need_vision: bool = False, local_only: bool = False, domain: str = "general") -> list[str]:
        mode = self.cfg.get("brain.mode", "auto")
        cloud_ok = self.cloud_allowed(complexity) and not local_only
        names = []
        for n, b in self.backends.items():
            if b.kind == "offline" or not b.available():
                continue
            if (mode == "local" or local_only) and b.kind != "local":
                continue
            if mode == "cloud" and b.kind != "cloud":
                continue
            if b.kind == "cloud" and not cloud_ok:
                continue
            if need_vision and not b.supports_vision:
                continue
            names.append(n)
        from . import catalog
        base = {
            "simple": {"ollama": 0.4, "lmstudio": 0.35, "openai_compatible": 0.2, "openai": 0.15, "gemini": 0.2, "anthropic_fast": 0.3, "anthropic": 0.0},
            "normal": {"anthropic": 0.3, "anthropic_fast": 0.15, "openai": 0.25, "gemini": 0.25, "ollama": 0.1, "openai_compatible": 0.1},
            "hard": {"anthropic": 0.5, "openai": 0.35, "gemini": 0.25, "anthropic_fast": -0.2, "ollama": 0.0, "openai_compatible": 0.0},
        }[complexity]
        priors = {}
        for n in names:                                     # base prior + what this provider is good at for THIS kind of task
            p = base.get(n, 0.1)
            p += catalog.strengths(n).get(domain, 0.0)
            if mode == "hybrid" and complexity != "hard" and self.backends[n].kind == "local":
                p += 0.5                                     # hybrid: local first unless the task is hard
            priors[n] = p
        ranked = self.strategy.rank(complexity, names, priors)
        preferred = str(self.cfg.get("brain.preferred_provider", "auto") or "auto").strip()
        if preferred != "auto" and preferred in ranked:
            ranked.remove(preferred)
            ranked.insert(0, preferred)
        return ranked

    def complete(self, messages, system, hint: str = "", images=None, max_tokens: int | None = None,
                 temperature: float | None = None, json_mode: bool = False, local_only: bool = False,
                 tools: list | None = None, profile: TaskProfile | None = None, stream=None) -> Completion:
        if self.usage is not None:                          # one shared model budget per mission, across every role (blueprint 172)
            why = self.usage.mission_check()
            if why:
                from .usage import MissionBudgetExceeded
                if self.audit is not None:
                    self.audit.log("mission_model_budget", reason=why)
                raise MissionBudgetExceeded(why)
        if profile is None and hint not in ("simple", "normal", "hard"):
            profile = self.profile(hint or messages[-1]["content"], bool(images), max(0, len(messages) - 1))
        complexity = hint if hint in ("simple", "normal", "hard") else profile.complexity
        if profile is not None:
            self.last_profile = profile
        if images:
            self.last_share = ""                            # set again only if THIS call shares a picture with a cloud model
        domain = profile.domain if profile else "general"
        order = self.arms(complexity, need_vision=bool(images) or bool(profile and profile.needs_vision and images),
                          local_only=local_only, domain=domain)
        route_arm, route_model = self.route_for(domain, order)
        if route_arm:
            order.remove(route_arm)
            order.insert(0, route_arm)                      # your per-task route goes first; the others stay as fallback
        errors = []
        for arm in order:                                   # fallback keeps the SAME messages: no context is lost on a switch
            b = self.backends[arm]
            t0 = time.time()
            if b.kind == "cloud" and self.usage is not None:    # spending limits are checked before EVERY cloud call
                model_now = (route_model if arm == route_arm and route_model else "") or self._model_of(b)
                chars = len(system) + sum(len(str(m.get("content", ""))) for m in messages)
                why = self.usage.check(arm, model_now, chars)
                if why:
                    errors.append(f"{arm}: {why}")
                    continue
            if hasattr(b, "want"):
                b.want = {"complexity": complexity, "domain": domain, "lean": bool(profile and getattr(profile, "lean", False))}
            kw = {"tools": tools} if (tools and getattr(b, "native_tools", False)) else {}
            if stream is not None and getattr(b, "streams", False):
                kw["stream"] = stream
            sys_used, msgs_used, imgs_used = system, messages, images
            if b.kind == "cloud":                           # privacy: memories, documents and PC details stay home (core/privacy.py)
                from .privacy import for_cloud, messages_for_cloud
                sys_used, self.last_privacy = for_cloud(system, self.private_blocks(), self.cfg)
                msgs_used = messages_for_cloud(messages)
                if images:                                  # screenshots: private windows and password boxes blacked out first
                    try:
                        from ..computer import screenshare
                        imgs_used, note = screenshare.prepare(list(images), arm, str(self.cfg.get("vision.cloud_region", "screen")))
                    except Exception as e:  # noqa: BLE001 - fail closed: this picture does not go to this cloud provider
                        errors.append(f"{arm}: screenshot not sent - couldn't hide its private parts ({type(e).__name__}: {e})")
                        continue
                    self.last_share = note
                    if self.audit:
                        self.audit.log("cloud_image_share", provider=arm, note=note[:400])
                    if getattr(self, "bus", None) is not None:
                        try:
                            self.bus.publish("cloud_share", provider=arm, note=note[:400])
                        except Exception:  # noqa: BLE001
                            pass
            had = getattr(b, "override_model", None)
            if arm == route_arm and route_model and had is not None:
                b.override_model = route_model
            try:
                text = b.complete(msgs_used, sys_used,
                                  max_tokens or int(self.cfg.get("brain.max_tokens", 2048)),
                                  temperature if temperature is not None else float(self.cfg.get("brain.temperature", 0.3)),
                                  imgs_used, json_mode, **kw)
            except Cancelled:
                raise                                       # Stop / "never mind": not a provider failure, never fall back to another AI
            except Exception as e:  # noqa: BLE001 - isolate a faulty provider and preserve fallback to the next AI
                detail = str(e).strip() or type(e).__name__
                errors.append(f"{arm}: {type(e).__name__}: {detail[:240]}")
                self.strategy.record_arm(complexity, arm, False, time.time() - t0)
                self._stat(arm, False, time.time() - t0, detail)
                continue
            finally:
                if had is not None:
                    b.override_model = had
            self._record_usage(arm, b, sys_used, messages, text)
            if b.kind == "cloud":
                self.strategy.count_call("cloud:" + arm)
            self._stat(arm, True, time.time() - t0)
            self.last = Completion(text, arm, time.time() - t0, complexity,
                                   getattr(b, "last_model", ""), bool(getattr(b, "last_native", False)),
                                   self._reason(arm, b, complexity, domain, route_arm, errors), getattr(b, "last_usage", None))
            self.last_errors = errors
            if errors and self.audit:                       # a switch mid-task is on record (blueprint 315): which AI failed, which took over
                self.audit.log("brain_switched", to=arm, failed=[e.split(":", 1)[0] for e in errors][:5], errors=errors[-3:])
            return self.last
        self.last_errors = errors
        if errors and self.audit:
            self.audit.log("brain_fallback", errors=errors[-3:])
        off = self.backends["offline"]
        t0 = time.time()
        self.last = Completion(off.complete(messages, system), "offline", time.time() - t0, complexity)
        return self.last

    @staticmethod
    def _model_of(b) -> str:
        try:
            return str(b._model()) if hasattr(b, "_model") else ""
        except Exception:  # noqa: BLE001
            return ""

    def _stat(self, arm: str, ok: bool, secs: float, error: str = "") -> None:
        s = self.stats.setdefault(arm, {"calls": 0, "failures": 0, "last_ok": 0.0, "last_error": "", "last_error_at": 0.0, "latency_s": None})
        s["calls"] += 1
        if ok:
            s["last_ok"] = time.time()
            prev = s["latency_s"]
            s["latency_s"] = round(secs if prev is None else prev * 0.7 + secs * 0.3, 2)   # smoothed, so one slow call doesn't dominate
        else:
            s["failures"] += 1
            s["last_error"], s["last_error_at"] = error[:200], time.time()

    def _reason(self, arm, b, complexity, domain, route_arm, errors) -> str:
        parts = []
        if arm == route_arm:
            parts.append(f"your route for {domain} tasks")
        elif str(self.cfg.get("brain.preferred_provider", "auto") or "auto") == arm:
            parts.append("your preferred provider")
        else:
            parts.append(f"best available for a {complexity} {domain} task")
        pick = getattr(b, "last_pick_reason", "")
        if pick:
            parts.append(pick)
        if errors:
            parts.append("fallback after " + ", ".join(e.split(":", 1)[0] for e in errors) + " failed")
        return "; ".join(parts)

    def route_for(self, domain: str, eligible: list[str]) -> tuple[str, str]:
        """brain.routes = {"code": "deepseek:deepseek-v4-pro", "general": "ollama", ...}: (provider, model) when that provider
        is eligible for this request (privacy/budget/mode rules still apply), else ("", "")."""
        want = self.agent_route()
        if want and want.partition(":")[0] not in eligible:
            want = ""                                       # the agent's choice isn't allowed for this request: use the task route
        if not want:
            routes = self.cfg.get("brain.routes", {}) or {}
            want = str(routes.get(domain) or routes.get("default") or "").strip()
        if not want:
            return "", ""
        prov, _, model = want.partition(":")
        return (prov, model) if prov in eligible else ("", "")

    def agent_route(self) -> str:
        """brain.agent_routes = {"software_engineer": "anthropic:claude-...", "research_agent": "gemini", ...}: the provider[:model]
        chosen for the specialist agent whose work this call is for (core/usage.attributed tags it 'role|mission')."""
        from .usage import current_tag
        role = (current_tag() or "").split("|", 1)[0]
        if not role:
            return ""
        return str((self.cfg.get("brain.agent_routes", {}) or {}).get(role) or "").strip()

    def _record_usage(self, arm, b, system, messages, text) -> None:
        if self.usage is None:
            return
        try:
            chars = len(system) + sum(len(str(m.get("content", ""))) for m in messages)
            self.usage.record(arm, getattr(b, "last_model", "") or "", b.kind, chars, text, getattr(b, "last_usage", None))
        except Exception:  # noqa: BLE001 - bookkeeping must never break an answer
            pass

    def test_provider(self, name: str, model: str = "") -> dict:
        """The Providers page's Test button: a real, tiny request (a few tokens) to that provider, timed. You pressed it, so it
        runs even when automatic cloud use is off; the cost (fractions of a cent) is recorded like any other call."""
        b = self.backends.get(name)
        if b is None or b.kind == "offline":
            return {"ok": False, "provider": name, "error": "unknown provider"}
        if not b.available():
            why = "add its API key in the Vault" if b.kind == "cloud" else "it isn't running"
            return {"ok": False, "provider": name, "error": f"not ready: {why}, and pick a model"}
        had = getattr(b, "override_model", None)
        if model and had is not None:
            b.override_model = model
        t0 = time.time()
        msgs = [{"role": "user", "content": "Reply with the single word OK."}]
        try:
            text = b.complete(msgs, "You are a connection test. Reply with OK.", 8, 0.0)
        except BackendError as e:
            return {"ok": False, "provider": name, "error": str(e)[:300], "secs": round(time.time() - t0, 2)}
        finally:
            if had is not None:
                b.override_model = had
        self._record_usage(name, b, "connection test", msgs, text)
        return {"ok": True, "provider": name, "model": getattr(b, "last_model", "") or model, "reply": str(text)[:40],
                "secs": round(time.time() - t0, 2)}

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
            out[name]["state"] = provider_state(backend, self.cfg)
            if name in self.stats:
                out[name]["observed"] = dict(self.stats[name])   # what real requests saw, not just the probe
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


def provider_state(b, cfg) -> str:
    """One honest word for the Providers page, without contacting the provider:
    ready | disabled | needs_key | bad_key | cooling_down | no_model | not_running | offline."""
    if b.kind == "offline":
        return "offline"
    name = getattr(b, "name", "")
    if not cfg.get(f"brain.providers.{name}.enabled", True):
        return "disabled"
    if getattr(b, "_bad_key", False):
        return "bad_key"
    if time.time() < float(getattr(b, "_down_until", 0.0) or 0.0):
        return "cooling_down"
    try:
        if b.available():
            return "ready"
        has_key = bool(b._key()) if hasattr(b, "_key") else True
    except Exception:  # noqa: BLE001
        has_key = False
    if b.kind == "cloud" and not has_key:
        return "needs_key"
    if hasattr(b, "_model") and not b._model():
        return "no_model"
    return "not_running"


def why_no_model(router) -> str:
    """Explain the configured provider failure without assuming every installation uses Ollama."""
    raw = list(getattr(router, "last_errors", None) or [])
    errs = " ".join(raw).lower()
    if "repeat" in errs:
        return "my AI got stuck repeating itself on that one (I already retried with different settings). Ask again, or ask for a smaller piece"
    if "budget reached" in errs:
        why = next(e.split(":", 1)[1].strip() for e in raw if "budget reached" in e.lower())
        return f"the cloud spending limit you set stopped me: {why}. Raise it on the AI providers page, or use a local model"
    if "timed out" in errs or "timeout" in errs:
        return "my AI took too long. A smaller or faster model may help"
    if raw:
        attempted = str(raw[0]).split(":", 1)[0].strip()
        from . import catalog
        labels = {"anthropic": "Claude", "anthropic_fast": "Claude", "openai_compatible": "your configured OpenAI-compatible provider"}
        provider = labels.get(attempted.lower()) or (catalog.label(attempted.lower()) if attempted else "configured AI provider")
        if any(word in errs for word in ("connection", "refused", "not running", "unreachable")):
            return f"{provider} isn't responding. Check that provider's connection and settings, then try again"
        return f"{provider} couldn't finish that ({errs[:120]})"
    mode = str(router.cfg.get("brain.mode", "auto") or "auto").lower()
    if mode == "cloud" and router.cfg.get("brain.allow_paid_calls", False):
        return "your selected cloud AI providers aren't responding. Check the provider connection and settings, then try again"
    return "your local AI model isn't responding. Check that your selected local provider is running and configured, then try again"
