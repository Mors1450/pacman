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
        with mock.patch("pathlib.Path.home", return_value=Path(home)):
            r = app.registry.call("memory.export", {}, CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        self.assertIn(str(Path(home) / "Downloads"), r.output)
        self.assertEqual(len(list((Path(home) / "Downloads").glob("Pakman memories *.json"))), 1)
