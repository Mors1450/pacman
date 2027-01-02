"""'Check you can operate my PC': a short, harmless self-test of the desktop-operator capabilities on THIS Windows PC, run
with the same code Pakman uses for real requests and checked the same way. It works only on things it creates itself: a
temporary folder under Pakman's own data folder and a Notepad window it opens on its own temporary file. Nothing of yours
is opened, changed or closed. Each check reports passed / failed / skipped with its evidence, so the result is real
acceptance evidence for this PC (not CI's)."""
from __future__ import annotations

import os
import shutil
import subprocess
import time

CHECKS = ("files", "powershell", "launch", "focus", "controls", "paste", "dialog", "close")


def run(timeout: float = 45.0) -> list[dict]:
    from .. import paths
    out: list[dict] = []
    t_end = time.time() + timeout

    def rec(name, ok, evidence):
        out.append({"check": name, "status": "passed" if ok is True else ("skipped" if ok is None else "failed"),
                    "evidence": str(evidence)[:240]})

    root = paths.sub("selftest") / time.strftime("op-%Y%m%d-%H%M%S")
    root.mkdir(parents=True, exist_ok=True)
    proc = None
    try:
        # 1. files: create, rename, move, read back - in Pakman's own temp folder only
        try:
            a = root / "pakman-check.txt"
            a.write_text("Pakman file check", encoding="utf-8")
            b = a.with_name("pakman-check-renamed.txt")
            a.rename(b)
            (root / "moved").mkdir()
            c = root / "moved" / b.name
            shutil.move(str(b), str(c))
            ok = c.read_text(encoding="utf-8") == "Pakman file check" and not a.exists() and not b.exists()
            rec("files", ok, f"created, renamed and moved {c.name}; read back {'matches' if ok else 'differs'}")
        except OSError as e:
            rec("files", False, e)
        # 2. PowerShell, structured (arguments as data, never in the script text)
        try:
            from . import winps
            r = winps.run_json("@{echo = [string]$A.word; n = 1 + 1} | ConvertTo-Json -Compress", {"word": "it's; $(fine)"}, timeout=30)
            ok = isinstance(r, dict) and r.get("echo") == "it's; $(fine)" and r.get("n") == 2
            rec("powershell", ok, f"returned {r}")
        except Exception as e:  # noqa: BLE001
            rec("powershell", False, e)
        # 3. launch Notepad on its own temp file
        from . import desktop_win as d
        doc = root / "pakman-notepad-check.txt"
        doc.write_text("", encoding="utf-8")
        hwnd = 0
        try:
            proc = subprocess.Popen(["notepad.exe", str(doc)])
            end = min(t_end, time.time() + 20)
            while time.time() < end and not hwnd:
                hwnd = next((h for h, t in d._windows() if d.window_pid(h) == proc.pid and doc.stem in t), 0)
                time.sleep(0.3)
            rec("launch", bool(hwnd), f"Notepad pid {proc.pid}, window {hwnd}" if hwnd else "no Notepad window appeared")
        except OSError as e:
            rec("launch", False, e)
        if not hwnd:
            for n in CHECKS[3:]:
                rec(n, None, "skipped: Notepad didn't open")
            return out
        # 4. focus, checked
        from ..core.observe import foreground_hwnd
        d.focus_hwnd(hwnd)
        end = time.time() + 5
        while time.time() < end and foreground_hwnd() != hwnd:
            time.sleep(0.2)
        focused = foreground_hwnd() == hwnd
        rec("focus", focused, "Notepad is the window in front" if focused else f"window in front is {foreground_hwnd()}, not {hwnd}")
        # 5. controls through UI Automation
        from . import uia
        try:
            els = uia.elements(hwnd, 200)["elements"]
            types = sorted({str(e.get("type")) for e in els})
            ok = any(t in ("Edit", "Document") for t in types)
            rec("controls", ok, f"{len(els)} controls: {', '.join(types[:8])}")
        except Exception as e:  # noqa: BLE001
            rec("controls", False, e)
        # 6. paste multi-line text, checked in the field
        if focused:
            from . import paste
            try:
                msg = paste.paste("Pakman paste check\n    indented line")
                rec("paste", "checked: the text is in the field" in msg, msg)
            except Exception as e:  # noqa: BLE001
                rec("paste", False, e)
        else:
            rec("paste", None, "skipped: Notepad wasn't in front, so nothing was typed")
        # 7/8. close it: the 'save changes?' prompt is read and answered 'Don't Save' through the generic dialog handling
        import ctypes
        from . import dialogs
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        dl, end = [], time.time() + 8
        while time.time() < end and not dl and proc.poll() is None:
            dl = [x for x in dialogs.blocking(hwnd) if x.get("buttons")]
            time.sleep(0.3)
        if dl:
            dont = next((b for b in dl[0]["buttons"] if "don" in b.lower()), "")
            msg = dialogs.answer(dont, hwnd, dialogs=dl) if dont else dialogs.describe(dl)
            rec("dialog", "checked: the dialog closed" in msg, msg)
        else:
            rec("dialog", None, "no save prompt came up (nothing was pasted)" if proc.poll() is None else "Notepad closed without asking")
        try:
            proc.wait(10)
            rec("close", True, "Notepad exited")
        except subprocess.TimeoutExpired:
            rec("close", False, "Notepad is still running")
        return out
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
        shutil.rmtree(root, True)


def describe(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["status"] == "passed")
    lines = [f"Desktop operator self-test on this PC: {passed}/{len(results)} passed."]
    for r in results:
        mark = {"passed": "OK  ", "failed": "FAIL", "skipped": "skip"}[r["status"]]
        lines.append(f"  {mark} {r['check']}: {r['evidence']}")
    lines.append("Only Pakman's own temporary files and its own Notepad window were used.")
    return "\n".join(lines)
