"""Paste text into a window and check it arrived (blueprint 110): multi-line text, code and long passages go in at once
through the clipboard instead of being typed key by key (no auto-indent or autocomplete mangling, much faster). Your own
clipboard is saved first and put back afterwards. The result is read back from the focused control through UI Automation
when it exposes its text; when it doesn't, Pakman says so instead of claiming it worked."""
from __future__ import annotations

import time


def _norm(t: str) -> str:
    return "\n".join(x.rstrip() for x in str(t or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def paste(text: str, *, keep_clipboard: bool = True, focused_value=None, clip_get=None, clip_set=None, press=None,
          wait: float = 2.0) -> str:
    """keep_clipboard=False (privacy mode, or 'never read my clipboard'): your clipboard is not read, so it can't be put back."""
    from ..computer import apps, clipboard
    if not str(text or ""):
        raise ValueError("nothing to paste")
    get = clip_get or clipboard.get
    put = clip_set or clipboard.set
    saved = None
    if keep_clipboard:
        try:
            saved = get()
        except Exception:  # noqa: BLE001 - an empty or non-text clipboard
            saved = None
    before = None
    read = focused_value or _focused_value
    try:
        before = read()
    except Exception:  # noqa: BLE001
        before = None
    try:
        put(str(text))
        (press or apps.press_key)("ctrl+v")
        want, got, end = _norm(text), None, time.time() + wait
        while time.time() < end:
            try:
                got = read()
            except Exception:  # noqa: BLE001
                got = None
            if got is not None and want in _norm(got) and (before is None or _norm(got) != _norm(before)):
                break
            time.sleep(0.15)
    finally:
        if saved is not None:
            try:
                put(saved)                                     # your clipboard, as it was
            except Exception:  # noqa: BLE001
                pass
    lines = str(text).count("\n") + 1
    back = " Your clipboard was put back." if keep_clipboard else " (Your clipboard now holds the pasted text: your privacy setting means I don't read it, so I couldn't put it back.)"
    if got is None:
        return (f"Pasted {lines} line(s) with Ctrl+V, but the field in front doesn't show its text to UI Automation, so I "
                "couldn't check it arrived." + back)
    if want in _norm(got):
        return f"Pasted {lines} line(s) (checked: the text is in the field)." + back
    return "I pressed Ctrl+V, but the text didn't show up in the field in front." + back


def _focused_value() -> str | None:
    """The text of the focused control in the window in front, through UI Automation (None = it doesn't expose text)."""
    from ..core import observe
    from . import uia
    h = observe.foreground_hwnd()
    if not h:
        return None
    for e in uia.elements(h, 300).get("elements", []):
        if e.get("focused") and not e.get("password") and e.get("value") is not None:
            return str(e.get("value"))
    return None
