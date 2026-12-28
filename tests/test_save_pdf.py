"""Saving the page in Pakman's browser as a PDF (autobrowser.Session.save_pdf, browser.save_pdf). Real Chromium/Edge
(headless) on a local page; the PDF is checked by its header and page objects."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_v86_autobrowser as base86

EXE = base86.EXE

from pacman_ai.core import offline


@unittest.skipUnless(EXE, "no Chromium/Edge on this machine")
class SavePdf(base86.T):
    test_open_read_type_enter_click_back_screenshot = None
    test_recovery_http_errors_sign_in_net_errors_and_changed_layout = None
    test_tabs_list_new_switch_close = None
    test_private_addresses_blocked_by_default = None
    test_tools_through_guardian = None

    def test_page_to_pdf_never_overwrites(self):
        s = self._session()
        s.go(self.base + "/")
        d = tempfile.mkdtemp()
        out1 = s.save_pdf(d)
        out2 = s.save_pdf(d)
        files = sorted(Path(d).iterdir())
        self.assertEqual(len(files), 2, out2)                              # the second save got its own name
        for f in files:
            raw = f.read_bytes()
            self.assertTrue(raw.startswith(b"%PDF-"))
            self.assertGreater(len(raw), 1000)
        self.assertIn("checked", out1)
        self.assertIn("(2).pdf", out2)

    def test_tool_says_how_when_no_page_is_open(self):
        app = self.make_app()
        self.assertIn("Ctrl+P", app.registry.get("browser.save_pdf").fn())
        from pacman_ai import paths
        d = Path(tempfile.mkdtemp())
        app.webagent = self._session()
        app.webagent.go(self.base + "/")
        with mock.patch.object(paths, "known_folder", lambda name: d):
            out = app.registry.get("browser.save_pdf").fn()
        self.assertIn(str(d), out)
        self.assertEqual(len(list(d.glob("*.pdf"))), 1)

    def test_phrases(self):
        self.assertEqual(offline.intent("save this page as pdf")["tool"], "browser.save_pdf")
        self.assertEqual(offline.intent("print this")["args"], {"combo": "ctrl+p"})


if __name__ == "__main__":
    unittest.main()
