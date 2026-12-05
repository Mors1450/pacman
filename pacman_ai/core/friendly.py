"""Plain-language error messages: turn "ConnectionRefusedError: [Errno 111]" into "Ollama isn't running - start it with ...".

`explain(error)` returns a Friendly(message, fixes, offer) where `offer` is a SAFE command PacMan may suggest running for
you (it is only ever shown or asked about, never run silently). Unknown errors fall back to a short generic message and
point at `pacman-ai bugreport`. Pure functions, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# python module -> how to install it on Kali/Debian
MODULES = {
    "psutil": "sudo apt install python3-psutil", "cryptography": "sudo apt install python3-cryptography",
    "vosk": "pip install --user --break-system-packages vosk", "playwright": "pip install --user --break-system-packages playwright && playwright install chromium",
    "pyatspi": "sudo apt install python3-pyatspi", "sympy": "pip install --user --break-system-packages sympy",
    "pystray": "pip install --user --break-system-packages pystray pillow", "PIL": "pip install --user --break-system-packages pillow",
    "pynput": "pip install --user --break-system-packages pynput", "tkinter": "sudo apt install python3-tk",
    "numpy": "sudo apt install python3-numpy", "requests": "sudo apt install python3-requests",
}
# command-line program -> apt package
BINARIES = {
    "xdotool": "xdotool", "wmctrl": "wmctrl", "scrot": "scrot", "xclip": "xclip", "xsel": "xsel", "wl-copy": "wl-clipboard",
    "tesseract": "tesseract-ocr", "ffmpeg": "ffmpeg", "openscad": "openscad", "espeak-ng": "espeak-ng", "espeak": "espeak-ng",
    "arecord": "alsa-utils", "aplay": "alsa-utils", "notify-send": "libnotify-bin", "playerctl": "playerctl",
    "pdftotext": "poppler-utils", "brightnessctl": "brightnessctl", "bwrap": "bubblewrap", "clamscan": "clamav",
    "nmcli": "network-manager", "mpv": "mpv", "yt-dlp": "yt-dlp", "git": "git", "ollama": None,
}


@dataclass
class Friendly:
    message: str
    fixes: list[str] = field(default_factory=list)
    offer: str = ""                    # one safe command PacMan can offer to run for the user
    kind: str = "unknown"

    def text(self) -> str:
        out = self.message
        for f in self.fixes:
            out += f"\n  fix: {f}"
        return out

    def hint(self) -> str:
        return self.message + (f" Fix: {self.fixes[0]}" if self.fixes else "")


def _install(pkg: str | None, name: str) -> Friendly:
    if pkg is None:
        return Friendly(f"{name} isn't installed.", ["install it from https://ollama.com"], kind="missing_program")
    return Friendly(f"'{name}' isn't installed, and this ability needs it.", [f"sudo apt install {pkg}"], f"sudo apt install -y {pkg}", "missing_program")


def explain(err, context: str = "") -> Friendly:  # noqa: C901 - a flat decision list is the clearest way to read these
    text = f"{type(err).__name__}: {err}" if isinstance(err, BaseException) else str(err)
    low = text.lower()

    m = re.search(r"no module named ['\"]([\w.]+)['\"]", low)
    if m:
        mod = m.group(1).split(".")[0]
        fix = next((v for k, v in MODULES.items() if k.lower() == mod), None)
        return Friendly(f"A Python package called '{mod}' is missing. PacMan still works without it, but this ability won't.",
                        [fix] if fix else [f"pip install --user --break-system-packages {mod}"], kind="missing_module")

    if "11434" in low or "ollama" in low and ("refused" in low or "connect" in low or "unreachable" in low):
        return Friendly("Ollama (the local AI model server) isn't running.",
                        ["start it: ollama serve   (or: sudo systemctl start ollama)", "first time? install it from https://ollama.com, then: pacman-ai brain"],
                        "ollama serve", "ollama_down")
    m = re.search(r"model ['\"]?([\w.:/-]+)['\"]? not found", low)
    if m or ("not found" in low and "ollama" in low and "pull" in low):
        name = m.group(1) if m else "<model>"
        return Friendly(f"The AI model '{name}' isn't downloaded yet.", [f"ollama pull {name}", "or pick a different one: pacman-ai brain"], f"ollama pull {name}", "model_missing")

    if "externally-managed-environment" in low:
        return Friendly("Python won't let pip install into the system.", ["add --user --break-system-packages to the pip command, or use apt (python3-<name>)"], kind="pip_managed")

    m = re.search(r"(?:no such file or directory|command not found|not found)[:'\" ]+['\"]?([\w.+-]+)['\"]?", low)
    for prog, pkg in BINARIES.items():
        if re.search(rf"(?<![\w-]){re.escape(prog)}(?![\w-])", low) and ("not found" in low or "no such file" in low or "isn't installed" in low
                                                                       or "not installed" in low or "install" in low and "no " in low):
            return _install(pkg, prog)

    if "no space left" in low or "errno 28" in low:
        return Friendly("Your disk is full.", ["ask me: 'what can I clean up'", "or: pacman-ai ask \"what's using my disk\""], kind="disk_full")
    if "database is locked" in low:
        return Friendly("PacMan's database is busy - probably another PacMan (the background service or another window) is writing to it.",
                        ["wait a few seconds and try again", "check for duplicates: systemctl --user status pacman-daemon"], kind="db_locked")
    if "malformed" in low and "sqlite" in low or "database disk image is malformed" in low:
        return Friendly("The database file is damaged.", ["restore a backup: pacman-ai backup list  then  pacman-ai backup restore <name> --what data",
                                                          "or: pacman-ai import <your .pmbak file>"], kind="db_corrupt")
    if "vault" in low and ("locked" in low or "wrong password" in low or "password" in low and "incorrect" in low):
        return Friendly("The encrypted vault is locked (or the password was wrong).",
                        ["set PACMAN_VAULT_PASSWORD or run PacMan in a terminal and type the password when asked"], kind="vault")
    if "address already in use" in low or "errno 98" in low:
        return Friendly("That network port is already taken - probably PacMan is already running somewhere.",
                        ["check: pacman-ai status", "or choose another port: pacman-ai config set hud.port 8766"], kind="port_busy")
    if "cannot open display" in low or "unable to open display" in low or "no display" in low or "authorization required" in low \
            and "x" in low:
        return Friendly("There's no graphical desktop for PacMan to use (it's running without a screen, e.g. over SSH or as a service).",
                        ["run it from a terminal inside your desktop session", "for the service: it needs DISPLAY and XAUTHORITY - log in to the desktop first"], kind="no_display")
    if "password is required" in low or "a terminal is required" in low:
        return Friendly("That command needs your sudo password, and PacMan can't type it for you.",
                        ["run it yourself in a terminal", "or allow it permanently with a sudoers rule (only if you understand what it permits)"], kind="sudo")
    if "permission denied" in low or "errno 13" in low or isinstance(err, PermissionError):
        return Friendly("PacMan isn't allowed to touch that file or folder.", ["check the owner: ls -l <path>", "your own files only: chown $USER <path>"], kind="permission")

    if "name or service not known" in low or "temporary failure in name resolution" in low or "nodename nor servname" in low \
            or "network is unreachable" in low or "no route to host" in low:
        return Friendly("No internet connection (or DNS isn't working).", ["check your Wi-Fi: nmcli general status", "local features keep working offline"], kind="offline")
    if "401" in low and ("unauthorized" in low or "invalid" in low or "x-api-key" in low) or "invalid x-api-key" in low or "authentication_error" in low:
        return Friendly("The API key was rejected.", ["store a fresh key in the vault: pacman-ai vault set anthropic_api_key", "or just use the local model (no key needed): pacman-ai brain"], kind="bad_key")
    if "429" in low or "rate limit" in low or "rate_limit" in low or "overloaded" in low or "529" in low:
        return Friendly("The AI service is busy or you've hit its rate limit.", ["wait a minute and retry", "PacMan will fall back to your local model automatically"], kind="rate_limit")
    if "timed out" in low or "timeout" in low:
        return Friendly("That took too long and was cancelled.", ["try again", "for slow local models: use a smaller one (pacman-ai brain) or raise brain.timeout"], kind="timeout")
    if "jsondecodeerror" in low or "expecting value" in low or "unterminated string" in low:
        return Friendly("The AI model sent back something I couldn't read (it was probably cut off).", ["try again", "a bigger model follows the format more reliably: pacman-ai brain"], kind="bad_json")
    if "denied by guardian" in low:
        return Friendly("My safety layer blocked that action on purpose.", ["see why: pacman-ai audit", "if it's safe, change the rule: pacman-ai perm"], kind="guardian")
    if "emergency stop" in low or "estop" in low:
        return Friendly("The emergency stop is on, so I won't do anything.", ["lift it with: pacman-ai resume"], "pacman-ai resume", "estop")
    if "keyboardinterrupt" in low:
        return Friendly("Stopped.", kind="interrupt")
    if "connection refused" in low or "connection reset" in low or "remote end closed" in low:
        return Friendly("I couldn't reach that service (it refused or dropped the connection).", ["check it's running and the address in settings is right"], kind="connection")

    where = f" while {context}" if context else ""
    return Friendly(f"Something went wrong{where}: {text[:200]}",
                    ["try again", "if it keeps happening: pacman-ai bugreport  (writes a safe diagnostics file with secrets removed)"], kind="unknown")


def hint(error_text: str) -> str:
    """One-line hint to append to a failed tool result ('' if the error is unknown - never invent advice)."""
    f = explain(error_text)
    return "" if f.kind in ("unknown", "interrupt", "guardian") else f.hint()
