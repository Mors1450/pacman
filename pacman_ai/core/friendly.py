"""Plain-language error messages: turn "ConnectionRefusedError: [Errno 111]" into "Ollama isn't running - start it with ...".

`explain(error)` returns a Friendly(message, fixes, offer) where `offer` is a SAFE command Pakman may suggest running for
you (it is only ever shown or asked about, never run silently). Unknown errors fall back to a short generic message and
point at `pacman-ai bugreport`. Pure functions, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# python module -> how to get it on Windows (the installed Pakman.exe ships these; running from source needs pip)
MODULES = {
    "psutil": "py -m pip install psutil", "cryptography": "reinstall Pakman (the vault needs it)", "vosk": "py -m pip install vosk",
    "playwright": "py -m pip install playwright && py -m playwright install chromium", "sympy": "py -m pip install sympy",
    "pystray": "py -m pip install pystray pillow", "PIL": "py -m pip install pillow", "pynput": "py -m pip install pynput",
    "numpy": "py -m pip install numpy", "requests": "py -m pip install requests", "sounddevice": "reinstall Pakman (voice needs it)",
}
# program -> winget package id (None: special instructions)
BINARIES = {
    "tesseract": "UB-Mannheim.TesseractOCR", "ffmpeg": "Gyan.FFmpeg", "openscad": "OpenSCAD.OpenSCAD", "git": "Git.Git",
    "node": "OpenJS.NodeJS.LTS", "yt-dlp": "yt-dlp.yt-dlp", "ollama": None,
}


@dataclass
class Friendly:
    message: str
    fixes: list[str] = field(default_factory=list)
    offer: str = ""                    # one safe command Pakman can offer to run for the user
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
        return Friendly(f"{name} isn't installed.", ["install it from https://ollama.com (or: winget install --id Ollama.Ollama -e)"], kind="missing_program")
    return Friendly(f"'{name}' isn't installed, and this ability needs it.", [f"winget install --id {pkg} -e"], f"winget install --id {pkg} -e", "missing_program")


def explain(err, context: str = "") -> Friendly:  # noqa: C901 - a flat decision list is the clearest way to read these
    text = f"{type(err).__name__}: {err}" if isinstance(err, BaseException) else str(err)
    low = text.lower()

    m = re.search(r"no module named ['\"]([\w.]+)['\"]", low)
    if m:
        mod = m.group(1).split(".")[0]
        fix = next((v for k, v in MODULES.items() if k.lower() == mod), None)
        return Friendly(f"A Python package called '{mod}' is missing. Pakman still works without it, but this ability won't.",
                        [fix] if fix else [f"py -m pip install {mod}"], kind="missing_module")

    if "11434" in low or "ollama" in low and ("refused" in low or "connect" in low or "unreachable" in low):
        return Friendly("Ollama (the local AI model server) isn't running.",
                        ["start it: open the Ollama app from the Start menu (or run: ollama serve)", "first time? Pakman's AI model page has an install button"],
                        "ollama serve", "ollama_down")
    m = re.search(r"model ['\"]?([\w.:/-]+)['\"]? not found", low)
    if m or ("not found" in low and "ollama" in low and "pull" in low):
        name = m.group(1) if m else "<model>"
        return Friendly(f"The AI model '{name}' isn't downloaded yet.", [f"ollama pull {name}", "or pick a different one: pacman-ai brain"], f"ollama pull {name}", "model_missing")

    m = re.search(r"(?:no such file or directory|command not found|not found)[:'\" ]+['\"]?([\w.+-]+)['\"]?", low)
    for prog, pkg in BINARIES.items():
        if re.search(rf"(?<![\w-]){re.escape(prog)}(?![\w-])", low) and ("not found" in low or "no such file" in low or "isn't installed" in low
                                                                       or "not installed" in low or "install" in low and "no " in low):
            return _install(pkg, prog)

    if "no space left" in low or "errno 28" in low:
        return Friendly("Your disk is full.", ["ask me: 'what can I clean up'", "or: pacman-ai ask \"what's using my disk\""], kind="disk_full")
    if "database is locked" in low:
        return Friendly("Pakman's database is busy - probably another Pakman (the background service or another window) is writing to it.",
                        ["wait a few seconds and try again", "check the tray: only one Pakman should be running"], kind="db_locked")
    if "malformed" in low and "sqlite" in low or "database disk image is malformed" in low:
        return Friendly("The database file is damaged.", ["restore a backup: pacman-ai backup list  then  pacman-ai backup restore <name> --what data",
                                                          "or: pacman-ai import <your .pmbak file>"], kind="db_corrupt")
    if "vault" in low and ("locked" in low or "wrong password" in low or "password" in low and "incorrect" in low):
        return Friendly("The encrypted vault is locked (or the password was wrong).",
                        ["set PACMAN_VAULT_PASSWORD or run Pakman in a terminal and type the password when asked"], kind="vault")
    if "address already in use" in low or "errno 98" in low or "10048" in low or "only one usage of each socket address" in low:
        return Friendly("That network port is already taken - probably Pakman is already running somewhere.",
                        ["check: pacman-ai status", "or choose another port: pacman-ai config set hud.port 8766"], kind="port_busy")
    if "requires elevation" in low or "winerror 740" in low or "run as administrator" in low:
        return Friendly("That needs administrator rights.", ["for supported admin jobs (services, network adapters, system files, blocking a site) "
                                                             "just ask me: Pakman asks you first, then Windows shows its own prompt"], kind="admin")
    if "permission denied" in low or "errno 13" in low or isinstance(err, PermissionError):
        return Friendly("Windows didn't let Pakman touch that file or folder.", ["close it if another program has it open", "files in protected folders "
                        "(Program Files, Windows) need admin rights; your own folders don't"], kind="permission")

    if "name or service not known" in low or "temporary failure in name resolution" in low or "nodename nor servname" in low \
            or "network is unreachable" in low or "no route to host" in low or "getaddrinfo failed" in low or "errno 11001" in low:
        return Friendly("No internet connection (or DNS isn't working).", ["check Wi-Fi: Settings > Network & internet (or ask me: 'is my wifi on')", "local features keep working offline"], kind="offline")
    if "401" in low and ("unauthorized" in low or "invalid" in low or "x-api-key" in low) or "invalid x-api-key" in low or "authentication_error" in low:
        return Friendly("The API key was rejected.", ["store a fresh key in the vault: pacman-ai vault set anthropic_api_key", "or just use the local model (no key needed): pacman-ai brain"], kind="bad_key")
    if "429" in low or "rate limit" in low or "rate_limit" in low or "overloaded" in low or "529" in low:
        return Friendly("The AI service is busy or you've hit its rate limit.", ["wait a minute and retry", "Pakman will fall back to your local model automatically"], kind="rate_limit")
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

    try:                                                       # common Windows error dialogs/messages (winapp/errordialog.py)
        from ..winapp.errordialog import explain_windows_error
        win = explain_windows_error(text)
    except ImportError:
        win = None
    if win:
        return Friendly(win[0], [win[1]], kind="windows")
    where = f" while {context}" if context else ""
    return Friendly(f"Something went wrong{where}: {text[:200]}",
                    ["try again", "if it keeps happening: pacman-ai bugreport  (writes a safe diagnostics file with secrets removed)"], kind="unknown")


def hint(error_text: str) -> str:
    """One-line hint to append to a failed tool result ('' if the error is unknown - never invent advice)."""
    f = explain(error_text)
    return "" if f.kind in ("unknown", "interrupt", "guardian") else f.hint()
