"""Provider contract and explicit paid-inference authorization tests."""
import json
import os
from unittest import mock

from base import PMCase, Scripted


class ProviderRouting(PMCase):
    def test_preferred_provider_is_tried_first_but_local_fallback_remains(self):
        app = self.make_app()

        class Local(Scripted):
            kind, name = "local", "local_test"

        class Preferred(Scripted):
            kind, name = "local", "preferred_test"

        local, preferred = Local(["fallback"]), Preferred(["preferred"])
        app.router.backends = {"local_test": local, "preferred_test": preferred, "offline": app.router.backends["offline"]}
        app.cfg.set("brain.preferred_provider", "preferred_test")
        self.assertEqual(app.router.arms("normal")[0], "preferred_test")
        self.assertIn("local_test", app.router.arms("normal"))
        comp = app.router.complete([{"role": "user", "content": "hello"}], "system", hint="normal")
        self.assertEqual(comp.backend, "preferred_test")

    def test_unexpected_provider_error_falls_back_to_next_ai(self):
        app = self.make_app()

        class Broken(Scripted):
            kind, name = "local", "broken_test"
            def complete(self, *args, **kwargs):
                raise RuntimeError("unexpected adapter bug")

        class Healthy(Scripted):
            kind, name = "local", "healthy_test"

        app.router.backends = {
            "broken_test": Broken([]),
            "healthy_test": Healthy(["healthy fallback"]),
            "offline": app.router.backends["offline"],
        }
        app.cfg.set("brain.preferred_provider", "broken_test")
        result = app.router.complete([{"role": "user", "content": "hello"}], "system", hint="normal")
        self.assertEqual(result.backend, "healthy_test")
        self.assertEqual(result.text, "healthy fallback")
        self.assertTrue(any("RuntimeError" in item for item in app.router.last_errors))
        self.assertEqual(app.router.stats["broken_test"]["failures"], 1)

    def test_specialist_agent_route_overrides_domain_route(self):
        from pacman_ai.core.usage import attributed

        app = self.make_app()

        class Local(Scripted):
            kind = "local"

        general = Local(["general route"])
        specialist = Local(["specialist route"])
        app.router.backends = {
            "general_test": general,
            "engineer_test": specialist,
            "offline": app.router.backends["offline"],
        }
        app.cfg.set("brain.routes", {"general": "general_test"})
        app.cfg.set("brain.agent_routes", {"software_engineer": "engineer_test"})

        with attributed("software_engineer|42"):
            result = app.router.complete([{"role": "user", "content": "write a test"}], "system", hint="normal")

        self.assertEqual(result.backend, "engineer_test")
        self.assertEqual(result.text, "specialist route")
        self.assertIn("your route for general tasks", result.reason)

    def test_ineligible_cloud_agent_route_falls_back_to_allowed_domain_route(self):
        from pacman_ai.core.usage import attributed

        app = self.make_app()

        class Local(Scripted):
            kind = "local"

        class Cloud(Scripted):
            kind = "cloud"

        local = Local(["safe local fallback"])
        cloud = Cloud(["should not be called"])
        app.router.backends = {
            "local_test": local,
            "cloud_test": cloud,
            "offline": app.router.backends["offline"],
        }
        app.cfg.set("brain.routes", {"general": "local_test"})
        app.cfg.set("brain.agent_routes", {"research_agent": "cloud_test"})
        # Cloud inference remains opt-in: a per-agent preference cannot bypass this gate.
        app.cfg.set("brain.mode", "auto")
        app.cfg.set("brain.allow_paid_calls", False)

        with attributed("research_agent|43"):
            result = app.router.complete([{"role": "user", "content": "summarize this"}], "system", hint="normal")

        self.assertEqual(result.backend, "local_test")
        self.assertEqual(result.text, "safe local fallback")
        self.assertEqual(cloud.seen, [])


    def test_provider_factories_are_registered_as_one_catalog(self):
        from pacman_ai.core.providers import default_provider_registry, ProviderRegistry
        from pacman_ai.core.brain import Backend

        registry = default_provider_registry()
        self.assertEqual(registry.names(), ("ollama", "openai_compatible", "openai", "gemini", "anthropic_fast", "anthropic",
                                            "deepseek", "xai", "mistral", "openrouter", "lmstudio", "offline"))   # + core/catalog.py
        built = registry.build(self.make_app().cfg)
        self.assertEqual(tuple(built), registry.names())
        self.assertTrue(all(isinstance(b, Backend) for b in built.values()))
        with self.assertRaises(ValueError):
            registry.register("ollama", lambda cfg, vault: built["ollama"])
        custom = ProviderRegistry()
        custom.register("custom_local", lambda cfg, vault: built["ollama"])
        self.assertEqual(custom.names(), ("custom_local",))

    def test_paid_providers_are_never_eligible_in_auto_mode(self):
        app = self.make_app()

        class Cloud(Scripted):
            kind, name = "cloud", "cloud_test"

        class Local(Scripted):
            kind, name = "local", "local_test"

        cloud, local = Cloud(["cloud"]), Local(["local"])
        app.router.backends = {"cloud_test": cloud, "local_test": local, "offline": app.router.backends["offline"]}
        self.assertNotIn("cloud_test", app.router.arms("hard"))
        app.cfg.set("brain.mode", "cloud")
        self.assertNotIn("cloud_test", app.router.arms("hard"))
        app.cfg.set("brain.allow_paid_calls", True)
        self.assertIn("cloud_test", app.router.arms("hard"))
        self.assertNotIn("cloud_test", app.router.arms("hard", local_only=True))

    def test_paid_cloud_usage_is_counted_under_one_shared_daily_cap(self):
        app = self.make_app()
        class Cloud(Scripted):
            kind, name = "cloud", "cloud_test"
        cloud = Cloud(["cloud"])
        app.router.backends = {"cloud_test": cloud, "offline": app.router.backends["offline"]}
        app.cfg.set("brain.mode", "cloud")
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.max_cloud_calls_per_day", 1)
        self.assertIn("cloud_test", app.router.arms("hard"))
        app.strategy.count_call("cloud:some_other_provider")
        self.assertNotIn("cloud_test", app.router.arms("hard"))



class ProviderFailureMessages(PMCase):
    def test_connection_error_names_the_provider_instead_of_assuming_ollama(self):
        from pacman_ai.core.router import why_no_model
        app = self.make_app()
        app.router.last_errors = ["gemini: connection failed: refused"]
        message = why_no_model(app.router)
        self.assertIn("Gemini", message)
        self.assertNotIn("Ollama", message)

    def test_cloud_mode_without_provider_errors_does_not_blame_local_ollama(self):
        from pacman_ai.core.router import why_no_model
        app = self.make_app()
        app.cfg.set("brain.mode", "cloud")
        app.cfg.set("brain.allow_paid_calls", True)
        app.router.last_errors = []
        message = why_no_model(app.router)
        self.assertIn("cloud AI providers", message)
        self.assertNotIn("Ollama", message)

class OpenAICompatibleProvider(PMCase):
    def backend(self, url="http://127.0.0.1:1234/v1", model="test-model", vault=None):
        from pacman_ai.core.brain import OpenAICompatibleBackend
        app = self.make_app()
        app.cfg.set("brain.openai_compatible_url", url)
        app.cfg.set("brain.openai_compatible_model", model)
        return OpenAICompatibleBackend(app.cfg, vault)

    def test_model_list_health_and_completion_use_normalized_provider_contract(self):
        from pacman_ai.core.brain import OpenAICompatibleBackend

        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"data":[{"id":"test-model"}]}'

        app = self.make_app()
        app.cfg.set("brain.openai_compatible_url", "http://127.0.0.1:1234/v1")
        app.cfg.set("brain.openai_compatible_model", "test-model")
        app.cfg.set("brain.openai_compatible_vision", True)
        backend = OpenAICompatibleBackend(app.cfg)
        with mock.patch("pacman_ai.core.brain.urllib.request.urlopen", return_value=Response()) as opened:
            models = backend.list_models()
            health = backend.health()
        self.assertEqual(models[0]["id"], "test-model")
        self.assertTrue(models[0]["local"])
        self.assertTrue(models[0]["capabilities"]["vision"] and models[0]["capabilities"]["stream"])
        self.assertTrue(health["ok"] and health["model_available"])
        self.assertEqual(opened.call_args.args[0].full_url, "http://127.0.0.1:1234/v1/models")
        with mock.patch("pacman_ai.core.brain._post", return_value={"choices": [{"message": {"content": json.dumps({"final": "ok"})}}]}) as post:
            result = backend.generate([{"role": "user", "content": "hello"}], "system", json_mode=True)
        self.assertIn("ok", result)
        payload = post.call_args.args[1]
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["response_format"], {"type": "json_object"})

    def test_remote_provider_needs_a_key_and_explicit_localhost_is_classified_local(self):
        from pacman_ai.core.brain import OpenAICompatibleBackend
        app = self.make_app()
        app.cfg.set("brain.openai_compatible_url", "https://api.example.com/v1")
        app.cfg.set("brain.openai_compatible_model", "paid-model")
        backend = OpenAICompatibleBackend(app.cfg)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            self.assertEqual(backend.kind, "cloud")
            self.assertFalse(backend.available())
        app.cfg.set("brain.openai_compatible_url", "http://localhost:1234/v1")
        self.assertEqual(backend.kind, "local")
        self.assertTrue(backend.available())

    def test_locked_vault_makes_cloud_providers_unavailable_without_crashing(self):
        from pacman_ai.core.brain import OpenAICompatibleBackend, AnthropicBackend

        class LockedVault:
            def get(self, _name):
                raise RuntimeError("vault is locked")

        app = self.make_app()
        app.cfg.set("brain.openai_compatible_url", "https://api.example.com/v1")
        app.cfg.set("brain.openai_compatible_model", "remote-model")
        app.cfg.set("brain.anthropic_model", "claude-test-model")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": ""}):
            self.assertFalse(OpenAICompatibleBackend(app.cfg, LockedVault()).available())
            self.assertFalse(AnthropicBackend(app.cfg, LockedVault()).available())

    def test_provider_rejects_credentials_embedded_in_endpoint_url(self):
        backend = self.backend("http://user:secret@localhost:1234/v1")
        self.assertFalse(backend.available())

    def test_streaming_forwards_tokens_and_stops_when_cancelled(self):
        from pacman_ai.core.brain import Cancelled

        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def __iter__(self):
                yield b'data: {"choices":[{"delta":{"content":"hello"}}]}\n'
                yield b'data: {"choices":[{"delta":{"content":" world"}}]}\n'
                yield b'data: [DONE]\n'

        class Stream:
            enabled = True
            def __init__(self, cancel=False): self.parts, self.cancel = [], cancel
            def begin_call(self, mode): self.mode = mode
            def token(self, value): self.parts.append(value)
            def cancelled(self): return self.cancel

        backend = self.backend()
        stream = Stream()
        with mock.patch("pacman_ai.core.brain.urllib.request.urlopen", return_value=Response()):
            result = backend.complete([{"role": "user", "content": "hi"}], "system", stream=stream)
        self.assertEqual(result, "hello world")
        self.assertEqual(stream.parts, ["hello", " world"])
        self.assertEqual(stream.mode, "json")
        with mock.patch("pacman_ai.core.brain.urllib.request.urlopen", return_value=Response()):
            with self.assertRaises(Cancelled):
                backend.complete([{"role": "user", "content": "hi"}], "system", stream=Stream(cancel=True))


class AnthropicProviderStreaming(PMCase):
    def test_sse_text_stream_and_cancel_use_the_common_stream_contract(self):
        from pacman_ai.core.brain import AnthropicBackend, Cancelled

        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def __iter__(self):
                yield b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hello"}}\n'
                yield b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":" there"}}\n'
                yield b'data: {"type":"message_stop"}\n'

        class Stream:
            enabled = True
            def __init__(self, cancel=False): self.parts, self.cancel = [], cancel
            def begin_call(self, mode): self.mode = mode
            def token(self, value): self.parts.append(value)
            def cancelled(self): return self.cancel

        app = self.make_app()
        backend = AnthropicBackend(app.cfg, None)
        stream = Stream()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}), \
                mock.patch("pacman_ai.core.brain.urllib.request.urlopen", return_value=Response()):
            result = backend.complete([{"role": "user", "content": "hi"}], "system", stream=stream)
        self.assertEqual(result, "Hello there")
        self.assertEqual(stream.parts, ["Hello", " there"])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}), \
                mock.patch("pacman_ai.core.brain.urllib.request.urlopen", return_value=Response()):
            with self.assertRaises(Cancelled):
                backend.complete([{"role": "user", "content": "hi"}], "system", stream=Stream(cancel=True))


class FirstPartyAIProviders(PMCase):
    def test_openai_and_gemini_have_separate_config_and_auth(self):
        from pacman_ai.core.brain import OpenAIBackend, GeminiBackend
        app = self.make_app()
        app.cfg.set("brain.openai_model", "openai-test-model")
        app.cfg.set("brain.gemini_model", "gemini-test-model")
        openai = OpenAIBackend(app.cfg)
        gemini = GeminiBackend(app.cfg)
        self.assertEqual(openai.base_url, "https://api.openai.com/v1")
        self.assertEqual(gemini.base_url, "https://generativelanguage.googleapis.com/v1beta/openai")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "openai-secret", "GEMINI_API_KEY": "gemini-secret"}):
            self.assertTrue(openai.available())
            self.assertTrue(gemini.available())
            self.assertEqual(openai._headers()["Authorization"], "Bearer openai-secret")
            self.assertEqual(gemini._headers()["Authorization"], "Bearer gemini-secret")
        with mock.patch.object(openai, "list_models", return_value=[]), mock.patch.object(gemini, "list_models", return_value=[]):
            self.assertEqual(openai.model_info()["id"], "openai-test-model")
            self.assertEqual(gemini.model_info()["id"], "gemini-test-model")

    def test_openai_and_gemini_convert_function_calls_to_pakman_tool_protocol(self):
        from pacman_ai.core.brain import OpenAIBackend, GeminiBackend
        app = self.make_app()
        app.cfg.set("brain.openai_model", "openai-test-model")
        app.cfg.set("brain.gemini_model", "gemini-test-model")
        tools = [{"type": "function", "function": {"name": "system__time", "parameters": {"type": "object"}}}]
        reply = {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "system__time", "arguments": "{}"}}
        ]}}]}
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "key", "GEMINI_API_KEY": "key"}), \
                mock.patch("pacman_ai.core.brain._post", return_value=reply) as post:
            for backend in (OpenAIBackend(app.cfg), GeminiBackend(app.cfg)):
                out = json.loads(backend.complete([{"role": "user", "content": "What time is it?"}],
                                                  "system", tools=tools))
                self.assertEqual(out["tool"], "system.time")
                self.assertTrue(backend.last_native)
            self.assertEqual(post.call_args.args[1]["tool_choice"], "auto")
            self.assertEqual(post.call_args.args[1]["tools"], tools)

    def test_openai_streaming_collects_incremental_function_arguments(self):
        from pacman_ai.core.brain import OpenAIBackend
        app = self.make_app()
        app.cfg.set("brain.openai_model", "openai-test-model")
        backend = OpenAIBackend(app.cfg)
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def __iter__(self):
                yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"system__time","arguments":"{"}}]}}]}\n'
                yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"}"}}]}}]}\n'
                yield b'data: [DONE]\n'
        class Stream:
            enabled = True
            def begin_call(self, mode): self.mode = mode
            def token(self, value): pass
            def cancelled(self): return False
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "key"}), \
                mock.patch("pacman_ai.core.brain.urllib.request.urlopen", return_value=Response()):
            out = json.loads(backend.complete([{"role": "user", "content": "time"}], "system",
                                              tools=[{"type": "function"}], stream=Stream()))
        self.assertEqual(out["tool"], "system.time")
        self.assertEqual(out["args"], {})
        self.assertTrue(backend.last_native)

    def test_first_party_cloud_models_stay_out_of_auto_and_local_only_modes(self):
        app = self.make_app()
        app.cfg.set("brain.openai_model", "test-openai")
        app.cfg.set("brain.gemini_model", "test-gemini")
        from pacman_ai.core.brain import OpenAIBackend, GeminiBackend
        app.router.backends["openai"] = OpenAIBackend(app.cfg)
        app.router.backends["gemini"] = GeminiBackend(app.cfg)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "key", "GEMINI_API_KEY": "key"}):
            self.assertNotIn("openai", app.router.arms("hard"))
            self.assertNotIn("gemini", app.router.arms("hard"))
            app.cfg.set("brain.mode", "cloud")
            app.cfg.set("brain.allow_paid_calls", True)
            self.assertIn("openai", app.router.arms("hard"))
            self.assertIn("gemini", app.router.arms("hard"))
            self.assertNotIn("openai", app.router.arms("hard", local_only=True))
            self.assertNotIn("gemini", app.router.arms("hard", local_only=True))
