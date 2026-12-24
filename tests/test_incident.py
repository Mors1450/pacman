"""'I think I've been hacked' (blueprint 428): real read-only checks through the real registry, an evidence file whose SHA-256
is in the audit log, and the first steps. Nothing is changed."""
import hashlib
import json
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.security import incident


class Incident(PMCase):
    def test_report_evidence_hash_and_steps(self):
        app = self.make_app()
        folder = Path(self.home) / "Security"
        with mock.patch.object(app.registry.get("security.scan"), "fn", lambda: "Defender: on\nFirewall: on"), \
             mock.patch.object(app.registry.get("security.network"), "fn", lambda: (_ for _ in ()).throw(OSError("netstat missing"))):
            out = incident.run(app.registry, folder, app.audit)            # two checks replaced: one labelled stand-in, one failing
        files = list(folder.glob("Incident report *.txt"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        self.assertIn("== PC security audit ==\nDefender: on", text)
        self.assertIn("== Network services and connections ==\n(this check failed: OSError: netstat missing)", text)
        self.assertIn("Nothing was changed", text)
        digest = hashlib.sha256(files[0].read_bytes()).hexdigest()
        self.assertIn(digest[:16], out)
        failed = [ln for ln in out.splitlines() if ln.startswith("These checks failed")]
        self.assertIn("Network services and connections", failed[0])
        self.assertIn("Microsoft Defender Offline scan", out)
        entry = next(e for e in reversed(app.audit.tail(20)) if "incident_report" in json.dumps(e))
        self.assertIn(digest, json.dumps(entry))                          # the evidence hash is in the tamper-evident audit log

    def test_phrases(self):
        for q in ("i think i've been hacked", "my pc has been hacked", "is my computer hacked", "someone is in my computer",
                  "check if i have been hacked"):
            self.assertEqual(offline.intent(q), {"tool": "security.incident", "args": {}}, q)
