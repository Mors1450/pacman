"""Writes icon.ico (used by PacMan.exe, the installer and the shortcuts) from the same drawing the tray uses."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pacman_ai.winapp.tray import make_icon_image  # noqa: E402

out = Path(__file__).resolve().parent / "icon.ico"
make_icon_image(256).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("wrote", out)
