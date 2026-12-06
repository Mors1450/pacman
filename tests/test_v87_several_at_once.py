"""'play drake and pull up the weather' does both (it used to search Spotify for 'drake and pull up the weather')."""
from base import AlwaysYes, PMCase
from pacman_ai.core import fastpath, offline


class SeveralAtOnce(PMCase):
    def test_splitting_only_at_new_commands(self):
        self.assertEqual(fastpath.split("play drake and pull up the weather"), ["play drake", "pull up the weather"])
        self.assertEqual(fastpath.split("open discord, open chrome and turn the volume up"), ["open discord", "open chrome", "turn the volume up"])
        for one in ("pull up a photo of salt and pepper", "play rock and roll", "search for cats and dogs", "remind me to buy eggs and milk in 10 minutes"):
            self.assertEqual(len(fastpath.split(one)), 1, one)

    def test_each_part_runs_in_order_without_the_model(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)                 # on in the real app (config default); tests turn it on explicitly
        ran = []
        real = app.registry.call

        def spy(tool, args, ctx=None):
            ran.append((tool, dict(args)))
            if tool in ("system.time", "system.volume"):
                return real(tool, args, ctx) if tool == "system.time" else type("R", (), {"ok": True, "output": "Volume up.", "untrusted": False})()
            return type("R", (), {"ok": True, "output": f"did {tool}", "untrusted": False})()
        app.registry.call = spy
        app.router.backends["ollama"].complete = lambda *a, **k: (_ for _ in ()).throw(AssertionError("the model was asked"))
        r = app.ask("what time is it and turn the volume up", approver=AlwaysYes())
        self.assertEqual([t for t, _ in ran], ["system.time", "system.volume"])
        self.assertIn("Volume up.", r.answer)
        self.assertEqual(len(r.steps), 2)

    def test_the_mangled_single_command_is_never_run(self):
        p = fastpath.plan_many("play drake and pull up the weather", offline.intent)
        self.assertEqual([x["tool"] for x in p], ["service.go", "weather.get"])
        self.assertEqual(p[0]["args"]["query"], "drake")
        self.assertEqual(fastpath.plan_many("play drake and write me an essay about dogs", offline.intent), None)   # part needs thought -> model
