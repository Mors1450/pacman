"""Accessibility tree: ask the desktop WHAT is on screen (buttons, links, fields, dialogs and their exact positions) instead of
guessing from pixels. This is what makes clicking reliable: the model picks "[7] button 'Save'" and Pakman clicks its true centre.

Uses Windows UI Automation (winapp/uia.py), which Edge, Chrome, Office, Explorer and most Windows apps expose. When a window exposes
nothing useful the screen agent simply carries on with screenshots only. The pure helpers (filtering, ranking, rendering) take plain dicts so they are
testable without a desktop."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

INTERACTIVE = {"push button", "button", "toggle button", "link", "menu item", "check menu item", "radio menu item", "check box", "radio button",
               "text", "entry", "password text", "combo box", "page tab", "list item", "tool bar button", "menu", "spin button",
               "slider", "tree item", "table cell", "editbar", "search box", "heading"}
DIALOG_ROLES = {"dialog", "alert", "file chooser", "color chooser", "font chooser", "notification", "info bar"}
SKIP_NAMES = re.compile(r"^\s*$")


@dataclass
class Element:
    id: int
    role: str
    name: str
    x: int
    y: int
    w: int
    h: int
    app: str = ""
    flags: set = field(default_factory=set)       # focused, checked, disabled, editable...
    dialog: bool = False

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2

    def line(self) -> str:
        cx, cy = self.center
        fl = f" [{','.join(sorted(self.flags))}]" if self.flags else ""
        return f"[{self.id}] {self.role} '{self.name[:50]}' at ({cx},{cy}){fl}"


def available() -> bool:
    import os
    return os.name == "nt"                      # UI Automation is built into Windows


def build(nodes: list[dict], screen: tuple[int, int] | None = None, limit: int = 80) -> list[Element]:
    """Plain node dicts {role,name,x,y,w,h,app,states} -> numbered interactive elements that are really on screen."""
    out: list[Element] = []
    seen = set()
    for n in nodes:
        role = str(n.get("role", "")).lower()
        name = str(n.get("name", "") or "").strip()
        w, h = int(n.get("w", 0)), int(n.get("h", 0))
        x, y = int(n.get("x", 0)), int(n.get("y", 0))
        states = set(n.get("states", ()))
        is_dialog = role in DIALOG_ROLES
        if not (role in INTERACTIVE or is_dialog) or w <= 1 or h <= 1:
            continue
        if "showing" in states or "visible" in states or not states:
            pass
        else:
            continue
        if screen and (x + w < 0 or y + h < 0 or x > screen[0] or y > screen[1]):
            continue                                                    # off-screen
        if not name and role not in ("text", "entry", "password text", "search box") and not is_dialog:
            continue
        key = (role, name, x // 4, y // 4)
        if key in seen:
            continue
        seen.add(key)
        flags = {f for f in ("focused", "checked", "editable", "selected", "expanded") if f in states}
        if "enabled" not in states and states and "sensitive" not in states:
            flags.add("disabled")
        out.append(Element(len(out) + 1, role, name, x, y, w, h, str(n.get("app", "")), flags, is_dialog))
        if len(out) >= limit:
            break
    return out


def render(elements: list[Element], limit: int = 60) -> str:
    return "\n".join(e.line() for e in elements[:limit])


def dialogs(elements: list[Element]) -> list[Element]:
    return [e for e in elements if e.dialog]


def find(elements: list[Element], query: str) -> list[Element]:
    """Elements whose name/role match the words in `query`, best first (exact name beats partial)."""
    q = query.lower().strip()
    words = set(re.findall(r"[a-z0-9]+", q))
    scored = []
    for e in elements:
        name = e.name.lower()
        if name == q:
            s = 3.0
        elif q and q in name:
            s = 2.0
        else:
            toks = set(re.findall(r"[a-z0-9]+", name + " " + e.role))
            s = len(words & toks) / max(len(words), 1)
        if s > 0.3 and "disabled" not in e.flags:
            scored.append((s, e))
    scored.sort(key=lambda t: -t[0])
    return [e for _, e in scored]


def snapshot(screen: tuple[int, int] | None = None, max_nodes: int = 900, seconds: float = 2.5, active_only: bool = True) -> list[Element]:
    """Live walk of the active window through Windows UI Automation. Returns [] when it isn't usable."""
    import os
    if os.name != "nt":
        return []
    from ..winapp import uia
    return build(uia.nodes(min(max_nodes, 400), max(seconds, 6.0)), screen)
