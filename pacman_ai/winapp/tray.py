"""System-tray icon (optional: needs pystray + Pillow, which the installer bundles). Everything is best-effort; PacMan works without it."""
from __future__ import annotations


def make_icon_image(size: int = 64):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, size - 4, size - 4), fill=(255, 212, 0, 255))
    d.pieslice((4, 4, size - 4, size - 4), -35, 35, fill=(0, 0, 0, 0))                 # the mouth
    d.polygon([(size // 2, size // 2), (size - 4, size // 2 - 14), (size - 4, size // 2 + 14)], fill=(0, 0, 0, 0))
    d.ellipse((size * 0.46, size * 0.2, size * 0.58, size * 0.32), fill=(20, 20, 20, 255))
    return img


class Tray:
    def __init__(self, on_open, on_quit, on_estop, on_toggle_listen, is_listening):
        self.icon = None
        self._cb = (on_open, on_quit, on_estop, on_toggle_listen, is_listening)

    @staticmethod
    def available() -> bool:
        try:
            import PIL  # noqa: F401
            import pystray  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def start(self) -> bool:
        if not self.available():
            return False
        import pystray
        on_open, on_quit, on_estop, on_toggle, is_listening = self._cb
        menu = pystray.Menu(
            pystray.MenuItem("Open Pakman", lambda *_: on_open(), default=True),
            pystray.MenuItem(lambda _i: "Stop listening" if is_listening() else "Start listening", lambda *_: on_toggle()),
            pystray.MenuItem("Emergency stop", lambda *_: on_estop()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Pakman", lambda *_: on_quit()))
        self.icon = pystray.Icon("Pakman", make_icon_image(), "Pakman", menu)
        self.icon.run_detached()
        return True

    def notify(self, text: str, title: str = "Pakman") -> None:
        try:
            if self.icon:
                self.icon.notify(text[:250], title)
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        try:
            if self.icon:
                self.icon.stop()
        except Exception:  # noqa: BLE001
            pass
