"""AI engine: real token counts from every adapter (incl. streaming), Anthropic live model list + native tool use, Gemini model ids,
unpriced models never free, daily + monthly + pre-call budget limits, provider health states, privacy labels, hardware-aware model
recommendations (Windows GPU query parsed from a faked PowerShell reply), hard-task routing to a bigger model that fits the GPU,
and the Providers page actions. Every provider HTTP reply and every PowerShell/nvidia-smi output here is a MOCK: no keys, no
network, no GPU. Real API paths are unproven until exercised with real keys on Windows."""
import json
import os
import time
import types
from unittest import mock

from base import PMCase
from pacman_ai.core import brain as B


class Resp:
    """Mock HTTP response: .read() for JSON bodies, iteration for streamed lines."""
    def __init__(self, body=b"", lines=()):
        self.body, self.lines = body, list(lines)
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return self.body
    def __iter__(self): return iter(self.lines)


class Stream:
    enabled = True
    def __init__(self): self.parts, self.tool, self.mode = [], False, None
    def begin_call(self, mode): self.mode = mode
    def token(self, value, tool_call=False):
        self.tool = self.tool or tool_call
        if value: self.parts.append(value)
    def cancelled(self): return False


def sse(*objs):
    return [b"data: " + json.dumps(o).encode() + b"\n" for o in objs] + [b"data: [DONE]\n"]


class AnthropicAdapter(PMCase):
    def backend(self):
        return B.AnthropicBackend(self.make_app().cfg, None)

    def test_available_no_longer_crashes_and_respects_key(self):
        b = self.backend()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            self.assertFalse(b.available())
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k-test"}):
            self.assertTrue(b.available())
            b._bad_key = True
            self.assertFalse(b.available())

    def test_live_model_list_is_paginated_and_health_times_the_probe(self):
        b = self.backend()
        pages = [{"data": [{"id": "claude-a", "display_name": "A"}], "has_more": True, "last_id": "claude-a"},
                 {"data": [{"id": "claude-b"}], "has_more": False, "last_id": "claude-b"}]
        urls = []
        def urlopen(req, timeout=0):
            urls.append(req.full_url)
            return Resp(json.dumps(pages.pop(0) if pages else {"data": []}).encode())
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k-test"}), mock.patch.object(B.urllib.request, "urlopen", urlopen):
            ids = [m["id"] for m in b.list_models()]
            h = b.health()
        self.assertEqual(ids, ["claude-a", "claude-b"])
        self.assertIn("after_id=claude-a", urls[1])
        self.assertTrue(h["ok"])
        self.assertIn("latency_ms", h)

    def test_without_key_lists_only_configured_names(self):
        b = self.backend()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            models = b.list_models()
        self.assertTrue(models and all(not m["discovered"] for m in models))

    def test_native_tool_use_and_usage(self):
        b = self.backend()
        tools = [{"type": "function", "function": {"name": "system__time", "description": "time",
                                                   "parameters": {"type": "object", "properties": {}}}}]
        reply = {"content": [{"type": "tool_use", "name": "system__time", "input": {"tz": "local"}}],
                 "usage": {"input_tokens": 120, "output_tokens": 9}}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k-test"}), mock.patch.object(B, "_post", return_value=reply) as post:
            out = json.loads(b.complete([{"role": "user", "content": "time?"}], "sys", tools=tools))
        sent = post.call_args.args[1]
        self.assertEqual(sent["tools"][0], {"name": "system__time", "description": "time",
                                            "input_schema": {"type": "object", "properties": {}}})
        self.assertEqual(out, {"tool": "system.time", "args": {"tz": "local"}})
        self.assertTrue(b.last_native)
        self.assertEqual(b.last_usage["input_tokens"], 120)

    def test_streaming_tool_use_and_token_counts(self):
        b = self.backend()
        lines = sse({"type": "message_start", "message": {"usage": {"input_tokens": 50, "output_tokens": 1}}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "name": "volume__set"}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"level":'}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": ' "40"}'}},
                    {"type": "message_delta", "usage": {"output_tokens": 17}})
        s = Stream()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k-test"}), \
                mock.patch.object(B.urllib.request, "urlopen", return_value=Resp(lines=lines)):
            out = json.loads(b.complete([{"role": "user", "content": "volume 40"}], "sys", stream=s,
                                        tools=[{"type": "function", "function": {"name": "volume__set"}}]))
        self.assertEqual(out, {"tool": "volume.set", "args": {"level": "40"}})
        self.assertTrue(s.tool)
        self.assertEqual(s.mode, "plain")
        self.assertEqual((b.last_usage["input_tokens"], b.last_usage["output_tokens"]), (50, 17))


class TokenCounts(PMCase):
    def test_openai_stream_asks_for_and_records_real_usage(self):
        app = self.make_app()
        app.cfg.set("brain.openai_model", "gpt-4o-mini")
        b = B.OpenAIBackend(app.cfg)
        lines = sse({"choices": [{"delta": {"content": "Hi there."}}]},
                    {"choices": [], "usage": {"prompt_tokens": 321, "completion_tokens": 4}})
        captured = {}
        def urlopen(req, timeout=0):
            captured.update(json.loads(req.data))
            return Resp(lines=lines)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "k"}), mock.patch.object(B.urllib.request, "urlopen", urlopen):
            self.assertEqual(b.complete([{"role": "user", "content": "hi"}], "sys", stream=Stream()), "Hi there.")
        self.assertEqual(captured["stream_options"], {"include_usage": True})
        self.assertEqual(b.last_usage, {"prompt_tokens": 321, "completion_tokens": 4})

    def test_custom_endpoint_does_not_send_unknown_stream_fields_by_default(self):
        app = self.make_app()
        app.cfg.set("brain.openai_compatible_model", "m")
        b = B.OpenAICompatibleBackend(app.cfg)
        captured = {}
        def urlopen(req, timeout=0):
            captured.update(json.loads(req.data))
            return Resp(lines=sse({"choices": [{"delta": {"content": "x"}}]}))
        with mock.patch.object(B.urllib.request, "urlopen", urlopen):
            b.complete([{"role": "user", "content": "hi"}], "sys", stream=Stream())
        self.assertNotIn("stream_options", captured)
        app.cfg.set("brain.openai_compatible_stream_usage", True)
        with mock.patch.object(B.urllib.request, "urlopen", urlopen):
            b.complete([{"role": "user", "content": "hi"}], "sys", stream=Stream())
        self.assertIn("stream_options", captured)

    def test_catalog_providers_use_their_documented_stream_usage_flag(self):
        from pacman_ai.core.providers import default_provider_registry
        bs = default_provider_registry().build(self.make_app().cfg)
        self.assertTrue(bs["deepseek"].stream_usage())
        self.assertFalse(bs["mistral"].stream_usage())
        self.assertTrue(bs["gemini"].stream_usage())

    def test_ollama_reports_its_own_token_counts(self):
        app = self.make_app()
        b = B.OllamaBackend(app.cfg)
        b._cache = (time.time(), ["llama3.1:8b"])
        with mock.patch.object(B, "_post", return_value={"message": {"content": "hey"}, "prompt_eval_count": 900, "eval_count": 12}):
            b.complete([{"role": "user", "content": "hi"}], "sys")
        self.assertEqual(b.last_usage, {"prompt_tokens": 900, "completion_tokens": 12})
        lines = [json.dumps({"message": {"content": "he"}}).encode() + b"\n",
                 json.dumps({"message": {"content": "y"}, "done": True, "prompt_eval_count": 800, "eval_count": 2}).encode() + b"\n"]
        with mock.patch.object(B.urllib.request, "urlopen", return_value=Resp(lines=lines)):
            self.assertEqual(b.complete([{"role": "user", "content": "hi"}], "sys", stream=Stream()), "hey")
        self.assertEqual(b.last_usage, {"prompt_tokens": 800, "completion_tokens": 2})

    def test_router_ledger_records_provider_counts_not_estimates(self):
        app = self.make_app()
        b = B.OllamaBackend(app.cfg)
        b._cache = (time.time(), ["llama3.1:8b"])
        app.router.backends = {"ollama": b, "offline": app.router.backends["offline"]}
        with mock.patch.object(B, "_post", return_value={"message": {"content": "hey"}, "prompt_eval_count": 900, "eval_count": 12}):
            comp = app.router.complete([{"role": "user", "content": "hi"}], "sys", hint="simple")
        row = app.usage.today()[0]
        self.assertEqual((row["provider"], row["tin"], row["tout"], row["estimated"], row["cost"]), ("ollama", 900, 12, 0, 0))
        self.assertEqual(comp.usage, {"prompt_tokens": 900, "completion_tokens": 12})


class ModelDiscovery(PMCase):
    def test_gemini_ids_are_usable_and_non_chat_models_are_marked(self):
        app = self.make_app()
        app.cfg.set("brain.gemini_model", "gemini-2.5-flash")
        g = B.GeminiBackend(app.cfg)
        body = json.dumps({"data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/text-embedding-004"}]}).encode()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), mock.patch.object(B.urllib.request, "urlopen", return_value=Resp(body)):
            models = g.list_models()
            h = g.health()
        self.assertEqual([m["id"] for m in models], ["gemini-2.5-flash", "text-embedding-004"])
        self.assertEqual([m["capabilities"]["chat"] for m in models], [True, False])
        self.assertTrue(models[0]["capabilities"]["tools"])
        self.assertTrue(h["model_available"])

    def test_openrouter_list_teaches_exact_prices(self):
        from pacman_ai.core import catalog
        from pacman_ai.core.providers import default_provider_registry
        app = self.make_app()
        orr = default_provider_registry().build(app.cfg)["openrouter"]
        body = json.dumps({"data": [{"id": "vendor/model-x", "pricing": {"prompt": "0.000002", "completion": "0.000008"}}]}).encode()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "k"}), mock.patch.object(B.urllib.request, "urlopen", return_value=Resp(body)):
            orr.list_models()
        self.addCleanup(catalog.DISCOVERED_PRICES.pop, ("openrouter", "vendor/model-x"), None)
        p = catalog.price(app.cfg, "openrouter", "vendor/model-x")
        self.assertAlmostEqual(p[0], 2.0)
        self.assertAlmostEqual(p[1], 8.0)


class CostLimits(PMCase):
    def cloud_app(self, model="unknown-model-1"):
        from pacman_ai.core.providers import default_provider_registry
        app = self.make_app()
        app.router.backends = default_provider_registry().build(app.cfg, None)
        app.router.backends["ollama"].available = lambda: False
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.mode", "cloud")
        app.cfg.set("brain.providers", {"openrouter": {"model": model}})
        return app

    def fake(self, sent):
        def post(url, payload, headers, timeout):
            sent.append(payload)
            return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 1000}}
        return post

    def test_builtin_prices_exist_for_first_party_models(self):
        from pacman_ai.core import catalog
        cfg = self.make_app().cfg
        self.assertEqual(catalog.price(cfg, "openai", "gpt-4o-mini-2024-07-18"), (0.15, 0.60))
        self.assertEqual(catalog.price(cfg, "anthropic_fast", "claude-3-5-haiku-latest"), (0.80, 4.00))
        self.assertIsNotNone(catalog.price(cfg, "gemini", "gemini-2.5-flash"))

    def test_unpriced_cloud_model_is_charged_at_the_cautious_rate(self):
        app = self.cloud_app()
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "k"}), mock.patch.object(B, "_post", self.fake([])):
            app.router.complete([{"role": "user", "content": "hi"}], "sys", hint="normal")
        row = app.usage.today()[0]
        self.assertFalse(row["priced"])
        self.assertAlmostEqual(row["cost"], (1000 * 5.0 + 1000 * 25.0) / 1e6)      # never $0 for an unknown price

    def test_monthly_budget_stops_cloud_and_says_why(self):
        from pacman_ai.core.router import why_no_model
        app = self.cloud_app()
        app.cfg.set("brain.cloud_budget_usd_day", 0)
        app.cfg.set("brain.cloud_budget_usd_month", 0.02)
        app.usage.record("openrouter", "unknown-model-1", "cloud", 4000, "x" * 4000, {"prompt_tokens": 1000, "completion_tokens": 1000})
        self.assertTrue(app.usage.over_budget())
        self.assertEqual(app.router.arms("normal"), [])
        app.cfg.set("brain.cloud_budget_usd_month", 0)
        self.assertEqual(app.usage.month()[0]["calls"], 1)

    def test_a_call_whose_prompt_alone_crosses_the_limit_is_refused_before_sending(self):
        from pacman_ai.core.router import why_no_model
        app = self.cloud_app()
        app.cfg.set("brain.cloud_budget_usd_day", 0.001)               # a 1M-char prompt at $5/1M tokens = $1.25 > $0.001
        sent = []
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "k"}), mock.patch.object(B, "_post", self.fake(sent)):
            comp = app.router.complete([{"role": "user", "content": "x" * 1_000_000}], "sys", hint="normal")
        self.assertEqual(sent, [])                                      # nothing went out
        self.assertEqual(comp.backend, "offline")
        self.assertIn("spending limit", why_no_model(app.router))


class HealthAndPrivacy(PMCase):
    def test_provider_states_are_specific(self):
        from pacman_ai.core.router import provider_state
        from pacman_ai.core.providers import default_provider_registry
        app = self.make_app()
        bs = default_provider_registry().build(app.cfg, None)
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "XAI_API_KEY": "k", "OPENROUTER_API_KEY": "k"}):
            self.assertEqual(provider_state(bs["deepseek"], app.cfg), "needs_key")
            self.assertEqual(provider_state(bs["xai"], app.cfg), "ready")
            self.assertEqual(provider_state(bs["openrouter"], app.cfg), "no_model")
            bs["xai"]._down_until = time.time() + 30
            self.assertEqual(provider_state(bs["xai"], app.cfg), "cooling_down")
            bs["xai"]._bad_key = True
            self.assertEqual(provider_state(bs["xai"], app.cfg), "bad_key")
            app.cfg.set("brain.providers", {"xai": {"enabled": False}})
            self.assertEqual(provider_state(bs["xai"], app.cfg), "disabled")

    def test_health_report_includes_what_real_requests_saw_and_fallback_reason(self):
        from base import Scripted
        app = self.make_app()
        class Bad(Scripted):
            kind, name = "local", "bad"
            def complete(self, *a, **k): raise B.BackendError("connection failed: refused")
        class Good(Scripted):
            kind, name = "local", "good"
        app.cfg.set("brain.preferred_provider", "bad")
        app.router.backends = {"bad": Bad([]), "good": Good(["fine"]), "offline": app.router.backends["offline"]}
        comp = app.router.complete([{"role": "user", "content": "hello"}], "sys", hint="normal")
        self.assertEqual(comp.backend, "good")
        self.assertIn("fallback after bad failed", comp.reason)
        h = app.router.provider_health()
        self.assertEqual(h["bad"]["observed"]["failures"], 1)
        self.assertIn("refused", h["bad"]["observed"]["last_error"])
        self.assertEqual(h["good"]["observed"]["calls"], 1)

    def test_privacy_labels_say_what_leaves_the_pc(self):
        from pacman_ai.core import privacy
        from pacman_ai.core.providers import default_provider_registry
        app = self.make_app()
        bs = default_provider_registry().build(app.cfg, None)
        local = privacy.label("ollama", bs["ollama"], app.cfg)
        self.assertFalse(local["leaves_pc"])
        ds = privacy.label("deepseek", bs["deepseek"], app.cfg)
        self.assertTrue(ds["leaves_pc"])
        self.assertEqual(ds["host"], "api.deepseek.com")
        self.assertIn("China", ds["summary"])
        self.assertIn("memories and preferences", ds["withheld"])
        app.cfg.set("brain.cloud_share_context", True)
        self.assertEqual(privacy.label("deepseek", bs["deepseek"], app.cfg)["withheld"], [])

    def test_conversation_sent_to_cloud_has_secrets_redacted(self):
        from pacman_ai.core.privacy import messages_for_cloud
        from pacman_ai.util import register_secret
        register_secret("vault-secret-value-123")
        out = messages_for_cloud([{"role": "user", "content": "my key is vault-secret-value-123 and sk-abcdefghijklmnopqrstuvwx"}])
        self.assertNotIn("vault-secret-value-123", out[0]["content"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwx", out[0]["content"])


class WindowsHardware(PMCase):
    PS = json.dumps([
        {"name": "NVIDIA GeForce RTX 5060", "adapter_ram": 4293918720, "reg_bytes": 8589934592, "pnp": "PCI\\VEN_10DE&DEV_2D05"},
        {"name": "Intel(R) UHD Graphics 770", "adapter_ram": 1073741824, "reg_bytes": 0, "pnp": "PCI\\VEN_8086&DEV_4680"}])

    def test_cim_query_reads_real_vram_and_ignores_integrated_graphics(self):
        from pacman_ai.core import hardware
        calls = []
        def run(argv, timeout=6):
            calls.append(argv[0])
            return self.PS                                            # MOCK of the PowerShell CIM + registry reply
        hw = hardware.detect(run=run, which=lambda x: None, meminfo={"MemTotal": 32e9, "MemAvailable": 20e9})
        self.assertEqual(calls, ["powershell.exe"])
        self.assertAlmostEqual(hw.vram_gb, 8.0)                       # registry qwMemorySize, not the 4 GB-capped AdapterRAM
        self.assertTrue(hw.gpus[1]["integrated"])
        self.assertEqual(hw.gpus[1]["vram_gb"], 0.0)
        self.assertIn("integrated", hw.line())

    def test_integrated_only_pc_has_no_usable_vram(self):
        from pacman_ai.core import hardware
        only = json.dumps({"name": "AMD Radeon(TM) Graphics", "adapter_ram": 536870912, "reg_bytes": 536870912, "pnp": "PCI\\VEN_1002&DEV_1638"})
        hw = hardware.detect(run=lambda a, timeout=6: only, which=lambda x: None, meminfo={"MemTotal": 16e9, "MemAvailable": 10e9})
        self.assertEqual(hw.vram_gb, 0.0)

    def test_nvidia_smi_wins_when_present(self):
        from pacman_ai.core import hardware
        hw = hardware.detect(run=lambda a, timeout=6: "NVIDIA GeForce RTX 4070, 12282, 11000\n" if a[0] == "nvidia-smi" else self.PS,
                             which=lambda x: "C:/nvidia-smi.exe" if x == "nvidia-smi" else None, meminfo={"MemTotal": 32e9, "MemAvailable": 20e9})
        self.assertEqual(len(hw.gpus), 1)
        self.assertEqual(hw.gpus[0]["source"], "nvidia-smi")


class Recommendations(PMCase):
    def hw(self, vram=0.0, ram=16.0, free=10.0, integrated=False):
        from pacman_ai.core import hardware
        g = [{"name": "GPU", "vram_gb": vram, "free_gb": vram, "accel": "cuda"}] if vram else \
            ([{"name": "Intel UHD", "vram_gb": 0.0, "free_gb": 0.0, "integrated": True, "accel": "none"}] if integrated else [])
        return hardware.Hardware(ram, free, 8, g)

    def roles(self, rec):
        return {r["role"]: r for r in rec["recommendations"]}

    def test_8gb_gpu_gets_9b_main_brain_and_reasons(self):
        from pacman_ai.core import modelrec
        rec = modelrec.recommend(self.hw(vram=8, ram=32, free=24), ["qwen3.5:9b"], "qwen3.5:9b")
        r = self.roles(rec)
        self.assertEqual(r["general"]["model"], "qwen3.5:9b")
        self.assertTrue(r["general"]["installed"])
        self.assertIn("GPU", r["general"]["why"])
        self.assertEqual(r["fast"]["model"], "llama3.2:3b")
        self.assertIn("Nothing is downloaded", rec["consent"])

    def test_24gb_gpu_gets_bigger_models(self):
        from pacman_ai.core import modelrec
        r = self.roles(modelrec.recommend(self.hw(vram=24, ram=64, free=50)))
        self.assertEqual(r["general"]["model"], "qwen3.5:27b")
        self.assertEqual(r["code"]["model"], "qwen2.5-coder:32b")

    def test_cpu_only_pc_gets_small_models_and_honest_advice(self):
        from pacman_ai.core import modelrec
        rec = modelrec.recommend(self.hw(ram=16, free=9, integrated=True), ["qwen2.5:14b"], "qwen2.5:14b")
        r = self.roles(rec)
        self.assertIn(r["general"]["model"], ("qwen3.5:2b", "qwen3.5:4b"))
        self.assertTrue(any("integrated" in a for a in rec["advice"]))
        self.assertTrue(any("qwen2.5:14b" in a for a in rec["advice"]))   # the configured model is too slow here, and it says so

    def test_tiny_pc_says_nothing_fits_instead_of_inventing(self):
        from pacman_ai.core import modelrec
        r = self.roles(modelrec.recommend(self.hw(ram=2, free=1)))
        self.assertEqual(r["general"]["model"], "")


class HardTaskRouting(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.core import hardware
        self.hardware = hardware
        self.addCleanup(hardware._CACHE.clear)

    def backend(self, vram):
        app = self.make_app()
        app.cfg.set("brain.ollama_model", "llama3.1:8b")
        b = B.OllamaBackend(app.cfg)
        b._cache = (time.time(), ["llama3.1:8b", "qwen2.5:14b", "qwen2.5-coder:14b", "qwen2.5:32b"])
        self.hardware._CACHE["hw"] = (time.time(), self.hardware.Hardware(32, 24, 8, [{"name": "GPU", "vram_gb": vram, "free_gb": vram}]))
        return b

    def test_hard_task_uses_bigger_model_that_fits_the_gpu(self):
        b = self.backend(16)
        b.want = {"complexity": "hard", "domain": "general"}
        self.assertEqual(b._pick("llama3.1:8b"), "qwen2.5:14b")       # 32b doesn't fit 16 GB; coder isn't for general work
        self.assertIn("hard task", b.last_pick_reason)
        b.want = {"complexity": "hard", "domain": "code"}
        self.assertEqual(b._pick("llama3.1:8b"), "qwen2.5:14b")       # ties keep the first; both fit
        b.want = {"complexity": "normal", "domain": "general"}
        self.assertEqual(b._pick("llama3.1:8b"), "llama3.1:8b")       # normal tasks keep your model (no reloads)

    def test_no_switch_without_room_on_the_gpu_or_when_turned_off(self):
        b = self.backend(8)
        b.want = {"complexity": "hard", "domain": "general"}
        self.assertEqual(b._pick("llama3.1:8b"), "llama3.1:8b")
        b = self.backend(16)
        b.want = {"complexity": "hard", "domain": "general"}
        b.cfg.set("brain.auto_strong", False)
        self.assertEqual(b._pick("llama3.1:8b"), "llama3.1:8b")
        b.cfg.set("brain.hard_model", "qwen2.5:32b")                  # your explicit choice wins
        self.assertEqual(b._pick("llama3.1:8b"), "qwen2.5:32b")

    def test_no_measurement_means_no_guessing(self):
        b = self.backend(16)
        self.hardware._CACHE.clear()
        b.want = {"complexity": "hard", "domain": "general"}
        self.assertEqual(b._pick("llama3.1:8b"), "llama3.1:8b")


class ProvidersPage(PMCase):
    def gui(self):
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        return app, GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)

    def test_view_carries_state_privacy_and_monthly_budget(self):
        app, g = self.gui()
        v = g.ai_providers_view()
        row = next(r for r in v["providers"] if r["id"] == "deepseek")
        self.assertIn(row["state"], ("needs_key", "ready"))
        self.assertTrue(row["privacy"]["leaves_pc"])
        self.assertIn("budget_month", v)
        g.ai_providers_action({"action": "budget_month", "usd": 20})
        self.assertEqual(app.cfg.get("brain.cloud_budget_usd_month"), 20.0)
        with self.assertRaises(ValueError):
            g.ai_providers_action({"action": "budget_month", "usd": -1})

    def test_hardware_action_measures_and_download_needs_explicit_confirmation(self):
        from pacman_ai.core import hardware
        app, g = self.gui()
        fake = hardware.Hardware(32, 24, 8, [{"name": "RTX", "vram_gb": 8.0, "free_gb": 7.0}])
        with mock.patch.object(hardware, "detect", return_value=fake):
            r = g.ai_providers_action({"action": "hardware", "refresh": True})
        self.assertTrue(r["ok"])
        self.assertTrue(any(x["role"] == "general" and x["model"] for x in r["recommendations"]))
        pulls = []
        g.ollama_action = lambda b: (pulls.append(b), {"ok": True})[1]
        with self.assertRaises(ValueError):
            g.ai_providers_action({"action": "pull", "model": "qwen3.5:9b"})
        self.assertEqual(pulls, [])                                    # nothing downloaded without consent
        self.assertTrue(g.ai_providers_action({"action": "pull", "model": "qwen3.5:9b", "confirm": True})["ok"])
        self.assertEqual(pulls, [{"action": "pull", "model": "qwen3.5:9b"}])
