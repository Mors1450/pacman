"""AI brain: model backends. Ollama (local, private), Anthropic Claude (cloud) - plus the offline
fallback in offline.py. All speak the same interface so the router can swap them freely."""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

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


def _post_sse(url: str, payload: dict, headers: dict, timeout: float, on_event, cancelled=lambda: False) -> None:
    """Read Server-Sent Events until [DONE], closing the response promptly on cancellation."""
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                if cancelled():
                    raise Cancelled()
                line = raw.decode(errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                on_event(obj)
    except urllib.error.HTTPError as e:
        raise BackendError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise BackendError(f"connection failed: {e}") from e


_NOT_CHAT = ("embed", "tts", "whisper", "dall-e", "moderation", "transcribe", "realtime", "image", "audio", "search-preview",
             "davinci", "babbage", "imagen", "veo", "aqa", "rerank", "sora")


def is_chat_model(model_id: str) -> bool:
    """True unless the id clearly names an embedding/speech/image/moderation model (provider lists mix them in)."""
    low = model_id.lower()
    return not any(h in low for h in _NOT_CHAT)


class Backend:
    name = "backend"
    kind = "local"            # local | cloud | offline
    supports_vision = False
    native_tools = False      # True when the backend can take structured tool schemas (see OllamaBackend)

    def available(self) -> bool:
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False) -> str:
        raise NotImplementedError

    def list_models(self) -> list[dict]:
        """Common model-catalog shape: id, provider, local, capabilities."""
        return []

    def health(self) -> dict:
        return {"ok": bool(self.available()), "provider": self.name, "kind": self.kind}

    def model_info(self, model: str | None = None) -> dict:
        return {"id": model or "", "provider": self.name, "capabilities": {"vision": self.supports_vision,
                "tools": self.native_tools, "stream": bool(getattr(self, "streams", False))}}

    def generate(self, messages, system, **options) -> str:
        """Provider-neutral one-shot generation entry point."""
        return self.complete(messages, system, **options)

    def validate_config(self) -> dict:
        return self.health()


def native_to_protocol(msg: dict, content: str) -> str:
    """Turn an Ollama native reply into Pakman's JSON protocol so the orchestrator has ONE format to handle.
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
                return json.dumps(obj)               # the model answered in Pakman's JSON protocol anyway
        except ValueError:
            pass
    return json.dumps({"final": text})


def _ollama_usage(obj: dict) -> dict | None:
    """Ollama's own token counts (prompt_eval_count / eval_count) in the shared usage shape, or None when absent."""
    try:
        tin, tout = int(obj.get("prompt_eval_count") or 0), int(obj.get("eval_count") or 0)
    except (TypeError, ValueError, AttributeError):
        return None
    return {"prompt_tokens": tin, "completion_tokens": tout} if (tin or tout) else None


class OllamaBackend(Backend):
    kind = "local"
    native_tools = True
    last_usage: dict | None = None
    streams = True            # can pass tokens to a Stream while the model is still writing

    def __init__(self, cfg, name="ollama"):
        self.cfg, self.name = cfg, name
        self._cache: tuple[float, list[str]] | None = None
        self.supports_vision = True   # if a vision model is installed (checked at call time)
        self.want: dict = {}          # per-call hints set by the router: complexity / domain
        self.last_model = ""
        self.last_native = False
        self.last_pick_reason = ""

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

    def list_models(self) -> list[dict]:
        return [{"id": m, "provider": self.name, "local": True, "capabilities": {
            "vision": _models.profile(m).vision, "tools": _models.profile(m).tools, "stream": True}}
                for m in self._models()]

    def health(self) -> dict:
        models = self._models()
        return {"ok": bool(models), "checked": True, "provider": self.name, "kind": self.kind,
                "models": len(models), "model_configured": bool(self.cfg.get("brain.ollama_model"))}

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
        """Load the chat model (and the embedding model) into memory with an empty request, so the first real one is fast.
        Also measures the hardware once, so hard tasks can pick a bigger model that fits the GPU without waiting on detection."""
        try:
            from . import hardware
            hardware.detect_cached()
        except Exception:  # noqa: BLE001
            pass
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
        self.last_pick_reason = ""
        fast = self._fast_model(models, configured) if (self.want.get("lean") and not need_vision) else None
        if fast:
            self.last_pick_reason = f"plain chat -> small fast model {fast}"
            return fast                             # a plain chat question: the small fast model answers it several times quicker
        if self.want.get("complexity") == "hard" and not need_vision:
            strong = self._strong_model(models, configured)
            if strong:
                self.last_pick_reason = f"hard task -> larger installed model {strong} (fits this PC's GPU)"
                return strong
        if self.cfg.get("brain.auto_model", False) or need_vision:
            best = _models.choose(models, self.want.get("complexity", "normal"), self.want.get("domain", "general"),
                                  need_vision, preferred=wanted)
            if best:
                if best != configured:
                    self.last_pick_reason = f"{'picture' if need_vision else self.want.get('complexity', 'normal') + ' task'} -> {best}"
                return best
        return configured or models[0]

    def _strong_model(self, models: list[str], configured: str | None) -> str | None:
        """For a HARD task: `brain.hard_model` if set, else (brain.auto_strong) the largest installed tool-capable chat model that is
        bigger than the main one AND fits in this PC's GPU memory (core/hardware). Uses only an already-measured hardware reading,
        so this never adds a detection delay to a request; with no usable GPU nothing changes (a bigger model on the CPU is slower,
        not smarter-in-practice)."""
        want = str(self.cfg.get("brain.hard_model", "") or "")
        if want:                                     # exact tag first: "qwen2.5:32b" must not resolve to an installed qwen2.5:14b
            hit = next((m for m in models if m == want), None) or \
                (next((m for m in models if m.split(":")[0] == want), None) if ":" not in want else None)
            return hit if hit and hit != configured else None
        if not self.cfg.get("brain.auto_strong", True) or not configured:
            return None
        from . import hardware
        hw = hardware.cached()
        if hw is None or not hw.vram_gb:
            return None
        base = _models.profile(configured).size_b
        coding = self.want.get("domain") == "code"
        best, best_size = None, base
        for m in models:
            p = _models.profile(m)
            if p.embedding or p.vision or not p.tools or (p.coder and not coding) or p.size_b <= best_size:
                continue
            if hardware.estimate(m, hw, int(self.cfg.get("brain.num_ctx", 8192))).where != "gpu":
                continue
            best, best_size = m, p.size_b
        return best

    def _pick_main(self) -> str:
        models = self._models()
        wanted = self.cfg.get("brain.ollama_model")
        return next((m for m in models if m == wanted or m.split(":")[0] == wanted.split(":")[0]), None) or (models[0] if models else wanted)

    def _fast_model(self, models: list[str], configured: str | None) -> str | None:
        """The model for plain chat: `brain.fast_model` if you set one, otherwise (brain.auto_fast) the largest installed chat model of
        4B parameters or less that can follow Pakman's protocol. None when the main model is already small, or none is installed."""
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

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, stream=None, tools=None) -> str:
        msgs = [{"role": "system", "content": system}] + normalize(messages)
        model = self._pick(getattr(self, "override_model", "") or self.cfg.get("brain.ollama_model"), need_vision=bool(images))
        if images:
            if not _models.profile(model).vision:
                raise BackendError("no vision-capable Ollama model installed (try: ollama pull llava)")
            msgs[-1]["images"] = [base64.b64encode(open(p, "rb").read()).decode() for p in images]
        # num_ctx matters a lot: Ollama's default window (2-4k tokens) silently CUTS OFF the start of Pakman's prompt
        # (its instructions + tool list), which makes a local model look far dumber than it is.
        small = bool(self.want.get("lean")) and model != self._pick_main()        # the small fast model gets a small window (and stays loaded with it)
        payload = {"model": model, "messages": msgs, "stream": False,
                   "keep_alive": self.cfg.get("brain.keep_alive", "2h"),
                   "options": {"temperature": temperature, "num_predict": max_tokens,
                               "num_ctx": int(self.cfg.get("brain.fast_num_ctx", 4096)) if small else int(self.cfg.get("brain.num_ctx", 8192)),
                               "repeat_penalty": 1.05}}
        if _models.profile(model).reasoning and self.cfg.get("brain.no_think", True):
            payload["think"] = False                # Qwen3.x etc.: "thinking" can burn the whole budget before a word is said (OpenJarvis does the same)
        self.last_model, self.last_native, self.last_usage = model, False, None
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
        self.last_usage = _ollama_usage(data)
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
            if obj.get("done"):
                self.last_usage = _ollama_usage(obj)      # the final chunk carries prompt_eval_count / eval_count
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


class OpenAICompatibleBackend(Backend):
    """OpenAI Chat Completions-compatible provider (OpenAI, LM Studio, llama.cpp, and compatible gateways)."""
    streams = True

    def __init__(self, cfg, vault=None, *, name="openai_compatible", url_key="brain.openai_compatible_url",
                 model_key="brain.openai_compatible_model", key_name_key="brain.openai_compatible_key_name",
                 env_key="OPENAI_API_KEY", vision_key="brain.openai_compatible_vision"):
        self.cfg, self.vault = cfg, vault
        self.name = name
        self.url_key, self.model_key = url_key, model_key
        self.key_name_key, self.env_key, self.vision_key = key_name_key, env_key, vision_key
        self._down_until = 0.0
        self._bad_key = False
        self._cache: tuple[float, list[dict]] | None = None
        self.last_native = False

    @property
    def base_url(self) -> str:
        return str(self.cfg.get(self.url_key, "")).strip().rstrip("/")

    @property
    def supports_vision(self) -> bool:
        return bool(self.cfg.get(self.vision_key, False))

    @supports_vision.setter
    def supports_vision(self, enabled: bool) -> None:
        self.cfg.set(self.vision_key, bool(enabled))

    def _parsed_url(self):
        p = urlparse(self.base_url)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
            raise BackendError("provider URL must be an http(s) base URL without credentials, query, or fragment")
        return p

    @property
    def kind(self) -> str:
        try:
            return "local" if self._parsed_url().hostname.lower() in ("localhost", "127.0.0.1", "::1") else "cloud"
        except (BackendError, AttributeError):
            return "cloud"

    def _key(self) -> str | None:
        key = os.environ.get(self.env_key)
        if not key and self.vault is not None:
            try:
                key = self.vault.get(self.cfg.get(self.key_name_key, "openai_compatible_api_key"))
            except Exception:  # noqa: BLE001 - a locked vault means this provider is not configured yet
                key = None
        if key:
            register_secret(key)
        return key

    override_model = ""                                  # set by the router for a per-task route ("coding -> deepseek:...")
    last_usage: dict | None = None                       # the provider's own token counts for the last call, when it sends them

    def _model(self) -> str:
        return str(self.override_model or self.cfg.get(self.model_key, "") or "").strip()

    def stream_usage(self) -> bool:
        """Ask for token counts in the stream (OpenAI's stream_options.include_usage). Off by default for arbitrary endpoints:
        some older OpenAI-compatible servers reject unknown fields. Per provider: <prefix>_stream_usage / catalog spec."""
        return bool(self.cfg.get(self.model_key.rsplit("_model", 1)[0] + "_stream_usage", False))

    def available(self) -> bool:
        try:
            self._parsed_url()
        except BackendError:
            return False
        return bool(self._model()) and (self.kind == "local" or bool(self._key())) \
            and not self._bad_key and time.time() >= self._down_until

    def _url(self, endpoint: str) -> str:
        base = self.base_url
        return base + "/" + endpoint.lstrip("/")

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        key = self._key()
        if key:
            h["Authorization"] = "Bearer " + key
        return h

    def _get(self, endpoint: str, timeout: float = 5) -> dict:
        req = urllib.request.Request(self._url(endpoint), headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode())
            if not isinstance(data, dict):
                raise BackendError("provider returned an invalid response")
            return data
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:300]
            if e.code in (401, 403):
                self._bad_key = True
            raise BackendError(f"HTTP {e.code}: {body}") from e
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            raise BackendError(f"connection failed: {e}") from e

    def list_models(self) -> list[dict]:
        if self._cache and time.time() - self._cache[0] < 15:
            return list(self._cache[1])
        data = self._get("models")
        rows = data.get("data", [])
        if not isinstance(rows, list):
            raise BackendError("provider model list was not a list")
        self._on_model_rows(rows)
        items = [{"id": self._model_id(str(m["id"])), "provider": self.name, "local": self.kind == "local", "discovered": True,
                  "capabilities": {"vision": self.supports_vision, "tools": bool(self.native_tools), "stream": True,
                                   "chat": is_chat_model(str(m["id"]))}}
                 for m in rows if isinstance(m, dict) and m.get("id")]
        self._cache = (time.time(), items)
        return list(items)

    @staticmethod
    def _model_id(raw: str) -> str:
        return raw

    def _on_model_rows(self, rows: list) -> None:
        """Hook for providers whose model list carries extra facts (OpenRouter: prices)."""

    def health(self) -> dict:
        t0 = time.time()
        try:
            self._cache = None                            # a health check is a real request, not a cached answer
            models = self.list_models()
            wanted = self._model()
            return {"ok": bool(models), "checked": True, "provider": self.name, "kind": self.kind,
                    "model_configured": bool(wanted), "model_available": not models or wanted in {m["id"] for m in models},
                    "models": len(models), "latency_ms": int((time.time() - t0) * 1000)}
        except BackendError as e:
            return {"ok": False, "checked": True, "provider": self.name, "kind": self.kind, "error": str(e)}

    def model_info(self, model: str | None = None) -> dict:
        wanted = model or self._model()
        found = next((m for m in self.list_models() if m["id"] == wanted), None)
        return found or {"id": wanted, "provider": self.name, "local": self.kind == "local",
                         "capabilities": {"vision": self.supports_vision, "tools": bool(self.native_tools), "stream": True, "chat": True}}

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None, stream=None) -> str:
        if not self.available():
            raise BackendError("provider is not configured or is unavailable")
        native = bool(tools) and not images
        self.last_native = False
        msgs = [{"role": "system", "content": system}] + normalize(messages)
        if images:
            user = msgs[-1]
            content = [{"type": "text", "text": user["content"]}]
            for p in images:
                ext = os.path.splitext(p)[1].lower().lstrip(".") or "png"
                mt = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
                payload = base64.b64encode(open(p, "rb").read()).decode()
                content.append({"type": "image_url", "image_url": {"url": f"data:{mt};base64,{payload}"}})
            msgs[-1] = {"role": "user", "content": content}
        payload = {"model": self._model(), "messages": msgs,
                   "max_tokens": int(max_tokens), "temperature": float(temperature)}
        self.last_model, self.last_usage = payload["model"], None
        if native:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        elif json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            if stream is not None and stream.enabled and not images:
                payload["stream"] = True
                if self.stream_usage():
                    payload["stream_options"] = {"include_usage": True}   # the last chunk then carries the real token counts
                stream.begin_call("json")
                parts: list[str] = []
                tool_calls: dict[int, dict] = {}

                def on_event(obj: dict) -> None:
                    if isinstance(obj.get("usage"), dict) and obj["usage"]:
                        self.last_usage = obj["usage"]
                    choices = obj.get("choices") or []
                    delta = (choices[0] or {}).get("delta") or {} if choices else {}
                    piece = delta.get("content") or ""
                    if piece:
                        parts.append(piece)
                        stream.token(piece)
                    for call in delta.get("tool_calls") or []:
                        index = int(call.get("index", 0))
                        item = tool_calls.setdefault(index, {"id": "", "type": "function",
                                                              "function": {"name": "", "arguments": ""}})
                        if call.get("id"):
                            item["id"] = call["id"]
                        fn = call.get("function") or {}
                        item["function"]["name"] += fn.get("name") or ""
                        item["function"]["arguments"] += fn.get("arguments") or ""

                _post_sse(self._url("chat/completions"), payload, self._headers(),
                          float(self.cfg.get("brain.timeout", 120)), on_event, stream.cancelled)
                content = "".join(parts)
                if native and tool_calls:
                    self.last_native = True
                    return native_to_protocol({"content": content, "tool_calls": [tool_calls[i] for i in sorted(tool_calls)]}, content)
                return content
            data = _post(self._url("chat/completions"), payload, self._headers(), float(self.cfg.get("brain.timeout", 120)))
        except BackendError as e:
            msg = str(e)
            if "HTTP 401" in msg or "HTTP 403" in msg:
                self._bad_key = True
            elif "connection failed" in msg or "HTTP 429" in msg or "HTTP 5" in msg:
                self._down_until = time.time() + 60
            raise
        if isinstance(data.get("usage"), dict):
            self.last_usage = data["usage"]
        try:
            message = data["choices"][0]["message"]
            content = message.get("content") or ""
            if native and message.get("tool_calls"):
                self.last_native = True
                return native_to_protocol(message, str(content))
            if isinstance(content, list):
                return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
            return str(content or "")
        except (KeyError, IndexError, TypeError) as e:
            raise BackendError(f"unexpected OpenAI-compatible response: {str(data)[:200]}") from e


class OpenAIBackend(OpenAICompatibleBackend):
    """First-party OpenAI API provider, kept separate from arbitrary compatible endpoints."""
    native_tools = True

    def __init__(self, cfg, vault=None):
        super().__init__(cfg, vault, name="openai", url_key="brain.openai_url", model_key="brain.openai_model",
                         key_name_key="brain.openai_key_name", env_key="OPENAI_API_KEY", vision_key="brain.openai_vision")

    def stream_usage(self) -> bool:
        return True


class GeminiBackend(OpenAICompatibleBackend):
    """Google Gemini through its documented OpenAI-compatible Chat Completions endpoint."""
    native_tools = True

    def __init__(self, cfg, vault=None):
        super().__init__(cfg, vault, name="gemini", url_key="brain.gemini_url", model_key="brain.gemini_model",
                         key_name_key="brain.gemini_key_name", env_key="GEMINI_API_KEY", vision_key="brain.gemini_vision")

    def stream_usage(self) -> bool:
        return True

    @staticmethod
    def _model_id(raw: str) -> str:
        """Gemini's OpenAI-compatible /models lists "models/gemini-..."; chat requests use the bare name."""
        return raw[7:] if raw.startswith("models/") else raw


class AnthropicBackend(Backend):
    kind = "cloud"
    supports_vision = True
    streams = True
    URL = "https://api.anthropic.com/v1/messages"

    override_model = ""
    native_tools = True        # Messages API tool use: OpenAI-style schemas are converted in _anthropic_tools
    last_usage: dict | None = None

    def __init__(self, cfg, vault, fast=False, name=None):
        self.cfg, self.vault, self.fast = cfg, vault, fast
        self.name = name or ("anthropic_fast" if fast else "anthropic")
        self.model_key = "brain.cloud_fast_model" if fast else "brain.cloud_model"
        self._down_until = 0.0          # was unreachable dead code after a return: available() raised AttributeError
        self._bad_key = False
        self._cache: tuple[float, list[dict]] | None = None
        self.last_model = ""
        self.last_native = False

    def _model(self) -> str:
        return str(self.override_model or self.cfg.get(self.model_key) or "")

    def _key(self) -> str | None:
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key and self.vault is not None:
            try:
                key = self.vault.get(self.cfg.get("brain.anthropic_key_name", "anthropic_api_key"))
            except Exception:  # noqa: BLE001 - a locked vault means this provider is not configured yet
                key = None
        if key:
            register_secret(key)
        return key

    def available(self) -> bool:
        return bool(self._key()) and not self._bad_key and time.time() >= self._down_until

    def _get(self, url: str, timeout: float = 8) -> dict:
        key = self._key()
        if not key:
            raise BackendError("API key is not available in the encrypted Vault or environment")
        req = urllib.request.Request(url, headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                self._bad_key = True
            raise BackendError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}") from e
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            raise BackendError(f"connection failed: {e}") from e
        if not isinstance(data, dict):
            raise BackendError("provider returned an invalid response")
        return data

    def list_models(self) -> list[dict]:
        """The account's live model list (GET /v1/models, paginated). Falls back to the configured names when there is no key."""
        if self._cache and time.time() - self._cache[0] < 60:
            return list(self._cache[1])
        if not self._key():
            return [{"id": str(self.cfg.get(k)), "provider": self.name, "local": False, "discovered": False,
                     "capabilities": {"vision": True, "tools": True, "stream": True, "chat": True}}
                    for k in ("brain.cloud_fast_model", "brain.cloud_model") if self.cfg.get(k)]
        items: list[dict] = []
        after = ""
        for _ in range(5):                                   # 5 pages x 1000 is far more than Anthropic has ever listed
            data = self._get("https://api.anthropic.com/v1/models?limit=1000" + (f"&after_id={after}" if after else ""))
            rows = data.get("data")
            if not isinstance(rows, list):
                raise BackendError("provider model list was not a list")
            items += [{"id": str(m["id"]), "provider": self.name, "local": False, "discovered": True,
                       "label": str(m.get("display_name") or m["id"]),
                       "capabilities": {"vision": True, "tools": True, "stream": True, "chat": True}}
                      for m in rows if isinstance(m, dict) and m.get("id")]
            after = str(data.get("last_id") or "")
            if not data.get("has_more") or not after:
                break
        self._cache = (time.time(), items)
        return list(items)

    def health(self) -> dict:
        if not self._key():
            return {"ok": False, "checked": True, "provider": self.name, "kind": self.kind,
                    "error": "API key is not available in the encrypted Vault or environment"}
        t0 = time.time()
        try:
            data = self._get("https://api.anthropic.com/v1/models?limit=1")
        except BackendError as e:
            return {"ok": False, "checked": True, "provider": self.name, "kind": self.kind, "error": str(e)}
        return {"ok": isinstance(data.get("data"), list), "checked": True, "provider": self.name,
                "kind": self.kind, "models": len(data.get("data", []) or []), "latency_ms": int((time.time() - t0) * 1000)}

    @staticmethod
    def _anthropic_tools(tools: list) -> list[dict]:
        """OpenAI/Ollama function schemas -> Anthropic Messages API tool definitions (name, description, input_schema)."""
        out = []
        for t in tools or []:
            fn = (t or {}).get("function") or {}
            if not fn.get("name"):
                continue
            out.append({"name": str(fn["name"])[:64], "description": str(fn.get("description", ""))[:1000],
                        "input_schema": fn.get("parameters") or {"type": "object", "properties": {}}})
        return out

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, stream=None, tools=None) -> str:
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
        model = self._model()
        payload = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system, "messages": msgs}
        native = bool(tools) and not images
        if native:
            payload["tools"] = self._anthropic_tools(tools)
            payload["tool_choice"] = {"type": "auto"}
            native = bool(payload["tools"])
            if not native:
                payload.pop("tools")
                payload.pop("tool_choice")
        self.last_model, self.last_usage, self.last_native = model, None, False
        try:
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
            if stream is not None and stream.enabled and not images:
                payload["stream"] = True
                stream.begin_call("plain" if native else "json")
                parts: list[str] = []
                calls: dict[int, dict] = {}
                usage: dict = {}

                def on_event(obj: dict) -> None:
                    kind = obj.get("type")
                    if kind == "message_start":                     # input token count arrives first...
                        usage.update(((obj.get("message") or {}).get("usage")) or {})
                    elif kind == "message_delta":                   # ...the output count at the end
                        usage.update(obj.get("usage") or {})
                    elif kind == "content_block_start":
                        block = obj.get("content_block") or {}
                        if block.get("type") == "tool_use":
                            calls[int(obj.get("index", 0))] = {"name": block.get("name", ""), "json": ""}
                            stream.token("", tool_call=True)
                    elif kind == "content_block_delta":
                        delta = obj.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            parts.append(delta["text"])
                            stream.token(delta["text"])
                        elif delta.get("type") == "input_json_delta":
                            call = calls.get(int(obj.get("index", 0)))
                            if call is not None:
                                call["json"] += delta.get("partial_json") or ""
                    elif kind == "error":
                        raise BackendError(f"Anthropic: {str(obj.get('error'))[:200]}")

                _post_sse(self.URL, payload, headers, float(self.cfg.get("brain.timeout", 120)), on_event, stream.cancelled)
                self.last_usage = usage or None
                content = "".join(parts)
                if native and calls:
                    self.last_native = True
                    return native_to_protocol({"tool_calls": [{"function": {"name": c["name"], "arguments": c["json"] or "{}"}}
                                                              for _, c in sorted(calls.items())]}, content)
                return content
            data = _post(self.URL, payload, headers, float(self.cfg.get("brain.timeout", 120)))
        except BackendError as e:
            msg = str(e)
            if "HTTP 401" in msg or "HTTP 403" in msg:
                self._bad_key = True
            elif "connection failed" in msg or "HTTP 429" in msg or "HTTP 5" in msg or "overloaded" in msg.lower():
                self._down_until = time.time() + 60
            raise
        if isinstance(data.get("usage"), dict):
            self.last_usage = data["usage"]                   # input_tokens / output_tokens (core/usage.py reads both spellings)
        try:
            blocks = data["content"]
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            uses = [b for b in blocks if b.get("type") == "tool_use"]
        except (KeyError, TypeError, AttributeError) as e:
            raise BackendError(f"unexpected API response: {str(data)[:200]}") from e
        if native and uses:
            self.last_native = True
            return native_to_protocol({"tool_calls": [{"function": {"name": u.get("name", ""), "arguments": u.get("input") or {}}}
                                                      for u in uses]}, text)
        return text
