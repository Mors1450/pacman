"""Presentations (blueprint 378): stdlib .pptx writer read back by our reader, python-pptx (if installed) and LibreOffice
(if installed); outline parsing; AI drafts from a scripted model (labelled MOCK) with timing and quality checks."""
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

from pacman_ai.computer import pptxwriter_min as W
from pacman_ai.core import offline
from pacman_ai.intel import slides as S

DECK = [{"title": "Why Pakman", "bullets": ["Runs your PC for you", "  Asks before risky steps", "Private & local <ok>"],
         "notes": "Open with the problem.\nThen show the demo."},
        {"title": "Plan", "bullets": ["Voice first", "Desktop next"], "notes": "Keep this short."},
        {"title": "", "bullets": [], "notes": ""}]


class Writer(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_round_trip(self):
        p = W.write(self.dir / "d.pptx", DECK, title="Deck")
        self.assertEqual(W.verify(p, DECK), [])
        got = W.read_back(p)
        self.assertEqual([g["title"] for g in got], ["Why Pakman", "Plan", "Slide 3"])
        self.assertEqual(got[0]["bullets"], ["Runs your PC for you", "Asks before risky steps", "Private & local <ok>"])
        self.assertEqual(got[0]["notes"], "Open with the problem.\nThen show the demo.")
        with zipfile.ZipFile(p) as z:
            self.assertIsNone(z.testzip())
            self.assertIn('lvl="1"', z.read("ppt/slides/slide1.xml").decode())       # the sub-bullet is a real level 2
            self.assertIn('<p:ph type="title"/>', z.read("ppt/slides/slide1.xml").decode())
        self.assertFalse((self.dir / "d.pptx.tmp").exists())

    def test_verify_catches_differences(self):
        p = W.write(self.dir / "d.pptx", DECK)
        other = [dict(DECK[0], notes="something else")] + DECK[1:]
        self.assertEqual(W.verify(p, other), ["slide 1 speaker notes differ"])
        self.assertIn("3 slides in the file, expected 2", W.verify(p, DECK[:2])[0])
        (self.dir / "bad.pptx").write_bytes(b"nope")
        self.assertIn("can't be read back", W.verify(self.dir / "bad.pptx", DECK)[0])
        with self.assertRaises(ValueError):
            W.write(self.dir / "e.pptx", [])

    def test_hostile_text_stays_text(self):
        evil = [{"title": "</a:t><script>", "bullets": ["\x00\x07bell & <b>bold</b>"], "notes": "]]> \"quotes\""}]
        p = W.write(self.dir / "x.pptx", evil)
        got = W.read_back(p)
        self.assertEqual(got[0]["title"], "</a:t><script>")
        self.assertEqual(got[0]["bullets"], ["bell & <b>bold</b>"])                    # control characters dropped

    def test_python_pptx_reads_it(self):
        try:
            import pptx
        except ImportError:
            self.skipTest("python-pptx isn't installed")
        pr = pptx.Presentation(str(W.write(self.dir / "d.pptx", DECK)))
        self.assertEqual(len(pr.slides), 3)
        s0 = pr.slides[0]
        self.assertEqual(s0.shapes.title.text, "Why Pakman")
        self.assertEqual(s0.notes_slide.notes_text_frame.text, "Open with the problem.\nThen show the demo.")
        self.assertEqual(pr.slide_width, 12192000)

    def test_libreoffice_opens_it(self):
        soffice = shutil.which("soffice") or shutil.which("soffice.exe")
        if not soffice:
            self.skipTest("LibreOffice isn't installed")
        p = W.write(self.dir / "d.pptx", DECK)
        r = subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(self.dir), str(p)],
                           capture_output=True, text=True, timeout=180)
        pdf = self.dir / "d.pdf"
        self.assertTrue(pdf.is_file() and pdf.stat().st_size > 1000, r.stdout + r.stderr)


class Outline(unittest.TestCase):
    def test_parse(self):
        text = ("Pakman pitch\n# Problem\n- PCs are fiddly\n  - too many settings\nNotes: Tell the printer story.\n"
                "> Pause here.\n# Solution\n* One assistant\nSlide 3: Ask\n- Try it today\n")
        title, slides = S.from_outline(text)
        self.assertEqual(title, "Pakman pitch")
        self.assertEqual([s["title"] for s in slides], ["Problem", "Solution", "Ask"])
        self.assertEqual(slides[0]["bullets"], ["PCs are fiddly", "  too many settings"])
        self.assertEqual(slides[0]["notes"], "Tell the printer story.\nPause here.")

    def test_make_verifies_and_never_overwrites(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        out = S.make_from_outline("# A\n- one\n# B\n- two\nNotes: " + "word " * 260, folder=d)
        self.assertIn("2 slides with speaker notes, checked by reading the file back", out)
        self.assertIn("about 2 min to say", out)
        self.assertTrue((d / "A.pptx").is_file() and (d / "A.md").is_file())
        S.make_from_outline("# A\n- again", folder=d)
        self.assertTrue((d / "A (2).pptx").is_file())                                  # the first one is untouched
        self.assertEqual(W.read_back(d / "A.pptx")[1]["title"], "B")
        self.assertIn("no slides", S.make_from_outline("", folder=d))


class Router:                                          # MOCK model
    def __init__(self, reply, backend="ollama"):
        self.reply, self.backend, self.asks = reply, backend, []

    def complete(self, messages, system, **kw):
        self.asks.append(messages[-1]["content"])
        return types.SimpleNamespace(text=self.reply, backend=self.backend)


class Drafts(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_draft_checked_for_time_and_quality(self):
        reply = json.dumps({"title": "Recycling", "slides": [
            {"title": "Recycling", "bullets": ["Why it matters"], "notes": "Hello class. " * 40},
            {"title": "Facts", "bullets": ["a", "b", "c", "d", "e", "f", "g"], "notes": "About 75% of waste [check] can be recycled."},
            {"title": "Thanks", "bullets": ["Questions?"], "notes": "Thank you."}]})
        r = Router(reply)
        out = S.make_draft(r, "recycling", 5, "science class", folder=self.dir)
        self.assertIn("Made 'Recycling': 3 slides", out)
        self.assertIn("slide 2 has 7 bullets", out)
        self.assertIn("slide 2 has facts marked [check]", out)
        self.assertIn("short of 5 min", out)
        self.assertIn("check the facts", out)
        self.assertIn("Talk length: 5 minutes", r.asks[0])
        self.assertIn("about 650 words", r.asks[0])
        self.assertTrue((self.dir / "Recycling.pptx").is_file())

    def test_no_model_or_bad_reply(self):
        self.assertIn("no AI model is available", S.make_draft(Router("{}", backend="offline"), "x", folder=self.dir))
        self.assertIn("didn't return a usable draft", S.make_draft(Router("sorry!"), "x", folder=self.dir))
        self.assertIn("what is the presentation about", S.make_draft(Router("{}"), "", folder=self.dir))
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_routing(self):
        r = offline.intent("make a 5 minute presentation about recycling for my science class")
        self.assertEqual((r["tool"], r["args"]), ("slides.draft", {"topic": "recycling", "minutes": "5", "audience": "science class"}))
        r = offline.intent("make slides about our Q3 results for the board, 15 minutes")
        self.assertEqual(r["args"], {"topic": "our Q3 results", "minutes": "15", "audience": "board"})
        self.assertEqual(offline.intent("turn on presentation mode")["tool"], "scene.start")


if __name__ == "__main__":
    unittest.main()
