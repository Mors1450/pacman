"""Model-independent brain: catalog providers (DeepSeek, xAI Grok, Mistral, OpenRouter, LM Studio), per-task routes with a
model choice, hybrid mode, fallback that keeps the conversation, cost ledger + daily budget, privacy for cloud calls, and
the Test button. The providers' HTTP API is faked here (labelled mock): no keys or network in tests."""
from unittest import mock

from base import PMCase
from pacman_ai.core import brain as B


class FakeVault:
    def __init__(self, **keys):
        self.keys = keys

    def get(self, name):
        return self.keys.get(name)


def fake_api(replies, sent):
    """Mock of the providers' /chat/completions: records what was sent, answers with an OpenAI-format reply + usage."""
    def post(url, payload, headers, timeout):
        sent.append({"url": url, "payload": payload, "auth": headers.get("Authorization", "")})
        r = replies.pop(0) if replies else "OK"
        if isinstance(r, Exception):
            raise r
        return {"choices": [{"message": {"content": r}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}
    return post


class Catalog(PMCase):
    def app_with(self, **keys):
        app = self.make_app()
        from pacman_ai.core.providers import default_provider_registry
        from pacman_ai.core.router import ModelRouter
        app.router.backends = default_provider_registry().build(app.cfg, FakeVault(**keys))
        app.router.backends["ollama"].available = lambda: False          # no local model in these tests
        return app

    def test_new_providers_are_real_adapters_with_their_own_keys_and_urls(self):
        app = self.app_with(deepseek_api_key="sk-ds", xai_api_key="xai-k", mistral_api_key="ms-k")
        bs = app.router.backends
        self.assertEqual(bs["deepseek"].base_url, "https://api.deepseek.com")
        self.assertEqual(bs["xai"].base_url, "https://api.x.ai/v1")
        self.assertEqual(bs["mistral"].base_url, "https://api.mistral.ai/v1")
        self.assertEqual(bs["deepseek"].kind, "cloud")
        self.assertEqual(bs["lmstudio"].kind, "local")
        self.assertTrue(bs["deepseek"].available())
        self.assertFalse(bs["openrouter"].available())                    # no key, no model chosen
        app.cfg.set("brain.providers", {"xai": {"enabled": False}})
        self.assertFalse(bs["xai"].available())                           # switched off on the Providers page
        sent = []
        with mock.patch.object(B, "_post", fake_api(["hi"], sent)):
            self.assertEqual(bs["deepseek"].complete([{"role": "user", "content": "x"}], "sys"), "hi")
        self.assertEqual(sent[0]["url"], "https://api.deepseek.com/chat/completions")
        self.assertEqual(sent[0]["payload"]["model"], "deepseek-v4-flash")
        self.assertEqual(sent[0]["auth"], "Bearer sk-ds")                 # its own key, only to its own URL

    def test_cloud_is_never_used_without_opt_in(self):
        app = self.app_with(deepseek_api_key="sk-ds")
        for mode in ("auto", "local", "hybrid", "cloud"):
            app.cfg.set("brain.mode", mode)
            self.assertNotIn("deepseek", app.router.arms("hard", domain="code"), mode)
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.mode", "auto")
        self.assertNotIn("deepseek", app.router.arms("hard"))           # auto = local models only
        app.cfg.set("brain.mode", "hybrid")
        self.assertNotIn("deepseek", app.router.arms("simple"))         # hybrid: simple stays local
        self.assertIn("deepseek", app.router.arms("hard", domain="code"))

    def test_route_with_model_choice_and_fallback_keeping_the_conversation(self):
        app = self.app_with(deepseek_api_key="sk-ds", mistral_api_key="ms-k")
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.mode", "cloud")
        app.cfg.set("brain.routes", {"code": "deepseek:deepseek-v4-pro"})
        convo = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "write a python function"}]
        sent = []
        with mock.patch.object(B, "_post", fake_api([B.BackendError("HTTP 503: busy"), "def f(): pass"], sent)):
            comp = app.router.complete(convo, "sys", hint="hard", profile=app.router.profile("write a python function to parse csv"))
        self.assertEqual(sent[0]["payload"]["model"], "deepseek-v4-pro")  # the route's model was used first
        self.assertEqual(comp.text, "def f(): pass")
        self.assertNotEqual(comp.backend, "deepseek")                     # fell back to another eligible provider...
        self.assertEqual([m["content"] for m in sent[1]["payload"]["messages"][1:]], ["earlier", "ok", "write a python function"])  # ...with the whole conversation
        self.assertEqual(app.router.backends["deepseek"].override_model, "")   # the route's model doesn't stick

    def test_each_agent_can_have_its_own_provider_and_model(self):
        """brain.agent_routes: work tagged for the Software Engineer goes to its chosen provider+model, other work follows task
        routing, and a choice that the privacy/mode rules don't allow is skipped (never forced)."""
        from pacman_ai.core.usage import attributed
        app = self.app_with(deepseek_api_key="sk-ds", mistral_api_key="ms-k")
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.mode", "cloud")
        app.cfg.set("brain.routes", {"code": "deepseek:deepseek-v4-pro"})
        app.cfg.set("brain.agent_routes", {"software_engineer": "mistral:codestral-latest"})
        convo = [{"role": "user", "content": "write a python function"}]
        prof = app.router.profile("write a python function to parse csv")
        sent = []
        with mock.patch.object(B, "_post", fake_api(["a", "b"], sent)):
            with attributed("software_engineer|m1"):
                c1 = app.router.complete(convo, "sys", hint="hard", profile=prof)
            c2 = app.router.complete(convo, "sys", hint="hard", profile=prof)
        self.assertEqual((c1.backend, sent[0]["payload"]["model"]), ("mistral", "codestral-latest"))
        self.assertEqual((c2.backend, sent[1]["payload"]["model"]), ("deepseek", "deepseek-v4-pro"))
        app.cfg.set("brain.mode", "local")                                  # cloud not allowed now: the agent route is ignored
        with attributed("software_engineer|m1"):
            self.assertEqual(app.router.route_for("code", app.router.arms("hard", domain="code")), ("", ""))

    def test_agent_route_setting_from_the_ai_page(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self.app_with(deepseek_api_key="sk-ds")
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        view = g.ai_providers_view()
        self.assertIn(["software_engineer", "Software Engineer"], view["agents"])
        self.assertTrue(g.ai_providers_action({"action": "agent_route", "agent": "research_agent", "value": "deepseek"})["ok"])
        self.assertEqual(app.cfg.get("brain.agent_routes"), {"research_agent": "deepseek"})
        with self.assertRaises(ValueError):
            g.ai_providers_action({"action": "agent_route", "agent": "nobody", "value": "deepseek"})
        with self.assertRaises(ValueError):
            g.ai_providers_action({"action": "agent_route", "agent": "research_agent", "value": "madeup:x"})
        g.ai_providers_action({"action": "agent_route", "agent": "research_agent", "value": ""})
        self.assertEqual(app.cfg.get("brain.agent_routes"), {})

    def test_costs_are_recorded_and_the_daily_budget_stops_cloud(self):
        app = self.app_with(deepseek_api_key="sk-ds")
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.mode", "cloud")
        app.cfg.set("brain.cloud_budget_usd_day", 0.0002)            # one call costs $0.00028
        with mock.patch.object(B, "_post", fake_api(["a"], [])):
            app.router.complete([{"role": "user", "content": "hi"}], "sys", hint="normal")
        row = app.usage.today()[0]
        self.assertEqual((row["provider"], row["tin"], row["tout"]), ("deepseek", 1000, 500))   # the provider's own token counts
        self.assertAlmostEqual(row["cost"], (1000 * 0.14 + 500 * 0.28) / 1e6)
        self.assertTrue(app.usage.over_budget())
        self.assertEqual(app.router.arms("normal"), [])                   # budget reached: no more cloud today
        app.cfg.set("brain.cloud_budget_usd_day", 0)                       # 0 = no limit
        self.assertIn("deepseek", app.router.arms("normal"))

    def test_cloud_calls_do_not_carry_memories_or_pc_details(self):
        app = self.app_with(deepseek_api_key="sk-ds")
        app.cfg.set("brain.allow_paid_calls", True)
        app.cfg.set("brain.mode", "cloud")
        app.memory.add("The user's bank is Northpine Credit Union", "fact", "", 3)
        system, msgs = app.context.build("what is my bank", [])
        self.assertIn("Northpine", system)                                 # the local prompt has it
        sent = []
        with mock.patch.object(B, "_post", fake_api(["I don't know"], sent)):
            app.router.complete(msgs, system, hint="normal")
        cloud_sys = sent[0]["payload"]["messages"][0]["content"]
        self.assertNotIn("Northpine", cloud_sys)
        self.assertNotIn("RELEVANT MEMORIES", cloud_sys)
        self.assertGreaterEqual(app.router.last_privacy, 1)
        app.cfg.set("brain.cloud_share_context", True)                     # your explicit choice
        with mock.patch.object(B, "_post", fake_api(["Northpine"], sent)):
            app.router.complete(msgs, system, hint="normal")
        self.assertIn("Northpine", sent[1]["payload"]["messages"][0]["content"])

    def test_test_button_is_a_real_tiny_request(self):
        app = self.app_with(xai_api_key="xai-k")
        sent = []
        with mock.patch.object(B, "_post", fake_api(["OK"], sent)):
            r = app.router.test_provider("xai", "grok-4-1-fast-reasoning")
        self.assertTrue(r["ok"], r)
        self.assertEqual(sent[0]["payload"]["model"], "grok-4-1-fast-reasoning")
        self.assertEqual(sent[0]["payload"]["max_tokens"], 8)
        self.assertIn("add its API key", app.router.test_provider("mistral")["error"])
        with mock.patch.object(B, "_post", fake_api([B.BackendError("HTTP 401: bad key")], [])):
            self.assertIn("401", app.router.test_provider("xai")["error"])

    def test_prices_and_user_overrides(self):
        from pacman_ai.core import catalog
        app = self.make_app()
        self.assertEqual(catalog.price(app.cfg, "mistral", "mistral-large-latest"), (0.5, 1.5))
        self.assertIsNone(catalog.price(app.cfg, "openrouter", "some/model"))
        app.cfg.set("brain.prices", {"openrouter:some/model": [1, 2]})
        self.assertEqual(catalog.price(app.cfg, "openrouter", "some/model"), (1.0, 2.0))

    def test_failure_message_names_the_provider(self):
        from pacman_ai.core.router import why_no_model
        r = type("R", (), {"last_errors": ["deepseek: connection failed: refused"], "cfg": self.make_app().cfg})()
        self.assertIn("DeepSeek", why_no_model(r))
