"""Memory export (blueprint 268/283): every live memory to a readable JSON file the user keeps, secrets redacted, audited."""
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from base import PMCase


class MemoryExport(PMCase):
    def test_export_writes_every_live_memory_redacted(self):
        app = self.make_app()
        app.memory.add("I prefer dark mode", kind="preference")
        app.memory.add("My favourite team is the Leafs", kind="fact")
        app.memory.add("old api key sk-abcdefghijklmnopqrstuvwx for testing", kind="fact")
        out = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, out, True)
        path, n = app.memory.export(out)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(n, data["count"])
        texts = [m["text"] for m in data["memories"]]
        self.assertTrue(any("dark mode" in t for t in texts))
        self.assertFalse(any("sk-abcdefghijklmnopqrstuvwx" in t for t in texts))          # never exported in clear
        # Tags are user-controlled too; they must receive the same secret redaction.
        app.memory.add("harmless note", kind="fact", tags="token=sk-zyxwvutsrqponmlkjihg")
        path, _ = app.memory.export(out)
        exported = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertNotIn("sk-zyxwvutsrqponmlkjihg", json.dumps(exported))
        self.assertFalse(any(p.endswith(".tmp") for p in os.listdir(out)))                # written atomically

    def test_tool_and_phrase_save_to_downloads(self):
        from pacman_ai.core import offline
        from pacman_ai.ext.registry import CallContext
        from base import AlwaysYes
        app = self.make_app()
        app.memory.add("I live in Toronto", kind="fact")
        home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home, True)
        self.assertEqual(offline.intent("export my memories")["tool"], "memory.export")
        from pacman_ai import paths
        # Downloads as WINDOWS has it (known folder, may be in OneDrive) - patching Path.home alone no longer moves it
        with mock.patch("pathlib.Path.home", return_value=Path(home)), \
                mock.patch.object(paths, "known_folder", lambda n: Path(home) / n.capitalize()):
            r = app.registry.call("memory.export", {}, CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        self.assertIn(str(Path(home) / "Downloads"), r.output)
        self.assertEqual(len(list((Path(home) / "Downloads").glob("Pakman memories *.json"))), 1)


class LearningSwitches(PMCase):
    def test_every_learning_switch_on_the_page_saves_and_is_read_by_the_code(self):
        import re as _re
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(), on_quit=lambda: None)
        html = (Path(__file__).resolve().parents[1] / "pacman_ai" / "winapp" / "ui" / "index.html").read_text(encoding="utf-8")
        keys = sorted(set(_re.findall(r'id="s-(learning\.[a-z_]+)"', html)))
        self.assertGreaterEqual(len(keys), 6)
        src = "".join(p.read_text(encoding="utf-8") for p in (Path(__file__).resolve().parents[1] / "pacman_ai").rglob("*.py")
                      if p.name != "config.py")
        for k in keys:
            g.setting({"key": k, "value": False})
            self.assertIs(app.cfg.get(k), False, k)
            self.assertIn(k, src, f"{k} is a switch nobody reads (a fake toggle)")
