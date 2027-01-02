"""What a cloud model gets to see (blueprint 88, with 81): screenshots are masked before they leave the PC, and Pakman says
what was shared.

1. When Pakman takes a screenshot (winapp/desktop_win.screenshot), `note_capture` records what must not leave the PC, in
   screenshot pixel coordinates:
   - every visible window that winapp/awareness calls private (password managers, banking, private messengers...);
   - password boxes in the window in front (UI Automation).
2. When the router is about to send images to a CLOUD provider, `prepare` replaces each recorded screenshot with a copy
   that has those areas blacked out, and returns a plain sentence of what is being shared. The router audits it
   (cloud_image_share), shows it (bus event 'cloud_share') and keeps it as router.last_share.
3. Fail closed: if masking can't be done (Pillow missing, unreadable file), `prepare` raises and the router does NOT send the
   picture to that cloud provider.
Local models see the original: nothing leaves the PC. An image that is not a Pakman screenshot (a photo the user attached) is
sent as given and named as such."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
SHOTS: dict[str, dict] = {}       # screenshot path -> {"ts", "foreground", "mask": [(x, y, w, h, label)]}
KEEP = 64


def note_capture(path: str, windows=None, identity=None, private_fn=None, password_boxes=None, origin=None) -> dict:
    """Record what to hide in the screenshot just taken. Injectable for tests; on Windows the defaults read the live desktop."""
    mask: list[tuple] = []
    fg_title, fg_rect = "", None
    try:
        if origin is None:
            origin = _virtual_origin()
        ox, oy = origin
        if windows is None:
            windows = _visible_windows
        if identity is None:
            from ..core.observe import window_identity as identity
        if private_fn is None:
            from ..winapp import awareness
            private_fn = lambda title, exe: awareness.describe(title, exe)["private"]   # noqa: E731
        for hwnd, title, rect, foreground in windows():
            if foreground:
                fg_title = title
                fg_rect = (rect[0] - origin[0], rect[1] - origin[1], rect[2], rect[3])
            try:
                exe = str(identity(hwnd).get("exe", ""))
            except Exception:  # noqa: BLE001
                exe = ""
            if private_fn(title, exe):
                x, y, w, h = rect
                mask.append((x - ox, y - oy, w, h, f"private window ({Path(exe).stem or 'app'})"))
        for x, y, w, h in (password_boxes() if password_boxes is not None else _password_boxes()):
            mask.append((x - ox, y - oy, w, h, "password box"))
    except Exception as e:  # noqa: BLE001 - recorded: prepare() then refuses to send this shot to the cloud
        info = {"ts": time.time(), "foreground": fg_title, "fg_rect": fg_rect, "mask": mask, "error": f"{type(e).__name__}: {e}"}
    else:
        info = {"ts": time.time(), "foreground": fg_title, "fg_rect": fg_rect, "mask": mask}
    with _LOCK:
        SHOTS[os.path.normcase(os.path.abspath(path))] = info
        while len(SHOTS) > KEEP:
            SHOTS.pop(next(iter(SHOTS)))
    return info


def lookup(path: str) -> dict | None:
    with _LOCK:
        return SHOTS.get(os.path.normcase(os.path.abspath(str(path))))


def prepare(images: list, provider: str = "", region: str = "screen") -> tuple[list, str]:
    """Images as they may go to a CLOUD provider, plus what is being shared, in plain words. Raises when a screenshot can't
    be masked safely - the caller must then not send it. region='window' (setting vision.cloud_region): only the window that
    was in front is shared, cropped AFTER masking; with no known front window the shot stays home (fail closed)."""
    out, said = [], []
    for img in images or []:
        info = lookup(img)
        if info is None:
            out.append(img)
            said.append(f"an image you gave me ({Path(str(img)).name})")
            continue
        if info.get("error"):
            raise RuntimeError(f"couldn't check this screenshot for private parts ({info['error']})")
        what = f"a screenshot of your screen (in front: '{info['foreground'][:60]}')" if info.get("foreground") else "a screenshot of your screen"
        crop = None
        if region == "window":
            if not info.get("fg_rect"):
                raise RuntimeError("only the window in front may be shared, and no front window was recorded for this screenshot")
            crop = info["fg_rect"]
            what = f"only the window in front ('{info['foreground'][:60]}')"
        if not info["mask"]:
            out.append(masked_copy(img, [], crop) if crop else img)
            said.append(what + "; nothing private was visible")
            continue
        out.append(masked_copy(img, info["mask"], crop))
        labels: dict[str, int] = {}
        for *_xywh, label in info["mask"]:
            labels[label] = labels.get(label, 0) + 1
        said.append(what + "; blacked out: " + ", ".join(lab if n == 1 else f"{lab} x{n}" for lab, n in labels.items()))
    return out, (f"Shared with {provider}: " if provider else "Shared: ") + "; ".join(said) + "."


def masked_copy(path: str, mask: list, crop: tuple | None = None) -> str:
    from PIL import Image, ImageDraw                          # ImportError -> the router refuses to send (fail closed)
    src = Path(path)
    with Image.open(src) as im:
        im = im.convert("RGB")
        d = ImageDraw.Draw(im)
        for x, y, w, h, _label in mask:
            d.rectangle([max(0, x), max(0, y), max(0, x + w - 1), max(0, y + h - 1)], fill=(0, 0, 0))
        if crop:                                              # masked first, then cut: a private window overlapping it stays black
            x, y, w, h = crop
            box = (max(0, x), max(0, y), min(im.width, x + w), min(im.height, y + h))
            if box[2] <= box[0] or box[3] <= box[1]:
                raise RuntimeError("the window in front is off this screenshot")
            im = im.crop(box)
        dst = src.with_name(src.stem + ".shared.png")
        im.save(dst, "PNG")
    return str(dst)


# ---------------------------------------------------------------------------------------------------- live Windows readers
def _virtual_origin() -> tuple[int, int]:
    if os.name != "nt":
        return 0, 0
    import ctypes
    u = ctypes.windll.user32
    return int(u.GetSystemMetrics(76)), int(u.GetSystemMetrics(77))     # SM_XVIRTUALSCREEN / SM_YVIRTUALSCREEN


def _visible_windows():
    """(hwnd, title, (x, y, w, h), is_foreground) for visible, non-minimised top-level windows."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    fg = int(u.GetForegroundWindow() or 0)
    out = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(h, _lp):
        if u.IsWindowVisible(h) and not u.IsIconic(h):
            r = wintypes.RECT()
            if u.GetWindowRect(h, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
                t = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(h, t, 256)
                if t.value:
                    out.append((int(h), t.value, (r.left, r.top, r.right - r.left, r.bottom - r.top), int(h) == fg))
        return True
    u.EnumWindows(proto(each), 0)
    return out


def _password_boxes() -> list[tuple]:
    if os.name != "nt":
        return []
    from ..winapp import uia
    els = (uia.elements(None, 120, seconds=3.0) or {}).get("elements") or []   # raises if UIA can't answer: the shot stays home
    return [tuple(e["rect"]) for e in els if e.get("password") and e.get("rect")]
