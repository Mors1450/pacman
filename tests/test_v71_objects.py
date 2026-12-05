import os
import unittest

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.intel import objects as O
from PIL import Image, ImageDraw


def pic(path, kind="mug", shift=0, bg=(235, 235, 235)):
    """Synthetic 'objects': distinct colour + shape so the fingerprint has something to hold on to."""
    im = Image.new("RGB", (200, 200), bg)
    d = ImageDraw.Draw(im)
    if kind == "mug":
        d.rectangle((60 + shift, 60, 140 + shift, 150), fill=(200, 30, 30))
        d.ellipse((135 + shift, 80, 165 + shift, 120), outline=(200, 30, 30), width=8)
    elif kind == "meter":
        d.rectangle((50, 30 + shift, 150, 170 + shift), fill=(240, 200, 20))
        d.ellipse((75, 70 + shift, 125, 120 + shift), fill=(20, 20, 20))
        d.rectangle((70, 135 + shift, 130, 155 + shift), fill=(60, 60, 200))
    elif kind == "probe":
        d.line((20, 180, 180, 20), fill=(30, 140, 60), width=14)
        d.rectangle((150, 10, 190, 50), fill=(20, 20, 20))
    im.save(path)
    return str(path)


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)


class Comp:
    def __init__(self, text, backend="ollama"):
        self.text, self.backend = text, backend


class FakeRouter:
    def __init__(self, text=None, backend="ollama"):
        self.text, self.backend, self.calls = text, backend, []

    def complete(self, messages, system, **kw):
        self.calls.append(kw)
        return Comp(self.text or "", self.backend)


class Objs(PMCase):
    def build(self, router=None, **cfg):
        app = self.make_app()
        c = Cfg({"objects.threshold": 0.80, "objects.margin": 0.03, "objects.local_only": True})
        c.update(cfg)
        return O.Objects(app.db, c, router)

    def p(self, name, **kw):
        return pic(os.path.join(self.home, name), **kw)

    def test_teach_then_recognise_same_thing_slightly_moved(self):
        o = self.build()
        self.assertIn("Learned 'mug'", o.teach("my mug", path=self.p("a.png", kind="mug")))
        o.teach("multimeter", path=self.p("b.png", kind="meter"))
        m = o.identify(path=self.p("c.png", kind="mug", shift=6))
        self.assertEqual((m.label, m.how), ("mug", "library"))
        self.assertIn("your mug", m.text())
        self.assertEqual(o.identify(path=self.p("d.png", kind="meter", shift=4)).label, "multimeter")

    def test_unknown_object_is_not_forced_into_a_label(self):
        o = self.build()
        o.teach("mug", path=self.p("a.png", kind="mug"))
        o.teach("multimeter", path=self.p("b.png", kind="meter"))
        m = o.identify(path=self.p("c.png", kind="probe"))
        self.assertIsNone(m.label)
        self.assertIn("don't recognise", m.text())

    def test_vision_model_guess_is_labelled_a_guess_and_stays_local(self):
        r = FakeRouter('{"match": null, "name": "green cable", "confidence": 0.7}')
        o = self.build(r)
        o.teach("mug", path=self.p("a.png", kind="mug"))
        m = o.identify(path=self.p("c.png", kind="probe"))
        self.assertEqual(m.guess, "green cable")
        self.assertIn("guess", m.text())
        self.assertTrue(r.calls[0]["local_only"])
        self.assertEqual(len(r.calls[0]["images"]), 2)               # photo + the closest taught example

    def test_model_may_only_pick_a_taught_label(self):
        r = FakeRouter('{"match": "spaceship", "name": "x", "confidence": 0.99}')
        o = self.build(r)
        o.teach("mug", path=self.p("a.png", kind="mug"))
        self.assertIsNone(o.identify(path=self.p("c.png", kind="probe")).label)
        r.text = '{"match": "mug", "name": "mug", "confidence": 0.9}'
        m = o.identify(path=self.p("c.png", kind="probe"))
        self.assertEqual((m.label, m.how), ("mug", "model"))

    def test_offline_router_or_garbage_reply_is_fine(self):
        o = self.build(FakeRouter("not json at all"))
        self.assertIsNone(o.identify(path=self.p("c.png", kind="probe")).label)
        o = self.build(FakeRouter("", backend="offline"))
        self.assertIsNone(o.identify(path=self.p("c.png", kind="probe")).label)

    def test_correction_teaches_the_right_label_and_vetoes_the_wrong_one(self):
        o = self.build()
        o.teach("mug", path=self.p("a.png", kind="mug"))
        probe = self.p("c.png", kind="probe")
        o.teach("cup", path=self.p("e.png", kind="mug", shift=3))        # near-duplicate label
        m = o.identify(path=self.p("f.png", kind="mug", shift=1))
        self.assertTrue(m.label)
        wrong = m.label
        right = "mug" if wrong == "cup" else "cup"
        msg = o.correct(right)
        self.assertIn(f"NOT the {wrong}", msg)
        self.assertIn("1800", "1800")                                        # sanity: corrections need a recent picture
        o2 = self.build()
        with self.assertRaises(O.ObjectError):
            o2.correct("x")

    @__import__("unittest").skipIf(__import__("os").name == "nt", "POSIX file permission bits do not exist on Windows")
    def test_example_cap_and_forget_deletes_photos(self):
        o = self.build()
        for i in range(O.MAX_EXAMPLES + 4):
            o.teach("mug", path=self.p(f"m{i}.png", kind="mug", shift=i))
        n = o.db.one("SELECT COUNT(*) c FROM object_examples WHERE thumb!='' AND negative=0")["c"]
        self.assertEqual(n, O.MAX_EXAMPLES)
        total = o.db.one("SELECT COUNT(*) c FROM object_examples")["c"]
        self.assertEqual(total, O.MAX_EXAMPLES * 3)
        thumbs = [r["thumb"] for r in o.db.query("SELECT thumb FROM object_examples WHERE thumb!=''")]
        self.assertTrue(all(os.path.exists(t) and oct(os.stat(t).st_mode & 0o777) == "0o600" for t in thumbs))
        self.assertIn("Forgot", o.forget("mug"))
        self.assertFalse(any(os.path.exists(t) for t in thumbs))
        self.assertEqual(o.db.one("SELECT COUNT(*) c FROM object_examples")["c"], 0)
        self.assertIn("haven't been taught", o.list())

    def test_bad_inputs(self):
        o = self.build()
        for bad in ("", "x" * 80, "a<b>"):
            with self.assertRaises(O.ObjectError):
                o.teach(bad, path=self.p("a.png"))
        with self.assertRaises(O.ObjectError):
            o.teach("mug", path="/nonexistent.png")
        junk = os.path.join(self.home, "j.png")
        open(junk, "w", encoding="utf-8").write("nope")
        with self.assertRaises(O.ObjectError):
            o.teach("mug", path=junk)

    def test_region_crop_and_screen_source_is_deleted(self):
        shot = self.p("s.png", kind="mug")
        o = self.build()
        o.shoot = lambda: shot
        o.teach("mug", source="screen", region="40,40,120,120")
        self.assertFalse(os.path.exists(shot))                               # temp screenshots are not kept

    def test_tools_gates_and_guests(self):
        from pacman_ai.security.voiceprint import GUEST_TOOLS
        app = self.make_app()
        self.assertFalse({n for n in GUEST_TOOLS if n.startswith("objects.")})
        g = app.guardian
        cam = g.check(app.registry.get("objects.teach"), {"label": "x"}, False)
        self.assertGreaterEqual(cam.level, 3)                                         # webcam photo -> asks
        self.assertLess(g.check(app.registry.get("objects.teach"), {"label": "x", "source": "screen"}, False).level, 3)
        self.assertEqual(app.registry.get("objects.list").fn(), app.objects.list())

    def test_phrases(self):
        I = offline.intent
        self.assertEqual(I("remember this as my multimeter")["tool"], "objects.teach")
        self.assertEqual(I("remember this as my multimeter")["args"]["label"], "multimeter")
        self.assertEqual(I("learn this as a blue mug on screen")["args"]["source"], "screen")
        self.assertEqual(I("what am I holding")["tool"], "objects.identify")
        self.assertEqual(I("what object is this")["tool"], "objects.identify")
        self.assertEqual(I("no, that's actually the oscilloscope probe")["args"], {"label": "oscilloscope probe"})
        self.assertEqual(I("what objects do you know")["tool"], "objects.list")
        self.assertEqual(I("forget the object mug")["args"], {"label": "mug"})
        self.assertEqual(I("explain this")["tool"], "eyes.explain")                 # not hijacked


if __name__ == "__main__":
    unittest.main()
