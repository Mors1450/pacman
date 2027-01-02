"""First-ten-minutes requests that used to go wrong or nowhere (unit, parser only)."""
import unittest

from pacman_ai.core import offline


class Everyday3(unittest.TestCase):
    def test_open_a_site_and_search_it_is_one_job(self):
        i = offline.intent
        self.assertEqual(i("open youtube and search for lofi")["args"], {"action": "search", "service": "youtube", "query": "lofi"})
        self.assertEqual(i("go to amazon and search for headphones")["args"]["service"], "amazon")
        self.assertIsNone(i("open notepad and search for x"))          # not a site with a search: the Director splits it

    def test_undo_and_slow(self):
        self.assertEqual(offline.intent("undo that")["tool"], "undo.last")
        self.assertEqual(offline.intent("undo the organize")["tool"], "files.organize_undo")   # a specific undo still wins
        self.assertEqual(offline.intent("is my computer running slow")["tool"], "pc.slow")


if __name__ == "__main__":
    unittest.main()


class FindAndOpen(unittest.TestCase):
    """Real files in a temporary home; the opener is a fake (labelled) so no app starts here. Windows proof: CI-Windows runs
    the same through files.open's real start + window check (tests/test_fileops_win.py)."""
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pacman_ai import paths
        self.home = Path(tempfile.mkdtemp())
        for d in ("Documents", "Desktop", "Downloads"):
            (self.home / d).mkdir()
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}),
                  mock.patch.object(paths, "known_folder", lambda n: self.home / n.capitalize())):
            p.start()
            self.addCleanup(p.stop)

    def test_one_match_opens_several_ask_none_says_so(self):
        from pacman_ai.computer import fileops
        (self.home / "Documents" / "Resume 2026.docx").write_text("x")
        (self.home / "Documents" / "notes.txt").write_text("x")
        started = []
        out = fileops.find_and_open("my resume", start=started.append, windows=lambda: [(1, "Resume 2026.docx - Word")])
        self.assertEqual([p.endswith("Resume 2026.docx") for p in started], [True])
        self.assertIn("Resume 2026", out)
        (self.home / "Desktop" / "resume old.pdf").write_text("x")
        with self.assertRaises(RuntimeError) as e:
            fileops.find_and_open("resume", start=started.append)
        self.assertIn("2 files are named like 'resume'", str(e.exception))
        self.assertEqual(len(started), 1)                                   # nothing opened on a guess
        with self.assertRaises(FileNotFoundError):
            fileops.find_and_open("tax return", start=started.append)

    def test_phrases_and_plans(self):
        self.assertEqual(offline.intent("find my resume and open it")["args"], {"name": "resume"})
        self.assertNotEqual(offline.intent("find a restaurant near me and open it")["tool"], "files.find_open")
        from base import PMCase
        from pacman_ai.core import director

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        try:
            steps = director.parser_plan("open calculator and notepad side by side", offline.intent, c.make_app().registry)
        finally:
            c.tearDown()
        self.assertEqual([(s["tool"], s["args"]) for s in steps],
                         [("app.open_many", {"names": "calculator, notepad"}), ("window.side_by_side", {"left": "calculator", "right": "notepad"})])
        self.assertEqual(steps[1]["depends_on"], [1])


class MoreEveryday(unittest.TestCase):
    """Requests that went wrong: the zip landed beside the folder with 'and put it on my desktop' as its path, 'volume down
    to 20' only stepped down, a note swallowed 'and save it to my desktop', 'a new word document' went nowhere."""
    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pacman_ai import paths
        from pacman_ai.computer import desk
        self.home = Path(tempfile.mkdtemp())
        for d in ("Documents", "Desktop", "Downloads"):
            (self.home / d).mkdir()
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}),
                  mock.patch.object(paths, "known_folder", lambda n: self.home / n.capitalize()),
                  mock.patch.object(desk, "folder_path", lambda n: self.home / n.capitalize())):
            p.start()
            self.addCleanup(p.stop)

    def test_phrases(self):
        i = offline.intent
        self.assertEqual(i("zip my documents folder and put it on my desktop")["args"], {"path": "documents", "to": "desktop"})
        self.assertEqual(i("turn the volume down to 20")["args"], {"action": "set", "level": "20"})
        self.assertEqual(i("write a note saying buy milk and save it to my desktop")["args"],
                         {"path": "~/Desktop/note.txt", "content": "buy milk"})
        self.assertEqual(i("create a new word document called meeting notes")["args"]["path"], "~/Documents/meeting notes.docx")
        self.assertEqual(i("make a note saying call bob")["tool"], "note.add")

    def test_zip_to_the_desktop_and_a_new_word_document_for_real(self):
        from base import PMCase

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        self.addCleanup(c.tearDown)
        app = c.make_app()
        (self.home / "Documents" / "a.txt").write_text("hello")
        out = app.registry.get("files.zip").fn(path=str(self.home / "Documents"), to="desktop")
        self.assertIn("(checked)", out)
        self.assertTrue((self.home / "Desktop" / "Documents.zip").is_file())
        self.assertFalse((self.home / "Documents.zip").exists())
        app.registry.get("doc.create").fn(path=str(self.home / "Documents" / "meeting notes.docx"), content="", title="meeting notes")
        import zipfile
        self.assertIn("word/document.xml", zipfile.ZipFile(self.home / "Documents" / "meeting notes.docx").namelist())

    def test_a_new_spreadsheet_for_real(self):
        from base import PMCase
        from pacman_ai.computer import officeedit

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        self.addCleanup(c.tearDown)
        app = c.make_app()
        it = offline.intent("make a spreadsheet called expenses with date, item and cost")
        f = self.home / "Documents" / "expenses.xlsx"
        out = app.registry.get("sheet.create").fn(path=str(f), columns=it["args"]["columns"])
        self.assertIn("with the columns date, item, cost", out)
        self.assertEqual(officeedit.texts(str(f)), ["date", "item", "cost"])
        officeedit.append_row(str(f), ["2026-12-30", "tea", "4"])               # it is a working sheet: rows go under the headers
        self.assertIn("tea", officeedit.texts(str(f)))
        with self.assertRaises(FileExistsError):
            app.registry.get("sheet.create").fn(path=str(f))                     # never overwrites
        app.registry.get("sheet.create").fn(path=str(self.home / "Documents" / "blank"))
        self.assertTrue((self.home / "Documents" / "blank.xlsx").is_file())


class Chance(unittest.TestCase):
    def test_real_random_picks(self):
        from base import PMCase

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        self.addCleanup(c.tearDown)
        pick = c.make_app().registry.get("random.pick").fn
        self.assertEqual({pick(what="coin") for _ in range(200)}, {"Heads.", "Tails."})          # both come up
        rolls = {pick(what="dice") for _ in range(300)}
        self.assertEqual(rolls, {f"You rolled {n}." for n in range(1, 7)})
        self.assertIn("total", pick(what="dice", count="2"))
        nums = {int(pick(what="number", low="5", high="7").rstrip(".")) for _ in range(200)}
        self.assertEqual(nums, {5, 6, 7})
        self.assertEqual(offline.intent("flip a coin")["tool"], "random.pick")
        self.assertEqual(offline.intent("whats my schedule tomorrow")["args"], {"days": 2})
        self.assertIsNone(offline.intent("open the downloads folder and sort by date"))     # was: two 'apps'


class Assistant(unittest.TestCase):
    """Everyday assistant phrasing that went to the wrong place (parser only)."""
    def test_phrases(self):
        i = offline.intent
        self.assertEqual(i("whats left on my to do list")["args"], {"list": "to do"})          # was: a list called 'left on my to do'
        self.assertEqual(i("remind me what i asked you earlier"), {"tool": "chat.recall", "args": {"when": "today", "who": "you"}})
        self.assertEqual(i("remind me to call mom")["tool"], "reminder.add")
        self.assertEqual(i("set a reminder for 3pm called call dentist")["args"], {"when": "at 3pm", "text": "call dentist"})
        self.assertEqual(i("set a reminder for tomorrow at 9 to pay rent")["args"], {"when": "tomorrow at 9", "text": "pay rent"})
        self.assertEqual(i("when is my sister's birthday")["tool"], "person.birthdays")
        self.assertEqual(i("forget everything about my sister")["args"], {"text": "my sister"})


class Web(unittest.TestCase):
    def test_phrases(self):
        i = offline.intent
        self.assertEqual(i("find the word privacy on this page")["args"], {"text": "privacy"})        # was: 'the word privacy'
        self.assertEqual(i("play the next video"), {"tool": "media.control", "args": {"action": "next"}})   # was: YouTube search 'next'
        self.assertNotEqual((i("open my email and check for anything from amazon") or {}).get("tool"), "service.go")
        self.assertNotEqual((i("what's the time in tokyo and the weather there") or {}).get("args"), {"place": "tokyo and the weather there"})

    def test_a_service_step_stays_in_that_service(self):
        from base import PMCase
        from pacman_ai.core import director

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        self.addCleanup(c.tearDown)
        steps = director.parser_plan("open spotify and play my liked songs", offline.intent, c.make_app().registry)
        self.assertEqual(steps[1]["args"]["service"], "spotify")


class Settings(unittest.TestCase):
    """Windows settings phrasing. Where Windows has no safe public switch (night light, airplane mode, wallpaper, cursor size)
    the exact Settings page opens - never a pretend toggle. Was: 'make the cursor bigger' MAXIMISED a window titled 'the cursor'."""
    def test_phrases(self):
        i = offline.intent
        self.assertEqual(i("make the cursor bigger")["args"], {"page": "cursor"})
        self.assertEqual(i("turn on night light")["args"], {"page": "night light"})
        self.assertEqual(i("turn on airplane mode")["args"], {"page": "airplane mode"})
        self.assertEqual(i("change my wallpaper")["args"], {"page": "wallpaper"})
        self.assertEqual(i("make my screen brighter")["args"], {"action": "up"})
        self.assertEqual(i("set my default speakers to headphones")["args"], {"kind": "output", "name": "headphones"})
        self.assertEqual(i("what version of windows do i have")["tool"], "system.info")
        self.assertEqual(i("make chrome bigger")["tool"], "window.arrange")               # a real window still is one

    def test_every_page_is_on_the_allow_list(self):
        from pacman_ai.computer import desk
        for page in ("night light", "airplane mode", "wallpaper", "cursor", "camera", "default apps", "vpn", "printers"):
            self.assertIn(page, desk._SETTINGS_PAGES)
            self.assertRegex(desk._SETTINGS_PAGES[page], r"^[a-z-]+$")              # plain ms-settings: names only


class Coding(unittest.TestCase):
    """Developer phrasing that went to the wrong place: 'open my project in vs code' opened an APP called that, 'git status of my
    project' searched the web, 'install the requests package' would have asked winget for a Windows app."""
    def test_phrases(self):
        i = offline.intent
        self.assertEqual(i("open my budget project in vs code"), {"tool": "project.open", "args": {"name": "budget", "app": "vs code"}})
        self.assertEqual(i("show me the git status of my project")["tool"], "project.changes")
        self.assertEqual(i("what changed in my website project today")["args"], {"name": "website"})
        self.assertEqual(i("review my code")["tool"], "project.review")
        self.assertEqual(i("what's wrong with my code")["tool"], "project.review")      # read-only: never 'fix' on a question
        self.assertIsNone(i("install the requests package"))
        self.assertEqual(i("install spotify")["tool"], "apps.install")


class FailedStepAnswer(unittest.TestCase):
    """A failed step with no model answer says what failed - not a list of unrelated tool names (scripted model, labelled)."""
    def test_failed_step_is_the_answer(self):
        from base import PMCase, Scripted

        class C(PMCase):
            def runTest(self):
                pass
        c = C()
        c.setUp()
        self.addCleanup(c.tearDown)
        app = c.make_app()
        app.router.backends = {"ollama": Scripted([{"tool": "fs.read", "args": {"path": "~/nope-xyz.txt"}}, {"final": ""}, {"final": ""}, {"final": ""}]),
                               "offline": app.router.backends["offline"]}
        r = app.orchestrator.run("read nope-xyz.txt and summarise it", source="user", use_history=False)
        self.assertIn("That didn't work", r.answer)
        self.assertIn("doesn't exist", r.answer)
        self.assertNotIn("closest things I can do", r.answer)
