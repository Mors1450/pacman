"""AI brain: model backends. Ollama (local, private), Anthropic Claude (cloud) - plus the offline
fallback in offline.py. All speak the same interface so the router can swap them freely."""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request

from ..util import register_secret
from . import models as _models


class BackendError(Exception):
    pass


class Cancelled(Exception):
    """You said stop: abandon this model call (not an error, and not something to retry on another backend)."""


def normalize(messages: list[dict]) -> list[dict]:
    """Merge consecutive same-role messages and make sure the list starts with a user turn."""
    out: list[dict] = []
    for m in messages:
        role = m["role"] if m["role"] in ("user", "assistant") else "user"
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + m["content"]
        else:
            out.append({"role": role, "content": m["content"]})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(conversation start)"})
    return out


def _post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:400]
        raise BackendError(f"HTTP {e.code}: {body}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise BackendError(f"connection failed: {e}") from e


def _post_stream(url: str, payload: dict, headers: dict, timeout: float, on_line, cancelled=lambda: False) -> None:
    """POST and hand each newline-delimited JSON object to on_line(obj) as it arrives. Closing the connection on cancel stops the model."""
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                if cancelled():
                    raise Cancelled()
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw.decode())
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("error"):
                    raise BackendError(f"Ollama: {str(obj['error'])[:200]}")
                on_line(obj)
    except urllib.error.HTTPError as e:
        raise BackendError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise BackendError(f"connection failed: {e}") from e


class Backend:
    name = "backend"
    kind = "local"            # local | cloud | offline
    supports_vision = False
    native_tools = False      # True when the backend can take structured tool schemas (see OllamaBackend)

    def available(self) -> bool:
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False) -> str:
        raise NotImplementedError


def native_to_protocol(msg: dict, content: str) -> str:
    """Turn an Ollama native reply into PacMan's JSON protocol so the orchestrator has ONE format to handle.
    Tool names travel with '.' replaced by '__' (some servers reject dots); we restore them here."""
    calls = msg.get("tool_calls") or []
    if calls:
        fn = (calls[0] or {}).get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        out = {"tool": str(fn.get("name", "")).replace("__", "."), "args": args if isinstance(args, dict) else {}}
        if content.strip():
            out["say"] = content.strip()[:120]
        return json.dumps(out)
    text = content.strip()
    if text.startswith(("{", "```")):
        try:
            obj = json.loads(text.strip("`").removeprefix("json").strip())
            if isinstance(obj, dict) and ("tool" in obj or "final" in obj):
                return json.dumps(obj)               # the model answered in PacMan's JSON protocol anyway
        except ValueError:
            pass
    return json.dumps({"final": text})


class OllamaBackend(Backend):
    kind = "local"
    native_tools = True
    streams = True            # can pass tokens to a Stream while the model is still writing

    def __init__(self, cfg, name="ollama"):
        self.cfg, self.name = cfg, name
        self._cache: tuple[float, list[str]] | None = None
        self.supports_vision = True   # if a vision model is installed (checked at call time)
        self.want: dict = {}          # per-call hints set by the router: complexity / domain
        self.last_model = ""
        self.last_native = False

    def _models(self) -> list[str]:
        if self._cache and time.time() - self._cache[0] < 20:
            return self._cache[1]
        url = self.cfg.get("brain.ollama_url").rstrip("/") + "/api/tags"
        try:
            with urllib.request.urlopen(url, timeout=1.5) as r:
                models = [m["name"] for m in json.loads(r.read().decode()).get("models", [])]
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            models = []
        self._cache = (time.time(), models)
        return models

    def available(self) -> bool:
        return bool(self._models())

    def embed(self, text: str) -> list[float] | None:
        """Embedding from an installed embedding model (nomic-embed-text, bge, mxbai...). None if there isn't one."""
        emb = [m for m in self._models() if _models.profile(m).embedding]
        if not emb:
            return None
        try:
            data = _post(self.cfg.get("brain.ollama_url").rstrip("/") + "/api/embeddings", {"model": emb[0], "prompt": text[:2000]},
                         {"Content-Type": "application/json"}, 20)
            v = data.get("embedding")
            return [float(x) for x in v] if isinstance(v, list) and v else None
        except (BackendError, TypeError, ValueError):
            return None

    def prewarm(self) -> None:
        """Load the chat model (and the embedding model) into memory with an empty request, so the first real one is fast."""
        models = self._models()
        if not models:
            return
        base = self.cfg.get("brain.ollama_url").rstrip("/")
        try:
            chat = self._pick(self.cfg.get("brain.ollama_model"))
            _post(base + "/api/generate", {"model": chat, "prompt": "", "stream": False,
                                           "keep_alive": self.cfg.get("brain.keep_alive", "2h"),
                                           "options": {"num_ctx": int(self.cfg.get("brain.num_ctx", 8192))}},
                  {"Content-Type": "application/json"}, 300)
        except (BackendError, OSError, ValueError):
            pass
        try:
            fast = self._fast_model(models, self._pick(self.cfg.get("brain.ollama_model")))
            if fast:
                _post(base + "/api/generate", {"model": fast, "prompt": "", "stream": False, "keep_alive": self.cfg.get("brain.keep_alive", "2h"),
                                               "options": {"num_ctx": int(self.cfg.get("brain.fast_num_ctx", 4096))}}, {"Content-Type": "application/json"}, 300)
        except (BackendError, OSError, ValueError):
            pass
        try:
            self.embed("warm up")
        except Exception:  # noqa: BLE001
            pass

    def _pick(self, wanted: str, need_vision: bool = False) -> str:
        """Pick an installed model. With brain.auto_model (default off) the best fit for the task wins; the configured
        model is the tie-breaker. With it off, the configured model is used exactly."""
        models = self._models()
        configured = next((m for m in models if m == wanted or m.split(":")[0] == wanted.split(":")[0]), None)
        if not models:
            return wanted
        if configured and configured.lower().startswith("pacman") and not need_vision:
            return configured                       # the user's own trained model is never overridden
        fast = self._fast_model(models, configured) if (self.want.get("lean") and not need_vision) else None
        if fast:
            return fast                             # a plain chat question: the small fast model answers it several times quicker
        if self.cfg.get("brain.auto_model", False) or need_vision:
            best = _models.choose(models, self.want.get("complexity", "normal"), self.want.get("domain", "general"),
                                  need_vision, preferred=wanted)
            if best:
                return best
        return configured or models[0]

    def _pick_main(self) -> str:
        models = self._models()
        wanted = self.cfg.get("brain.ollama_model")
        return next((m for m in models if m == wanted or m.split(":")[0] == wanted.split(":")[0]), None) or (models[0] if models else wanted)

    def _fast_model(self, models: list[str], configured: str | None) -> str | None:
        """The model for plain chat: `brain.fast_model` if you set one, otherwise (brain.auto_fast) the largest installed chat model of
        4B parameters or less that can follow PacMan's protocol. None when the main model is already small, or none is installed."""
        want = str(self.cfg.get("brain.fast_model", "") or "")
        if want:
            hit = next((m for m in models if m == want or m.split(":")[0] == want.split(":")[0]), None)
            return hit if hit and hit != configured else None
        if not self.cfg.get("brain.auto_fast", True):
            return None
        best, best_size = None, 0.0
        for m in models:
            p = _models.profile(m)
            if p.embedding or p.vision or not p.tools or not 0 < p.size_b <= 4.0 or m == configured:   # a vision model as the "fast" chat model would swap models in and out of a small GPU
                continue
            if configured and 0 < _models.profile(configured).size_b <= 4.0:
                return None
            if p.size_b > best_size:
                best, best_size = m, p.size_b
        return best

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None, stream=None) -> str:
        msgs = [{"role": "system", "content": system}] + normalize(messages)
        model = self._pick(self.cfg.get("brain.ollama_model"), need_vision=bool(images))
        if images:
            if not _models.profile(model).vision:
                raise BackendError("no vision-capable Ollama model installed (try: ollama pull llava)")
            msgs[-1]["images"] = [base64.b64encode(open(p, "rb").read()).decode() for p in images]
        # num_ctx matters a lot: Ollama's default window (2-4k tokens) silently CUTS OFF the start of PacMan's prompt
        # (its instructions + tool list), which makes a local model look far dumber than it is.
        small = bool(self.want.get("lean")) and model != self._pick_main()        # the small fast model gets a small window (and stays loaded with it)
        payload = {"model": model, "messages": msgs, "stream": False,
                   "keep_alive": self.cfg.get("brain.keep_alive", "2h"),
                   "options": {"temperature": temperature, "num_predict": max_tokens,
                               "num_ctx": int(self.cfg.get("brain.fast_num_ctx", 4096)) if small else int(self.cfg.get("brain.num_ctx", 8192)),
                               "repeat_penalty": 1.05}}
        if _models.profile(model).reasoning and self.cfg.get("brain.no_think", True):
            payload["think"] = False                # Qwen3.x etc.: "thinking" can burn the whole budget before a word is said (OpenJarvis does the same)
        self.last_model, self.last_native = model, False
        native = bool(tools) and not images and _models.profile(model).tools and self.cfg.get("brain.native_tools", True)
        if native:
            payload["tools"] = tools                # structured tool calling: the model fills a schema instead of free-typing JSON
        elif json_mode and not images:
            payload["format"] = "json"              # constrains output to valid JSON: removes most small-model format failures
        url = self.cfg.get("brain.ollama_url").rstrip("/") + "/api/chat"
        try:
            if stream is not None and stream.enabled and not images:
                return self._complete_streaming(url, payload, native, stream)
            data = _post(url, payload, {"Content-Type": "application/json"}, float(self.cfg.get("brain.timeout", 120)))
        except BackendError as e:
            if "repeat" not in str(e).lower():
                raise
            # "prediction aborted, token repeat limit reached": the model got stuck in a loop (common with forced JSON output).
            # One more try, loosened up: stronger repeat penalty, a bit more randomness, and no forced-JSON mode.
            payload = dict(payload, options=dict(payload["options"], repeat_penalty=1.2, temperature=max(0.6, float(temperature or 0)), repeat_last_n=256))
            payload.pop("format", None)
            payload["stream"] = False
            data = _post(url, payload, {"Content-Type": "application/json"}, float(self.cfg.get("brain.timeout", 120)))
        try:
            msg = data["message"]
            content = msg.get("content") or ""
        except (KeyError, TypeError, AttributeError) as e:
            raise BackendError(f"unexpected Ollama response: {str(data)[:200]}") from e
        if native:
            self.last_native = True
            return native_to_protocol(msg, content)
        return content

    def _complete_streaming(self, url: str, payload: dict, native: bool, stream) -> str:
        """Same request, but tokens go to `stream` as they arrive so sentences can be spoken while the model is still writing."""
        payload = dict(payload, stream=True)
        parts: list[str] = []
        calls: list = []
        stream.begin_call("plain" if native else "json")

        def on_line(obj: dict) -> None:
            m = obj.get("message") or {}
            if m.get("tool_calls"):
                calls.extend(m["tool_calls"])
                stream.token("", tool_call=True)
            piece = m.get("content") or ""
            if piece:
                parts.append(piece)
                stream.token(piece)
        _post_stream(url, payload, {"Content-Type": "application/json"}, float(self.cfg.get("brain.timeout", 120)), on_line, stream.cancelled)
        content = "".join(parts)
        if native:
            self.last_native = True
            return native_to_protocol({"content": content, "tool_calls": calls}, content)
        return content


class AnthropicBackend(Backend):
    kind = "cloud"
    supports_vision = True
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, cfg, vault, fast=False, name=None):
        self.cfg, self.vault, self.fast = cfg, vault, fast
        self.name = name or ("anthropic_fast" if fast else "anthropic")
        self._down_until = 0.0
        self._bad_key = False

    def _key(self) -> str | None:
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key and self.vault is not None:
            key = self.vault.get(self.cfg.get("brain.anthropic_key_name", "anthropic_api_key"))
        if key:
            register_secret(key)
        return key

    def available(self) -> bool:
        return bool(self._key()) and not self._bad_key and time.time() >= self._down_until

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False) -> str:
        key = self._key()
        if not key:
            raise BackendError("no API key (store one with: pacman-ai vault set anthropic_api_key)")
        msgs = normalize(messages)
        if images:
            blocks = []
            for p in images:
                ext = os.path.splitext(p)[1].lower().lstrip(".") or "png"
                mt = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": mt,
                                                            "data": base64.b64encode(open(p, "rb").read()).decode()}})
            msgs[-1] = {"role": "user", "content": blocks + [{"type": "text", "text": msgs[-1]["content"]}]}
        model = self.cfg.get("brain.cloud_fast_model" if self.fast else "brain.cloud_model")
        payload = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system, "messages": msgs}
        try:
            data = _post(self.URL, payload, {"x-api-key": key, "anthropic-version": "2023-06-01",
                                             "content-type": "application/json"}, float(self.cfg.get("brain.timeout", 120)))
        except BackendError as e:
            msg = str(e)
            if "HTTP 401" in msg or "HTTP 403" in msg:
                self._bad_key = True
            elif "connection failed" in msg or "HTTP 429" in msg or "HTTP 5" in msg:
                self._down_until = time.time() + 60
            raise
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError) as e:
            raise BackendError(f"unexpected API response: {str(data)[:200]}") from e
