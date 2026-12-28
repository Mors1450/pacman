"""Adding a slide to an EXISTING PowerPoint deck (computer/officeedit.add_slide): the deck's own layout, placed at the
end or after a given slide, read back. Decks are real .pptx files from Pakman's writer and (when installed) python-pptx's
default template; python-pptx then reads the result independently - it writes nothing that is tested."""
import unittest
from pathlib import Path

from base import PMCase

from pacman_ai.computer import officeedit as E, pptxwriter_min
from pacman_ai.core import offline

try:
    import pptx
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


class AddSlide(PMCase):
    def own_deck(self):
        p = Path(self.home) / "talk.pptx"
        pptxwriter_min.write(str(p), [{"title": "Intro", "bullets": ["hello"]}, {"title": "End", "bullets": ["bye"]}])
        return p

    def test_end_and_middle_of_a_pakman_deck(self):
        p = self.own_deck()
        out = E.add_slide(str(p), "Budget", "Rent 900; Food 300")
        self.assertIn("Added slide 3 'Budget' with 2 bullet(s)", out)
        self.assertIn("Added slide 2 'Thanks'", E.add_slide(str(p), "Thanks", [], after=1))
        self.assertEqual(E.slide_titles(str(p)), ["Intro", "Thanks", "End", "Budget"])
        back = {s["title"]: s["bullets"] for s in pptxwriter_min.read_back(str(p))}
        self.assertEqual(back["Budget"], ["Rent 900", "Food 300"])
        if HAVE:
            deck = pptx.Presentation(str(p))
            self.assertEqual([s.shapes.title.text for s in deck.slides], ["Intro", "Thanks", "End", "Budget"])

    @unittest.skipUnless(HAVE, "python-pptx")
    def test_a_powerpoint_template_deck_keeps_its_layouts(self):
        p = Path(self.home) / "real.pptx"
        d = pptx.Presentation()
        d.slides.add_slide(d.slide_layouts[0]).shapes.title.text = "Cover"
        d.slides.add_slide(d.slide_layouts[1]).shapes.title.text = "Agenda"
        d.save(str(p))
        E.add_slide(str(p), "Next steps", ["ship it", "test it"])
        E.add_slide(str(p), "First", "x", after=0)
        deck = pptx.Presentation(str(p))
        got = [(s.slide_layout.name, s.shapes.title.text) for s in deck.slides]
        self.assertEqual(got, [("Title and Content", "First"), ("Title Slide", "Cover"), ("Title and Content", "Agenda"),
                               ("Title and Content", "Next steps")])
        body = [sh for sh in deck.slides[3].placeholders if sh.placeholder_format.idx == 1][0]
        self.assertEqual([para.text for para in body.text_frame.paragraphs], ["ship it", "test it"])

    def test_refusals_and_backup(self):
        p = self.own_deck()
        with self.assertRaises(E.OfficeEditError):
            E.add_slide(str(p), "  ")
        with self.assertRaises(E.OfficeEditError):
            E.add_slide(str(Path(self.home) / "nope.pptx"), "x")
        out = E.add_slide(str(p), "Kept", "")
        backup = out.rsplit("Backup: ", 1)[1].strip()
        self.assertEqual(E.slide_titles(backup), ["Intro", "End"])                # the backup is the deck before the change

    def test_phrases_and_tools(self):
        self.assertEqual(offline.intent("add a slide to talk.pptx called Budget with Rent 900; Food 300"),
                         {"tool": "slides.add", "args": {"path": "talk.pptx", "title": "Budget", "bullets": "Rent 900; Food 300"}})
        self.assertEqual(offline.intent("add a slide to my talk.pptx after slide 2 titled Thanks")["args"]["after"], "2")
        self.assertEqual(offline.intent("what are the slides in talk.pptx")["tool"], "slides.list")
        app = self.make_app()
        self.assertEqual(app.registry.get("slides.add").risk, 2)
        p = self.own_deck()
        self.assertIn("1. Intro", app.registry.get("slides.list").fn(path=str(p)))
        self.assertIn("Added slide 2", app.registry.get("slides.add").fn(path=str(p), title="Mid", after="1"))


if __name__ == "__main__":
    unittest.main()
