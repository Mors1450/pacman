"""Everyday file work by NAME, the way people say it: 'rename hello.txt to greeting.txt', 'move it to documents', 'make a
text file called x saying y'. A bare name is found in the usual folders (exactly one match, or Pakman asks); moves,
copies and renames are checked on disk afterwards and never overwrite by surprise. Real files in an isolated home.
On Windows the whole chain also runs through app.ask with no AI model, ending with the file open in Notepad."""
import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.computer import filesystem as F


class YouSayYes:
    """Stands in for you pressing Approve: renames and moves are risk 2, which asks under the default 'balanced' autonomy."""
    def __init__(self):
        self.asked = []

    def request(self, req):
        self.asked.append(req.tool)
        return True


class Home(PMCase):
    def setUp(self):
        super().setUp()
        self.user = Path(self.home) / "userhome"
        for d in F.SEARCH_FOLDERS:
            (self.user / d).mkdir(parents=True, exist_ok=True)
        patch = mock.patch.dict(os.environ, {"HOME": str(self.user), "USERPROFILE": str(self.user)})
        patch.start()
        self.addCleanup(patch.stop)
        from pacman_ai import paths
        kf = mock.patch.object(paths, "known_folder", lambda name: self.user / name.capitalize())
        kf.start()
        self.addCleanup(kf.stop)


class FindNamed(Home):
    def test_one_match_none_and_two(self):
        (self.user / "Documents" / "School").mkdir()
        (self.user / "Documents" / "School" / "essay.docx").write_text("x")
        self.assertEqual(F.find_named("essay.docx"), self.user / "Documents" / "School" / "essay.docx")
        self.assertEqual(F.find_named("ESSAY.DOCX").name, "essay.docx")                 # any case
        with self.assertRaises(FileNotFoundError) as e:
            F.find_named("nothing.txt")
        self.assertIn("couldn't find 'nothing.txt'", str(e.exception))
        (self.user / "Desktop" / "essay.docx").write_text("y")
        with self.assertRaises(LookupError) as e:
            F.find_named("essay.docx")
        self.assertIn("more than one 'essay.docx'", str(e.exception))
        with self.assertRaises(FileNotFoundError):
            F.find_named(str(self.user / "Desktop" / "nope.txt"))                       # a path is never searched for

    def test_depth_limit(self):
        deep = self.user / "Documents" / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (deep / "deep.txt").write_text("x")
        with self.assertRaises(FileNotFoundError):
            F.find_named("deep.txt")                                                     # 4 levels: not searched


class ThroughAsk(Home):
    def test_chain_runs_with_no_model(self):
        app = self.make_app()
        yes = YouSayYes()
        for text in ("make a text file called e2e.txt saying Pakman did this", "rename e2e.txt to e2e-done.txt",
                     "move e2e-done.txt to documents"):
            res = app.ask(text, source="user", approver=yes)
            self.assertNotIn("error", res.answer.lower(), (text, res.answer))
        self.assertEqual((self.user / "Documents" / "e2e-done.txt").read_text().strip(), "Pakman did this")
        self.assertFalse((self.user / "Desktop" / "e2e-done.txt").exists())
        self.assertEqual(yes.asked, ["fs.rename", "fs.move"])                 # the changes asked; writing a new file didn't


class Operations(Home):
    def test_rename_keeps_extension_never_overwrites_and_is_checked(self):
        fs = F.FileSystem(type("B", (), {"backup_file": lambda s, p: None})())
        (self.user / "Desktop" / "notes.txt").write_text("hi")
        self.assertIn("renamed notes.txt -> ideas.txt", fs.rename("notes.txt", "ideas"))
        self.assertTrue((self.user / "Desktop" / "ideas.txt").is_file())
        (self.user / "Desktop" / "other.txt").write_text("keep me")
        with self.assertRaises(FileExistsError):
            fs.rename("ideas.txt", "other.txt")
        self.assertEqual((self.user / "Desktop" / "other.txt").read_text(), "keep me")
        for bad in ("a/b.txt", "x:y", ""):
            with self.assertRaises(ValueError):
                fs.rename("ideas.txt", bad)

    def test_move_and_copy_into_known_folders(self):
        fs = F.FileSystem(type("B", (), {"backup_file": lambda s, p: None})())
        (self.user / "Desktop" / "greeting.txt").write_text("hello")
        out = fs.move("greeting.txt", "documents")
        self.assertIn("checked: it's there and gone from where it was", out)
        self.assertTrue((self.user / "Documents" / "greeting.txt").is_file())
        self.assertFalse((self.user / "Desktop" / "greeting.txt").exists())
        self.assertIn("copied", fs.copy("greeting.txt", "my desktop"))
        self.assertEqual((self.user / "Desktop" / "greeting.txt").read_text(), "hello")
        self.assertTrue((self.user / "Documents" / "greeting.txt").is_file())


@unittest.skipUnless(os.name == "nt", "real Windows: the chain through app.ask, ending in Notepad")
class RealChain(PMCase):
    def test_create_rename_move_open_with_no_model(self):
        from pacman_ai import paths
        from pacman_ai.winapp import desktop_win as d
        app = self.make_app()
        tag = f"pakman-e2e-{os.getpid()}"
        desk, docs = paths.known_folder("Desktop"), paths.known_folder("Documents")
        made, final = desk / f"{tag}.txt", docs / f"{tag}-done.txt"
        self.addCleanup(lambda: [p.unlink() for p in (made, desk / f"{tag}-done.txt", final) if p.exists()])
        steps = [(f"make a text file called {tag}.txt saying Pakman did this", lambda: made.read_text().strip() == "Pakman did this"),
                 (f"rename {tag}.txt to {tag}-done.txt", lambda: (desk / f"{tag}-done.txt").is_file() and not made.exists()),
                 (f"move {tag}-done.txt to documents", lambda: final.is_file() and not (desk / f"{tag}-done.txt").exists())]
        yes = YouSayYes()
        for text, check in steps:
            res = app.ask(text, source="user", approver=yes)
            self.assertTrue(check(), f"{text!r} -> {res.answer!r}")
        p = subprocess.Popen(["notepad.exe", str(final)])
        try:
            title, end = "", time.time() + 20
            while time.time() < end and f"{tag}-done" not in title:
                title = next((t for h, t in d._windows() if d.window_pid(h) == p.pid), "")
                time.sleep(0.3)
            self.assertIn(f"{tag}-done", title)
        finally:
            p.kill()
        print(f"\nREAL FILE CHAIN: created, renamed and moved by name with no AI model; Notepad opened {title!r}")


class OneRequestManySteps(Home):
    """'make a file, then rename it, then move it' in ONE sentence, with no AI model: the Mission Director runs the parser's
    reading as one mission (each step through Guardian; you approve the changes in the approvals box), checked on disk."""
    def test_three_clauses_become_one_verified_mission(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)                                 # the product default (tests turn it off)
        res = app.ask("make a text file called trio.txt saying one two three, then rename trio.txt to trio-done.txt, "
                      "then move trio-done.txt to documents", source="user", approver=YouSayYes())
        rt = app.opmissions
        mid = max(m["id"] for m in rt.list(5))
        end = time.time() + 30
        state = ""
        approved = []
        while time.time() < end:                                             # what pressing Approve in the box does:
            for req in app.broker.pending():                                 # a live step asking through the approvals box
                approved.append(req.tool)
                app.broker.resolve(req.id, True)
            state = rt.wait(mid, 0.5, until={"completed", "partial", "failed", "blocked", "cancelled", "awaiting_approval"})
            if state == "awaiting_approval":                                 # or a parked step
                rt.approve(mid, by="you (test)")
            elif state in ("completed", "partial", "failed", "blocked", "cancelled"):
                break
        self.assertEqual(state, "completed", (res.answer, rt.status_text(mid)))
        self.assertEqual([s["label"].split(" ", 1)[0] for s in rt.get(mid)["steps"]], ["fs.write", "fs.rename", "fs.move"])
        self.assertTrue(set(approved) <= {"fs.write", "fs.rename", "fs.move"}, approved)
        self.assertEqual((self.user / "Documents" / "trio-done.txt").read_text().strip(), "one two three")
        self.assertFalse((self.user / "Desktop" / "trio.txt").exists())
        self.assertFalse((self.user / "Desktop" / "trio-done.txt").exists())
