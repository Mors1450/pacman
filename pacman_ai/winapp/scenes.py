"""PC scenes (blueprint 489/490): "movie mode", "game mode", "work mode", "presentation mode" change a few Windows settings
together - and "end movie mode" puts every one of them back exactly as it was.

Each setting has a reader and a writer. Before a scene changes anything, the current values are saved (in Pakman's config,
so a restart doesn't lose them); every change is read back (verified), and ending the scene restores and re-checks the
saved values. Only user-level settings that are trivially reversible are used: volume, mute, Do Not Disturb (Windows
pop-up notifications) and dark/light theme. Your own scenes can be added under scenes.custom in the config."""
from __future__ import annotations

BUILTIN = {
    "movie": {"dnd": True, "mute": False, "volume": 70, "theme": "dark"},
    "game": {"dnd": True, "mute": False},
    "work": {"dnd": True},
    "presentation": {"dnd": True, "mute": True},
    "night": {"volume": 20, "theme": "dark"},
}
ALIASES = {"film": "movie", "cinema": "movie", "gaming": "game", "meeting": "presentation",
           "present": "presentation", "bedtime": "night", "sleep": "night"}
LABEL = {"dnd": "Do Not Disturb", "mute": "mute", "volume": "volume", "theme": "theme"}


def _windows_ops() -> dict:
    import winreg

    from . import control_win as cw
    push = r"Software\Microsoft\Windows\CurrentVersion\PushNotifications"

    def dnd_get():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, push) as k:
                return int(winreg.QueryValueEx(k, "ToastEnabled")[0]) == 0
        except OSError:
            return False

    def dnd_set(on):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, push) as k:
            winreg.SetValueEx(k, "ToastEnabled", 0, winreg.REG_DWORD, 0 if on else 1)

    def theme_get():
        return "light" if "light" in cw.theme("status") else "dark"

    return {"dnd": (dnd_get, dnd_set), "mute": (cw.is_muted, cw.set_mute), "volume": (cw.get_volume, cw.set_volume),
            "theme": (theme_get, lambda v: cw.theme(v))}


def resolve(cfg, name: str) -> tuple[str, dict] | None:
    n = str(name or "").lower().strip().removesuffix(" mode").removesuffix(" scene").strip()
    n = ALIASES.get(n, n)
    custom = cfg.get("scenes.custom", {}) or {}
    if n in custom and isinstance(custom[n], dict):
        return n, {k: v for k, v in custom[n].items() if k in LABEL}
    return (n, BUILTIN[n]) if n in BUILTIN else None


def _fmt(key, v) -> str:
    if key in ("dnd", "mute"):
        return f"{LABEL[key]} {'on' if v else 'off'}"
    return f"{LABEL[key]} {v}{'%' if key == 'volume' else ''}"


def _same(key, a, b) -> bool:
    return abs(int(a) - int(b)) <= 2 if key == "volume" else a == b


class Scenes:
    def __init__(self, cfg, audit=None, ops: dict | None = None):
        self.cfg, self.audit, self._ops = cfg, audit, ops

    @property
    def ops(self) -> dict:
        if self._ops is None:
            self._ops = _windows_ops()
        return self._ops

    def _saved(self) -> dict:
        v = self.cfg.get("scenes.saved", {}) or {}
        return dict(v) if isinstance(v, dict) else {}

    def active(self) -> str:
        return str(self.cfg.get("scenes.active", "") or "")

    def start(self, name: str) -> str:
        found = resolve(self.cfg, name)
        if not found:
            return "Scenes: " + ", ".join(sorted(set(BUILTIN) | set((self.cfg.get("scenes.custom", {}) or {})))) + "."
        scene, wanted = found
        notes = []
        if self.active() and self.active() != scene:
            notes.append(self.end())                         # one scene at a time: put the old one back first
        saved = self._saved() if self.active() == scene else {}
        done, failed = [], []
        for key, value in wanted.items():
            get, put = self.ops[key]
            try:
                if key not in saved:
                    saved[key] = get()
                put(value)
                now = get()
                (done if _same(key, now, value) else failed).append(_fmt(key, value) if _same(key, now, value) else f"{LABEL[key]} (reads {now})")
            except Exception as e:  # noqa: BLE001 - one setting failing must not leave the others unreported
                failed.append(f"{LABEL[key]} ({type(e).__name__})")
        self.cfg.set("scenes.saved", dict(saved))
        self.cfg.set("scenes.active", scene)
        if self.audit:
            self.audit.log("scene_start", scene=scene, changed=done, failed=failed)
        msg = f"{scene.capitalize()} mode on: " + (", ".join(done) + " (checked)" if done else "nothing changed")
        if failed:
            msg += ". Couldn't set: " + ", ".join(failed)
        return " ".join(notes + [msg + f". Say 'end {scene} mode' to put everything back."])

    def end(self, name: str = "") -> str:
        scene = self.active()
        if not scene:
            return "No scene is on."
        saved = self._saved()
        back, failed = [], []
        for key, value in saved.items():
            if key not in self.ops:
                continue
            get, put = self.ops[key]
            try:
                put(value)
                ok = _same(key, get(), value)
                (back if ok else failed).append(_fmt(key, value) if ok else LABEL[key])
            except Exception as e:  # noqa: BLE001
                failed.append(f"{LABEL[key]} ({type(e).__name__})")
        self.cfg.set("scenes.active", "")
        self.cfg.set("scenes.saved", {})
        if self.audit:
            self.audit.log("scene_end", scene=scene, restored=back, failed=failed)
        msg = f"{scene.capitalize()} mode off: back to " + (", ".join(back) + " (checked)" if back else "how it was")
        return msg + (". Couldn't restore: " + ", ".join(failed) if failed else "") + "."
