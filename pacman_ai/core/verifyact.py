"""Verify, don't assume: after an action Pakman checks the world to see that it really happened.

"Opened the app" is only true if a process appears; "saved the file" only if it's on disk with the text in it. Each check is read-only
and quick. If one fails, the failure is appended to the tool's result so the model (or you) sees it and tries something else, instead of
reporting success. Tools without a check are left alone - no check is not the same as a pass."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time


def _read_raw(p: str) -> str:
    with open(p, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def _lines(t: str) -> str:
    """Text with every line ending as '\n' (repeat: text mode on Windows can turn a written '\r\n' into '\r\r\n')."""
    prev = None
    while prev != t:
        prev, t = t, t.replace("\r\n", "\n")
    return t.replace("\r", "\n")


class Verifier:
    def __init__(self, sleep=time.sleep, run=subprocess.run, which=shutil.which, sessions=None):
        self.sleep, self.run, self.which = sleep, run, which
        if sessions is None:
            def sessions():
                from ..winapp import desktop_win
                return desktop_win.media_sessions()
        self.sessions = sessions

        def titles():
            try:
                from ..winapp import desktop_win
                return [t for _h, t in desktop_win._windows()]
            except Exception:  # noqa: BLE001
                return []
        self.titles = titles
        self.checks = {
            "fs.write": self._file_written, "fs.append": self._file_appended, "fs.delete": self._file_gone,
            "app.open": self._app_running, "media.control": self._media, "fs.mkdir": self._dir_made,
            "system.volume": self._volume, "system.theme": self._theme, "app.close": self._app_closed,
            "app.close_all": self._program_closed, "xfer.copy": self._xfer_arrived,
            "project.open": self._project_window, "fs.move": self._moved, "fs.rename": self._renamed,
            "doc.create": self._doc_made, "sheet.create": self._doc_made, "files.zip": self._zip_made,
        }
        # Windows state readers for the read-back checks (injectable: unit tests pass labelled fakes; None = Windows default)
        self.volume_state = None         # callable() -> (level 0-100, muted bool)
        self.theme_state = None          # callable() -> "dark" | "light"
        self.reminders = None            # set by the app: callable() -> text of reminder.list
        self.notes = None                # set by the app: callable(text) -> bool

    def check(self, tool: str, args: dict, output: str) -> tuple[bool, str] | None:
        """(True, note) / (False, why) / None when there is no check for this tool."""
        fn = self.checks.get(tool)
        if tool == "reminder.add" and self.reminders:
            fn = self._reminder
        if tool == "note.add" and self.notes:
            fn = self._note
        if not fn:
            return None
        try:
            return fn(args or {}, output or "")
        except Exception:  # noqa: BLE001 - a broken check must never break the action
            return None

    @staticmethod
    def _bare(args) -> bool:
        raw = str(args.get("path") or "").strip().strip('"')
        return bool(raw) and not any(c in raw for c in "/\\") and not raw.startswith("~") and not re.match(r"^[A-Za-z]:", raw)

    @staticmethod
    def _path(args):
        """The path the file tools really used: the same mapping as computer/filesystem.resolve ('~/Desktop' to the Desktop
        Windows shows, 'Documents/x' to your Documents). Plain expanduser here made correct writes look missing."""
        p = str(args.get("path") or "").strip().strip('"')
        if not p:
            return None
        try:
            from ..paths import user_path
            return str(user_path(p).resolve())
        except Exception:  # noqa: BLE001 - a path Windows can't form: fall back to the plain reading
            return os.path.expanduser(p)

    def _file_written(self, a, out):
        m = re.search(r"^wrote \d+ chars to (.+?)(?: \(previous version backed up\))?$", (out or "").splitlines()[0] if out else "")
        p = m.group(1) if m else self._path(a)                 # the path the write reported wins
        if not p:
            return None
        if not os.path.isfile(p):
            return False, f"{p} isn't on disk"
        want = str(a.get("content", ""))
        if want and len(want) < 2_000_000:
            try:
                have = _read_raw(p)
            except OSError as e:
                return False, f"can't read {p} back: {e}"
            # A short prefix is not proof that the complete write landed: truncated or stale files
            # used to pass as long as their first 60 characters matched. Line endings are compared as lines (Windows text
            # mode writes '\n' as '\r\n'), everything else exactly.
            if _lines(have) != _lines(want):
                return False, f"{p} exists but its contents don't match what was written"
        return True, f"{p} is on disk"

    def _file_appended(self, a, out):
        """An append is checked as the file now ENDING with what was added - not as the whole file being only that (an append
        to a file that already had text is the normal case)."""
        p = None if self._bare(a) else self._path(a)
        if not p:
            m = re.search(r"(?:to|into) ([A-Za-z]:\\[^\n]+?|/[^\n]+?)(?: \(| - |$)", out or "")
            p = m.group(1) if m else ""
        if not p or not os.path.isabs(p):
            return None                                            # a bare name the tool looked up: its own read-back stands
        if not os.path.isfile(p):
            return False, f"{p} isn't on disk"
        want = _lines(str(a.get("content", ""))).rstrip("\n")
        if not want or len(want) >= 2_000_000:
            return True, f"{p} is on disk"
        try:
            have = _lines(_read_raw(p)).rstrip("\n")
        except OSError as e:
            return False, f"can't read {p} back: {e}"
        if not have.endswith(want):
            return False, f"{p} doesn't end with what was added"
        return True, f"{p} ends with what was added"

    def _file_gone(self, a, out):
        m = re.search(r"^moved (.+?) to trash \(", out or "")        # the path it really meant (a bare name was looked up)
        p = m.group(1) if m else (None if self._bare(a) else self._path(a))
        if not p or (not m and not os.path.isabs(p)):
            return None                                            # a bare name we can't place: no claim either way
        return (not os.path.exists(p)), (f"{p} is gone" if not os.path.exists(p) else f"{p} is still there")

    def _moved(self, a, out):
        m = re.search(r"^moved (.+?) -> (.+?) \(checked", out or "")
        if not m:
            return None
        src, dst = m.group(1), m.group(2)
        ok = os.path.exists(dst) and not os.path.exists(src)
        return ok, (f"{dst} is there and {src} is gone" if ok else f"after the move: {dst} exists={os.path.exists(dst)}, {src} still there={os.path.exists(src)}")

    def _renamed(self, a, out):
        m = re.search(r"^renamed (.+?) -> (.+?) in (.+?) \(checked\)", out or "")
        if not m:
            return None
        old, new = os.path.join(m.group(3), m.group(1)), os.path.join(m.group(3), m.group(2))
        ok = os.path.exists(new) and not os.path.exists(old)
        return ok, (f"{new} is there" if ok else f"after the rename: {new} exists={os.path.exists(new)}, {old} still there={os.path.exists(old)}")

    def _doc_made(self, a, out):
        """A new Word/Excel file really is one: on disk and it opens as an Office document."""
        m = re.search(r"([A-Za-z]:\\[^\n]*?\.(?:docx|xlsx|html|md|txt|csv)|/[^\n]*?\.(?:docx|xlsx|html|md|txt|csv))", out or "")
        p = m.group(1) if m else os.path.expanduser(str(a.get("path") or ""))
        if not p:
            return None
        if not os.path.isfile(p):
            return False, f"{p} isn't on disk"
        if p.lower().endswith((".docx", ".xlsx")):
            import zipfile
            try:
                names = zipfile.ZipFile(p).namelist()
            except (OSError, zipfile.BadZipFile) as e:
                return False, f"{p} doesn't open as an Office file ({e})"
            part = "word/document.xml" if p.lower().endswith(".docx") else "xl/workbook.xml"
            if part not in names:
                return False, f"{p} is missing {part}"
        return True, f"{p} is on disk and opens"

    def _zip_made(self, a, out):
        m = re.search(r"into (.+?\.zip) - checked", out or "") or re.search(r"Moved it to (.+?\.zip) \(checked\)", out or "")
        if not m:
            return None
        import zipfile
        p = m.group(1)
        try:
            n = len(zipfile.ZipFile(p).namelist())
        except (OSError, zipfile.BadZipFile) as e:
            return False, f"{p} doesn't open ({e})"
        return True, f"{p} opens and lists {n} file(s)"

    def _dir_made(self, a, out):
        m = re.search(r"^created (.+?) \(checked\)", out or "")           # the folder really made ('New folder (2)')
        p = m.group(1) if m else self._path(a)
        return None if not p else (os.path.isdir(p), f"{p} " + ("exists" if os.path.isdir(p) else "wasn't created"))

    def _app_running(self, a, out):
        """Did the app really start? A running program (tasklist) or an open window whose name matches."""
        name = str(a.get("name", "")).strip().lower()
        if not name or not re.fullmatch(r"[\w .+-]{1,40}", name):
            return None
        word = name.split()[0].removesuffix(".exe")
        for _ in range(6):                                  # apps take a moment to appear
            try:
                r = self.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10)
                images = [ln.split('","')[0].strip('"').lower() for ln in (r.stdout or "").splitlines() if ln.startswith('"')]
            except (OSError, subprocess.SubprocessError):
                return None                                 # can't look: don't claim either way
            if any(word in img.removesuffix(".exe") for img in images) or any(word in t.lower() for t in self.titles()):
                return True, f"{word} is running"
            self.sleep(0.5)
        return False, f"I started {word} but no {word} process or window showed up"

    def _media(self, a, out):
        want = {"play": "Playing", "resume": "Playing", "pause": "Paused", "stop": "Stopped"}.get(str(a.get("action", "")).lower())
        if not want:
            return None
        self.sleep(0.4)
        sessions = self.sessions()                      # Windows media sessions (any app: Spotify, YouTube in Edge, VLC...)
        if not sessions:
            return None                                 # nothing reported: can't verify, so don't claim either way
        states = {str(x.get("status", "")).lower() for x in sessions}
        got = "Playing" if "playing" in states else "Paused" if "paused" in states else "Stopped"
        ok = got == want or (want == "Stopped" and got in ("Stopped", "Paused"))
        return ok, f"player is {got.lower()}"

    def _volume(self, a, out):
        """Read the master volume back from Windows: 'set 30' is true only if Windows says 30 (+-2), mute only if muted."""
        action = str(a.get("action", "")).lower()
        if action not in ("set", "mute", "unmute"):
            return None                                     # up/down/get: no fixed target to compare with
        read = self.volume_state
        if read is None:
            if os.name != "nt":
                return None
            from ..winapp import control_win
            read = lambda: (control_win.get_volume(), control_win.is_muted())   # noqa: E731
        level, muted = read()
        if action == "set":
            want = int(float(a.get("level", 50)))
            return abs(level - want) <= 2, f"Windows says the volume is {level}%"
        return (muted is (action == "mute")), "Windows says it's " + ("muted" if muted else "not muted")

    def _theme(self, a, out):
        mode = str(a.get("mode", "")).lower()
        if mode not in ("dark", "light"):
            return None                                     # toggle/status: no fixed target
        read = self.theme_state
        if read is None:
            if os.name != "nt":
                return None
            from ..winapp import control_win
            read = lambda: "light" if "light" in control_win.theme("status") else "dark"   # noqa: E731
        got = read()
        return got == mode, f"Windows is in {got} mode"

    def _app_closed(self, a, out):
        """Closed means no window with that name is left (it may take a moment)."""
        name = str(a.get("title") or a.get("name") or "").strip().lower()
        if not name or len(name) > 60:
            return None
        for _ in range(6):
            if not any(name in t.lower() for t in self.titles()):
                return True, f"no {name} window is open"
            self.sleep(0.5)
        return False, f"a {name} window is still open"

    def _xfer_arrived(self, a, out):
        """The transfer reads the destination back itself; without that 'Checked:' line it is not counted as arrived."""
        return ("Checked:" in (out or "")), ("the destination was read back" if "Checked:" in (out or "") else "no read-back at the destination")

    def _program_closed(self, a, out):
        """Closed means no window of that PROGRAM is left (looked up again, not taken from the tool's own report)."""
        name = str(a.get("app") or "").strip()
        if not name:
            return None
        try:
            from ..winapp import closeapp
            left = closeapp.targets(name)
        except Exception:  # noqa: BLE001 - not on Windows / can't enumerate
            return None
        return (not left), (f"no {name} window is open" if not left else
                            f"{len(left)} {name} window(s) still open: " + ", ".join(t for _h, t in left[:3]))

    def _project_window(self, a, out):
        """Opened means a window showing the project folder's name appeared (VS Code and Explorer both put it in the title).
        Editors can take several seconds on a cold start, so this waits up to 8 s."""
        m = re.search(r"\(((?:[A-Za-z]:)?[\\/][^()\n]*)\)", out)
        if not m:
            return None
        folder = re.split(r"[\\/]", m.group(1).rstrip("\\/"))[-1].lower()
        if not folder:
            return None
        for _ in range(16):
            if any(folder in t.lower() for t in self.titles()):
                return True, f"a window for {folder} is open"
            self.sleep(0.5)
        return False, f"I asked Windows to open {folder}, but no window showing it appeared"

    def _reminder(self, a, out):
        m = re.search(r"Reminder #(\d+)", out)
        if not m:
            return None
        return (f"#{m.group(1)}" in (self.reminders() or "")), f"reminder #{m.group(1)} " + ("is scheduled" if f"#{m.group(1)}" in (self.reminders() or "") else "isn't in the list")

    def _note(self, a, out):
        return (bool(self.notes(str(a.get("text", "")))), "note saved")
