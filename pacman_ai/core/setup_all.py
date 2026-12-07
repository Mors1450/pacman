"""`pacman-ai setup-all`: get a fresh PC from "just installed" to "talk to it" in one go.

It works through a checklist, does what it can, skips what's already done, never stops at the first failure, and ends with a plain list of what
worked and what still needs you. Run it again any time - finished steps are skipped.

    1  system tools      mic/recorder, speech output, window control, browser for the face, barcode reader ... (apt; asks for your sudo password once)
    2  voice             Vosk speech recogniser + model, Piper natural voice (downloads ~100 MB)
    3  AI model          Ollama (the official installer) + a model sized to your RAM + your own `pacman` model on top of it
    4  one copy only     turns off the old background service (jarvis mode replaces it, two copies would fight over the mic)
    5  starts at login   the full-screen Pakman opens when you log in
    6  vault unlock      (only with --keyring) remember the vault password in your desktop keyring so nothing asks you to type it
    7  integrity         fingerprints Pakman's files so later tampering is noticeable

Everything that changes your system asks first unless you pass --yes. `--check` only reports. Every external command goes through one
function so the tests can run the whole wizard with a fake system - the real downloads/installs were NOT run on a real PC here."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

# package -> how to tell it's already there (a program name, or "py:module")
APT = {
    "alsa-utils": "arecord", "pulseaudio-utils": "parecord", "espeak-ng": "espeak-ng", "xdotool": "xdotool", "wmctrl": "wmctrl",
    "scrot": "scrot", "xclip": "xclip", "tesseract-ocr": "tesseract", "ffmpeg": "ffmpeg", "playerctl": "playerctl", "mpv": "mpv", "yt-dlp": "yt-dlp",
    "zbar-tools": "zbarimg", "xprintidle": "xprintidle", "libsecret-tools": "secret-tool", "libnotify-bin": "notify-send",
    "python3-pil": "py:PIL", "python3-pip": "pip3", "x11-utils": "xdpyinfo", "x11-xserver-utils": "xrandr",
}
BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave-browser", "firefox", "firefox-esr")
OLLAMA_INSTALLER = "curl -fsSL https://ollama.com/install.sh | sh"


@dataclass
class Step:
    name: str
    status: str = "pending"          # done | skipped | failed | needs_you | would
    detail: str = ""
    fix: str = ""


@dataclass
class Report:
    steps: list[Step] = field(default_factory=list)

    def add(self, name, status, detail="", fix="") -> Step:
        s = Step(name, status, detail, fix)
        self.steps.append(s)
        return s

    def text(self) -> str:
        sym = {"done": "ok     ", "skipped": "already", "failed": "FAILED ", "needs_you": "YOU     ", "would": "needed "}
        lines = ["", "Pakman setup:"]
        for s in self.steps:
            lines.append(f"  {sym.get(s.status, s.status):<8} {s.name}" + (f" - {s.detail}" if s.detail else ""))
            if s.fix and s.status in ("failed", "needs_you", "would"):
                lines.append(f"           -> {s.fix}")
        bad = [s for s in self.steps if s.status in ("failed", "needs_you")]
        todo = [s for s in self.steps if s.status == "would"]
        lines.append("")
        if bad:
            lines.append(f"{len(bad)} thing(s) still need you (see the arrows above). Run `pacman-ai setup-all` again after.")
        elif todo:
            lines.append(f"{len(todo)} thing(s) missing. Run `pacman-ai setup-all` (no --check) to fix them.")
        else:
            lines.append("All set. Say hello: run `pacman-ai` (or just log out and in).")
        return "\n".join(lines)

    @property
    def ok(self) -> bool:
        return not any(s.status in ("failed", "needs_you", "would") for s in self.steps)


class System:
    """Everything the wizard touches on the machine, in one place (replaced by a fake in tests)."""

    def which(self, name: str):
        return shutil.which(name)

    def has_py(self, mod: str) -> bool:
        return importlib.util.find_spec(mod) is not None

    def run(self, cmd, timeout: float = 1800) -> tuple[int, str]:
        try:
            r = subprocess.run(cmd, capture_output=False if os.environ.get("PACMAN_SETUP_VERBOSE") else True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, "timed out"
        except OSError as e:
            return 127, str(e)
        return r.returncode, ((r.stdout or "") + (r.stderr or ""))[-800:] if r.stdout is not None else ""

    def run_live(self, cmd, timeout: float = 3600) -> int:
        """A command whose output (and password prompts) the person should see."""
        try:
            return subprocess.run(cmd, timeout=timeout).returncode
        except (OSError, subprocess.TimeoutExpired):
            return 127

    def is_root(self) -> bool:
        from ..compat import is_admin
        return is_admin()

    def ram_gb(self) -> float:
        from . import brain_setup
        return brain_setup.ram_gb()

    def ollama_models(self, url: str):
        from . import brain_setup
        return brain_setup.installed_models(url)


def missing_packages(sysm: System) -> list[str]:
    out = []
    for pkg, probe in APT.items():
        have = sysm.has_py(probe[3:]) if probe.startswith("py:") else bool(sysm.which(probe))
        if not have:
            out.append(pkg)
    if not any(sysm.which(b) for b in BROWSERS):
        out.append("chromium")
    return out


class Wizard:
    def __init__(self, cfg, sysm: System | None = None, say=print, ask=input, yes: bool = False, check_only: bool = False, skip: set | None = None,
                 keyring: bool = False, vision: bool = False, kr=None, voice_setup=None, brain_setup=None, mymodel=None, service=None, integrity=None, vault_remember=None):
        self.cfg, self.sys, self.say, self.ask = cfg, sysm or System(), say, ask
        self.yes, self.check_only, self.skip, self.keyring, self.vision = yes, check_only, skip or set(), keyring, vision
        self._kr = kr
        self._voice_setup, self._brain_setup, self._mymodel, self._service, self._integrity, self._vault_remember = voice_setup, brain_setup, mymodel, service, integrity, vault_remember
        self.r = Report()

    def confirm(self, question: str) -> bool:
        if self.yes:
            return True
        try:
            return self.ask(f"  {question} [Y/n] ").strip().lower() != "n"
        except (EOFError, KeyboardInterrupt):
            return False

    def go(self) -> Report:
        for name, fn in (("tools", self.s_tools), ("voice", self.s_voice), ("brain", self.s_brain), ("daemon", self.s_daemon),
                         ("autostart", self.s_autostart), ("keyring", self.s_keyring), ("integrity", self.s_integrity)):
            if name in self.skip:
                self.r.add(name, "skipped", "you asked to skip it")
                continue
            try:
                fn()
            except KeyboardInterrupt:
                self.r.add(name, "failed", "interrupted")
                break
            except Exception as e:  # noqa: BLE001 - one broken step must never stop the rest
                self.r.add(name, "failed", f"{type(e).__name__}: {str(e)[:150]}")
        return self.r

    # 1 ------------------------------------------------------------------------------------------------
    def s_tools(self) -> None:
        miss = missing_packages(self.sys)
        if not miss:
            self.r.add("system tools", "skipped", "everything is installed")
            return
        cmdline = "sudo apt-get install -y " + " ".join(miss)
        if self.check_only:
            self.r.add("system tools", "would", "missing: " + ", ".join(miss), cmdline)
            return
        if not self.sys.which("apt-get"):
            self.r.add("system tools", "needs_you", "not a Debian/Kali system: install these yourself: " + ", ".join(miss), cmdline)
            return
        if not self.confirm(f"Install {len(miss)} system packages ({', '.join(miss)})? Needs your sudo password."):
            self.r.add("system tools", "needs_you", "you declined", cmdline)
            return
        prefix = [] if self.sys.is_root() else ["sudo"]
        self.sys.run_live(prefix + ["apt-get", "update", "-qq"])
        rc = self.sys.run_live(prefix + ["apt-get", "install", "-y"] + miss)
        if rc:                                                                   # one unavailable package fails the whole command: retry one by one
            failed = [p for p in miss if self.sys.run_live(prefix + ["apt-get", "install", "-y", p])]
            if failed:
                self.r.add("system tools", "failed", "couldn't install: " + ", ".join(failed), "sudo apt-get install -y " + " ".join(failed))
                return
        self.r.add("system tools", "done", f"installed {len(miss)} packages")

    # 2 ------------------------------------------------------------------------------------------------
    def _vs(self):
        if self._voice_setup is None:
            from ..interface import voice_setup
            self._voice_setup = voice_setup
        return self._voice_setup

    def s_voice(self) -> None:
        from .. import paths
        have_py = self.sys.has_py("vosk")
        have_model = any(paths.sub("models").glob("vosk*"))
        have_voice = any(paths.sub("voices").glob("*.onnx"))
        if have_py and have_model and have_voice:
            self.r.add("voice (speech recogniser + natural voice)", "skipped", "installed")
            return
        todo = [n for n, ok in (("vosk package", have_py), ("speech model", have_model), ("natural voice", have_voice)) if not ok]
        if self.check_only:
            self.r.add("voice (speech recogniser + natural voice)", "would", "missing: " + ", ".join(todo), "pacman-ai voice-setup")
            return
        if not self.confirm("Download the speech recogniser and a natural voice (about 100 MB)?"):
            self.r.add("voice (speech recogniser + natural voice)", "needs_you", "you declined", "pacman-ai voice-setup")
            return
        rc = self._vs().run(say=self.say, ask=lambda *_: "y")
        if rc:
            self.r.add("voice (speech recogniser + natural voice)", "failed", "a download failed (no internet?)", "pacman-ai voice-setup")
        else:
            self.cfg.set("voice.enabled", True)
            self.r.add("voice (speech recogniser + natural voice)", "done", "installed and turned on")

    # 3 ------------------------------------------------------------------------------------------------
    def s_brain(self) -> None:
        from . import brain_setup as bs
        url = self.cfg.get("brain.ollama_url")
        models = self.sys.ollama_models(url)
        if models is None:
            if self.check_only:
                self.r.add("AI model (Ollama)", "would", "Ollama isn't installed/running", "pacman-ai setup-all")
                return
            if not self.sys.which("ollama"):
                if not self.confirm("Install Ollama with its official installer (runs: " + OLLAMA_INSTALLER + ")?"):
                    self.r.add("AI model (Ollama)", "needs_you", "you declined", OLLAMA_INSTALLER)
                    return
                rc = self.sys.run_live(["sh", "-c", OLLAMA_INSTALLER])
                if rc or not self.sys.which("ollama"):
                    self.r.add("AI model (Ollama)", "failed", "the installer didn't finish", OLLAMA_INSTALLER)
                    return
            models = self.sys.ollama_models(url)
            if models is None:                                                    # installed but the service isn't up yet
                self.sys.run(["systemctl", "start", "ollama"], 30) if self.sys.is_root() else self.sys.run(["sudo", "systemctl", "start", "ollama"], 30)
                import time
                for _ in range(10):
                    models = self.sys.ollama_models(url)
                    if models is not None:
                        break
                    time.sleep(1.5)
            if models is None:
                self.r.add("AI model (Ollama)", "needs_you", "Ollama is installed but not answering", "sudo systemctl start ollama   (or: ollama serve)")
                return
        chat = [m for m in models if not any(h in m.lower() for h in ("embed", "bge-", "minilm", "nomic", "mxbai", "llava", "moondream"))]
        want, why = bs.recommend(self.sys.ram_gb())
        if chat:
            pick = self.cfg.get("brain.base_model") or self.cfg.get("brain.ollama_model") or chat[0]
            note = f"already has {pick}"
        else:
            if self.check_only:
                self.r.add("AI model (Ollama)", "would", f"no model yet; would pull {want}", "pacman-ai brain")
                return
            if not self.confirm(f"Download the AI model {want} ({why}; several GB)?"):
                self.r.add("AI model (Ollama)", "needs_you", "you declined", f"ollama pull {want}")
                return
            if self.sys.run_live(["ollama", "pull", want]):
                self.r.add("AI model (Ollama)", "failed", f"couldn't download {want}", f"ollama pull {want}")
                return
            pick, note = want, f"downloaded {want}"
        if self.cfg.get("brain.ollama_model") in (None, "") or self.cfg.get("brain.ollama_model") not in models + [pick]:
            self.cfg.set("brain.ollama_model", pick)
        if pick != "pacman" and "pacman" not in models and not self.check_only:
            mm = self._mymodel
            if mm is None:
                from . import mymodel as mm
            try:
                rc = mm.build(self.cfg, base=pick, say=lambda t: None)
                note += "; built your own 'pacman' model" if rc == 0 else "; (couldn't build the 'pacman' model - the plain one works)"
            except Exception:  # noqa: BLE001
                pass
        if self.vision and not any(h in " ".join(models).lower() for h in ("llava", "moondream")) and not self.check_only:
            if self.confirm("Also download a small vision model (moondream, ~2 GB) so it can look at your screen and objects?"):
                rc = self.sys.run_live(["ollama", "pull", "moondream"])
                note += "; vision model " + ("ready" if rc == 0 else "failed (ollama pull moondream)")
        self.r.add("AI model (Ollama)", "done" if "downloaded" in note or "built" in note else "skipped", note)

    # 4 ------------------------------------------------------------------------------------------------
    def s_daemon(self) -> None:
        rc, out = self.sys.run(["systemctl", "--user", "is-active", "pacman-daemon.service"], 10)
        if rc == 127 or out.strip() != "active":
            self.r.add("one copy only", "skipped", "the old background service isn't running")
            return
        if self.check_only:
            self.r.add("one copy only", "would", "the old background service is running (it would fight over the microphone)", "pacman-ai service uninstall")
            return
        if self.confirm("Turn off the old background service (the full-screen Pakman replaces it)?"):
            svc = self._service
            if svc is None:
                from ..dev import service as svc
            svc.uninstall()
            self.r.add("one copy only", "done", "old background service removed")
        else:
            self.r.add("one copy only", "needs_you", "you declined", "pacman-ai service uninstall")

    # 5 ------------------------------------------------------------------------------------------------
    def s_autostart(self) -> None:
        from ..dev import service as svc
        svc = self._service or svc
        from pathlib import Path
        f = Path.home() / ".config/autostart" / svc.JARVIS_DESKTOP
        if f.exists():
            self.r.add("starts at login", "skipped", "already set")
            return
        if self.check_only:
            self.r.add("starts at login", "would", "not set", "pacman-ai jarvis --autostart")
            return
        if self.confirm("Open the full-screen Pakman automatically when you log in?"):
            svc.install_jarvis_autostart()
            self.r.add("starts at login", "done", "it will open at your next login")
        else:
            self.r.add("starts at login", "skipped", "you said no (later: pacman-ai jarvis --autostart)")

    # 6 ------------------------------------------------------------------------------------------------
    def s_keyring(self) -> None:
        if not self.keyring:
            return
        from ..ext import keyring as _kr
        kr = self._kr or _kr
        from .. import paths
        if not paths.file("vault.enc").exists():
            self.r.add("vault unlock", "skipped", "no vault yet (pacman-ai setup creates one)")
            return
        if kr.fetch() is not None:
            self.r.add("vault unlock", "skipped", "already remembered in your keyring")
            return
        if self.check_only:
            self.r.add("vault unlock", "would", "not remembered yet", "pacman-ai vault-remember")
            return
        if not self.sys.which("secret-tool"):
            self.r.add("vault unlock", "needs_you", "needs the keyring tool", "sudo apt install libsecret-tools, then: pacman-ai vault-remember")
            return
        ok, msg = (self._vault_remember or kr.remember_interactive)()
        self.r.add("vault unlock", "done" if ok else "failed", msg, "" if ok else "pacman-ai vault-remember")

    # 7 ------------------------------------------------------------------------------------------------
    def s_integrity(self) -> None:
        if self.check_only:
            return
        try:
            n = (self._integrity or _baseline)()
            self.r.add("file fingerprint", "done", f"{n} critical files recorded")
        except Exception as e:  # noqa: BLE001
            self.r.add("file fingerprint", "failed", str(e)[:120], "pacman-ai security --baseline")


def _baseline() -> int:
    from ..security.hardening import Integrity
    r = Integrity().baseline()
    return int(r) if isinstance(r, int) else len(r) if hasattr(r, "__len__") else 0


def run(cfg, args_yes=False, check=False, skip=None, keyring=False, vision=False, say=print) -> int:
    w = Wizard(cfg, yes=args_yes, check_only=check, skip=set(skip or []), keyring=keyring, vision=vision, say=say)
    say("\n  Pakman setup-all" + ("  (check only - nothing will be changed)" if check else ""))
    rep = w.go()
    say(rep.text())
    return 0 if rep.ok else 1
