"""Voice: wake word + speech-to-text (Vosk/Whisper, offline) and text-to-speech (bundled Piper neural voice, else the Windows SAPI voice).

Everything stays on your machine. One-command setup:   pacman-ai voice-setup
Then `/voice on` in the dashboard (or `pacman-ai config set voice.enabled true`). Say "Pakman" ... then your request.

Listening modes (say them any time): "start dictation" / "stop dictation" turns everything you say into a timestamped note file
(Pakman's notes folder); "stay awake for 10 minutes" / "go to sleep" removes the need for the wake word for a while (auto-expires, 30 min max).
Pakman only listens locally; nothing is recorded to disk except dictation you start yourself.

Hands-free conversation: after Pakman answers out loud it keeps listening for `voice.follow_up_secs` seconds, so you can
reply without saying the wake word again. Say "that's all", "thank you" or "never mind" to end the conversation early.
"""
from __future__ import annotations

import array
import collections
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

from .. import paths

_END_PHRASES = ("that's all", "thats all", "that is all", "thank you", "thanks", "never mind", "nevermind", "stop listening", "goodbye", "good bye", "dismissed")
_EMOJI = re.compile("[\U00010000-\U0010ffff☀-➿←-⇿⌀-⏿■-◿️]+")


def sapi_command(speed: float, volume: int, voice: str = "", pitch: int = 0) -> list[str]:
    """Speak stdin with the Windows built-in voice (System.Speech). Text arrives on stdin so quotes in it can never break the command.
    pitch (-10..10) is applied through SSML prosody (System.Speech supports it); the text is XML-escaped inside PowerShell."""
    rate = max(-10, min(10, round((speed - 1.0) * 10)))
    pitch = max(-10, min(10, int(pitch or 0)))
    if voice:
        pick = "try{$s.SelectVoice(" + "'" + voice.replace("'", "''") + "')}catch{};"
    else:   # no choice made: a British male voice if Windows has one (e.g. "Microsoft George"), then any British one
        pick = ("try{$vs=$s.GetInstalledVoices()|%{$_.VoiceInfo};$v=($vs|?{$_.Culture.Name -eq 'en-GB' -and $_.Gender -eq 'Male'}|select -First 1);"
                "if(-not $v){$v=($vs|?{$_.Culture.Name -eq 'en-GB'}|select -First 1)};if($v){$s.SelectVoice($v.Name)}}catch{};")
    script = ("[Console]::InputEncoding=[Text.Encoding]::UTF8;Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
              f"$s.Rate={rate};$s.Volume={max(0, min(100, int(volume)))};{pick}$t=[Console]::In.ReadToEnd();"
              + (f"if($t.Trim()){{$s.Speak($t)}}" if not pitch else
                 "if($t.Trim()){$x=[Security.SecurityElement]::Escape($t);$s.SpeakSsml(\"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' "
                 f"xml:lang='$($s.Voice.Culture.Name)'><prosody pitch='{pitch * 3:+d}%'>$x</prosody></speak>\")}}"))
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]


def piper_config(model: str) -> str | None:
    """Voice files downloaded today often carry a settings file written by Piper 1.5, whose phoneme map also lists
    diphthongs ("aɪ", "oʊ"...) as single symbols. The Piper program Pakman bundles rejects every sentence with
    '"aɪ" is not a single codepoint' and makes NO sound (found in the user's piper_error.log). It phonemizes those
    diphthongs as separate symbols anyway, so a copy of the settings without the multi-symbol entries is exactly what it
    needs. Returns the path of that cleaned copy (kept beside Pakman's data, the original is untouched), or None when the
    voice's own settings file is fine."""
    src = model + ".json"
    try:
        st = os.stat(src)
        with open(src, encoding="utf-8") as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return None
    pmap = conf.get("phoneme_id_map")
    if not isinstance(pmap, dict) or all(len(k) == 1 for k in pmap):
        return None
    conf["phoneme_id_map"] = {k: v for k, v in pmap.items() if len(k) == 1}
    out = paths.sub("voices_fixed") / (os.path.basename(model) + ".json")
    try:
        if not out.is_file() or out.stat().st_mtime < st.st_mtime:
            tmp = out.with_suffix(".tmp")
            tmp.write_text(json.dumps(conf, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, out)
    except OSError:
        return None
    return str(out)


def _spoken_name(path: str) -> str:
    """A path read aloud is just its last part ('orders.txt'), never the whole C:\\Users\\... trail."""
    name = re.split(r"[\\/]", path.rstrip("\\/.,;:"))[-1]
    return name if re.fullmatch(r"[\w .()-]{1,60}", name or "") else ""


def clean_for_speech(text: str, limit: int = 400) -> str:
    """Make text pleasant to hear: no markdown, URLs, code, emoji or giant dumps."""
    text = re.split(r"(?im)^\s*\**sources?\**:?\**\s*$", text, maxsplit=1)[0]          # never read the source list out
    text = re.sub(r"\[\[image:[^\]]+\]\]|\bSaved (?:as|to) \S+", " ", text)
    # verification details are for the screen: say THAT it was checked, not every window title and read-back
    text = re.sub(r"\bChecked:[^\n]*?\b(?:now (?:shows|contains|has) it)\.", "Checked it arrived.", text)
    text = re.sub(r"\s*\((?:read from:|into '|checked\b|left out its|opened \w+ first)[^()]*\)", "", text)
    text = re.sub(r";\s*afterwards '[^'\n]*' is in front\.?", ".", text)
    text = re.sub(r"\s+-\s+(?:Profile \d+\s+-\s+)?(?:Microsoft\W{0,2}\s*Edge|Google Chrome|Mozilla Firefox)\b", "", text)
    text = re.sub(r"(?m)^\s*[\[{].*[\"']\s*:.*$", " ", text)                           # a JSON line
    text = re.sub(r"```.*?```", " (code on screen) ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\(https?:[^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"(?:[A-Za-z]:\\|\\\\)[^\s'\"<>|]+", lambda m: " " + _spoken_name(m.group(0)) + re.search(r"[.,;:]*$", m.group(0)).group(0) + " ", text)   # C:\\Users\\...\\a.txt -> a.txt
    text = re.sub(r"\[\d+\]", "", text)                                                      # [1] citation marks
    text = re.sub(r"\b(?:I\s+)?(?:used|using|via|ran|called)\s+(?:the\s+)?`?(?:browser|image|fs|terminal|app|web|spotify|media|memory|system)\.[a-z_]{2,}`?(?:\s+tool)?[.,]?\s*(?:and\s+)?", "", text)
    text = re.sub(r"`?\b(?:browser|image|fs|terminal|app|calls|web|spotify|media|memory|system|desk|vision|dev|git|bg|learn|research|notes|phone|net|security|clipboard|window|kb|math|weather|schedule|task|agents?)\.[a-z_]{2,}\b`?", " ", text)
    text = _EMOJI.sub(" ", text)
    text = re.sub(r"[#*_`>|~\[\]{}]+", " ", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[:end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0]) + " The rest is on screen."


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    out, buf = [], ""
    for p in parts:                                     # merge tiny fragments so speech doesn't stutter
        buf = f"{buf} {p}".strip()
        if len(buf) >= 25:
            out.append(buf)
            buf = ""
    if buf:
        if out and len(buf) < 25:
            out[-1] += " " + buf
        else:
            out.append(buf)
    return out


def capture_utterance(read, recognizer, max_secs: float = 12.0, silence_secs: float = 1.2, speech_peak: int = 1500,
                      now=time.time, peak_of=None) -> str:
    """Listen until the person has spoken AND then gone quiet (push-to-talk). `read()` returns an audio chunk (b'' = no more audio),
    `recognizer` is a Vosk-style recogniser. Returns the recognised text ('' if nothing was said before max_secs)."""
    import struct

    def peak(data: bytes) -> int:
        n = len(data) // 2
        return max((abs(x) for x in struct.unpack("<" + "h" * n, data[:n * 2])), default=0) if n else 0
    peak_of = peak_of or peak
    start = now()
    spoke, last_voice = False, start
    while now() - start < max_secs:
        data = read()
        if not data:
            break
        recognizer.AcceptWaveform(data)
        t = now()
        if peak_of(data) >= speech_peak:
            spoke, last_voice = True, t
        elif spoke and t - last_voice >= silence_secs:
            break
    return json.loads(recognizer.FinalResult()).get("text", "").strip()


def rms_of(data: bytes) -> int:
    """Average loudness of a 16-bit mono chunk (steadier than the single loudest sample, so a click or a pop doesn't count as speech)."""
    n = len(data) // 2
    if n == 0:
        return 0
    arr = array.array("h")
    arr.frombytes(data[: n * 2])
    return int((sum(x * x for x in arr) / n) ** 0.5)


class BargeIn:
    """Voice-activity detection for talking OVER Pakman (barge-in).

    The microphone also hears Pakman's own voice from the speakers, and there is no echo cancellation, so "is it loud?" is not enough.
    Instead it keeps the loudest level of Pakman's OWN voice over the last ~1.5 s (`recent`) and fires when you are clearly and
    steadily louder than that: `ratio` times louder (and above an absolute `floor`) for `need_ms` of audio in a row. The first
    `warm_ms` of speech are ignored (the speakers haven't started yet and the room is settling). `sensitivity` 1-10 sets ratio, floor and
    how long you must speak: 10 reacts within about 0.15 s even over speakers, 1 needs a deliberate, loud interruption (headphones are best)."""

    def __init__(self, sensitivity: int = 6, chunk_ms: int = 50, ratio: float | None = None, floor: int | None = None, need_ms: int | None = None, warm_ms: int = 300):
        s = max(1, min(10, int(sensitivity)))
        self.ratio = ratio if ratio is not None else round(3.4 - 0.2 * s, 2)
        self.floor = floor if floor is not None else int(1500 - 110 * s)
        self.need = max(1, int((need_ms if need_ms is not None else 330 - 18 * s) / chunk_ms))
        self.warm = max(0, int(warm_ms / chunk_ms))
        self.keep = max(8, int(1500 / chunk_ms))
        self.reset()

    def reset(self) -> None:
        self._seen, self._hits = 0, 0
        self._recent: list[int] = []

    def feed(self, level: int) -> bool:
        """One chunk's loudness (rms), only while Pakman is speaking. True = you interrupted."""
        self._seen += 1
        base = max(self._recent) if self._recent else 0
        if self._seen <= self.warm:
            self._recent.append(level)
            return False
        if level > max(base * self.ratio, self.floor):
            self._hits += 1                       # your voice: don't let it raise the "own voice" baseline
            if self._hits >= self.need:
                self.reset()
                return True
        else:
            self._hits = max(0, self._hits - 1)
            self._recent.append(level)
            del self._recent[:-self.keep]
        return False

    @property
    def needed(self) -> int:
        return self.need


STOP_WORDS = ["stop", "wait", "cancel", "quiet", "enough", "hold on", "never mind", "shut up", "be quiet", "pac man stop", "pac man wait", "pac man cancel",
              "jarvis", "hey jarvis", "jarvis stop", "hey pac man"]   # calling its name while it talks also cuts it off (Pakman never says these)


class StopWatch:
    """Hears "stop" / "wait" / "cancel" WHILE Pakman is talking (the normal recogniser is deaf during speech so it doesn't transcribe itself).

    A tiny recogniser that only knows a handful of words runs on the microphone during speech; anything else is "[unk]". It must hear the
    same stop word in `need` consecutive audio chunks (~0.2 s) so a stray syllable in Pakman's own voice doesn't cut it off. Works best
    with headphones or a moderate speaker volume (a speaker right next to the mic can still confuse it - turn off with voice.stop_word)."""

    def __init__(self, recognizer, need: int = 2):
        self.rec, self.need, self._hits = recognizer, need, 0

    def reset(self) -> None:
        self._hits = 0
        try:
            self.rec.Reset()
        except Exception:  # noqa: BLE001
            pass

    def feed(self, data: bytes) -> bool:
        try:
            if self.rec.AcceptWaveform(data):
                text = json.loads(self.rec.Result()).get("text", "")
            else:
                text = json.loads(self.rec.PartialResult()).get("partial", "")
        except (ValueError, AttributeError):
            return False
        word = re.sub(r"^pac man ", "", normalize_wake_text(text).strip())
        if word in STOP_WORDS or normalize_wake_text(text).strip() in STOP_WORDS:
            self._hits += 1
            if self._hits >= self.need:
                self.reset()
                return True
        else:
            self._hits = 0
        return False


def wake_confident(result_json: str, min_conf: float) -> bool:
    """Vosk can attach a confidence to each recognised word. Reject a 'wake word' it was unsure about (TV, music, a similar word)."""
    try:
        words = json.loads(result_json).get("result") or []
    except (ValueError, AttributeError):
        return True
    confs = [float(w.get("conf", 1.0)) for w in words if isinstance(w, dict) and w.get("word") not in ("[unk]",)]
    return not confs or (sum(confs) / len(confs)) >= min_conf


_WAKE_NORM = re.compile(r"\b(?:pac|pack|pak|pec)[\s-]*(?:man|men|mon)\b")


def normalize_wake_text(text: str) -> str:
    """'Pack man' / 'pac-man' / 'pac men' (common mis-hearings) -> 'pac man'."""
    return _WAKE_NORM.sub("pac man", text.lower())


class Voice:
    def __init__(self, cfg, on_text, bus=None, notifier=None):
        self.cfg, self.on_text, self.bus, self.notifier = cfg, on_text, bus, notifier
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._speaking = threading.Event()
        self.aec = None                                 # echo canceller (interface/aec.py): hears you over Pakman's own voice
        if cfg.get("voice.echo_cancel", True):
            try:
                from .aec import EchoGuard
                self.aec = EchoGuard(parts=int(cfg.get("voice.echo_parts", 16)))
            except Exception:  # noqa: BLE001 - numpy missing or broken: barge-in simply works the old way
                self.aec = None
        self._procs: list[subprocess.Popen] = []
        self._proc_lock = threading.Lock()             # closes the spawn-vs-interrupt race
        self._q: queue.Queue = queue.Queue()
        self._speaker_lock = threading.Lock()          # serialises queue handoff with worker shutdown
        self._gen = 0                                   # bumped by shut_up() so queued sentences are dropped
        self._turn = 0                                  # bumped by shut_up() and by every new request: speech from an OLDER turn is dropped
        self._followup_until = 0.0
        self._tls = threading.local()               # who is speaking, for the thread that handles one request
        self._turn_spoken: list[str] = []            # what has been said aloud since your last request (for interruptions)
        self._turn_full: list[str] = []
        self._guest_until = 0.0
        self.stats: dict[str, int] = {}
        self._vp = None
        self._speaker: threading.Thread | None = None
        self.listening = False
        self._killed = False
        self.last_error = ""
        self.last_heard = ("", 0.0)                 # (what it last heard you say, when) - shown as a live caption
        self.fixer = None                                 # set by the app: interface/repair.VoiceFixer
        self.restarts = 0

    # ---------------------------------------------------------------- speech out
    def installed_voices(self) -> list[str]:
        return [os.path.basename(f)[:-5] for f in sorted(glob.glob(str(paths.home() / "voices" / "*.onnx")))]

    def piper_model(self) -> str | None:
        p = os.path.expanduser(self.cfg.get("voice.piper_model") or "")
        if p and os.path.isfile(p):
            return p
        want = (self.cfg.get("voice.piper_voice") or "").strip()
        if want:
            f = paths.home() / "voices" / (want if want.endswith(".onnx") else want + ".onnx")
            if f.is_file():
                return str(f)
        # No explicit choice: Pakman's own British voice first, then other voices with the wanted accent, then anything installed.
        # Whatever ends up speaking, voice_status() reports it when it isn't the British default (never a silent accent change).
        from .voiceprofile import DEFAULT_ACCENT, DEFAULT_VOICE, rank
        found = rank(glob.glob(str(paths.home() / "voices" / "*.onnx")), str(self.cfg.get("voice.default_voice", DEFAULT_VOICE) or DEFAULT_VOICE),
                     str(self.cfg.get("voice.accent", DEFAULT_ACCENT) or DEFAULT_ACCENT))
        return found[0] if found else None

    def _piper_bin(self) -> list[str] | None:
        from ..winapp.platform import bundled_piper
        b = bundled_piper()
        if b:
            return [b]
        if shutil.which("piper"):
            return ["piper"]
        try:
            import piper  # noqa: F401
            return [sys.executable, "-m", "piper"]
        except ImportError:
            return None

    def _style(self):
        """Personality/time-of-day/mood tuning (set by the app). Never allowed to break speech."""
        fn = getattr(self, "style_fn", None)
        try:
            return fn() if fn else None
        except Exception:  # noqa: BLE001
            return None

    def _player(self, rate: int, volume: float = 1.0) -> list[str] | None:
        from ..winapp.platform import helper_cmd       # our own player: picks the right speaker, never silently drops audio
        return helper_cmd("play", "--rate", str(rate), "--volume", f"{max(0.05, min(1.0, volume)):.2f}",
                          "--device", str(self.cfg.get("audio.output_device", "auto") or "auto"))

    def _model_rate(self, model: str) -> int:
        try:
            with open(model + ".json", encoding="utf-8") as f:
                return int(json.load(f)["audio"]["sample_rate"])
        except (OSError, KeyError, ValueError):
            return 22050

    piper_failures = 0                                  # Piper runs in a row that produced no sound (Windows)
    _piper_retry_at = 0.0                               # when a disabled Piper may be tried again
    _delivery = (None, None)                            # (generation, voiceprofile.Delivery) for what is being said now
    _announced = ""                                     # the last voice fallback reported to you (each one once)

    def _piper_log(self):
        """Piper's own error messages go to a file (they used to vanish), so 'why is it silent' has an answer."""
        try:
            f = open(paths.file("piper_error.log"), "ab")
            if f.tell() > 200_000:
                f.close()
                f = open(paths.file("piper_error.log"), "wb")
            return f
        except OSError:
            return subprocess.DEVNULL

    def engine(self) -> str:
        if self.cfg.get("voice.force_windows_voice", False):
            return "sapi"                                # you chose the built-in Windows voice (e.g. Piper can't be heard on your speakers)
        if self.piper_failures >= 2:
            if not self._piper_retry_at:
                self._piper_retry_at = time.time() + 300
            if time.time() < self._piper_retry_at:
                return "sapi"                            # Piper made no sound twice: the Windows voice always can...
            self.piper_failures = 1                      # ...and after 5 minutes Piper gets one more chance (one failure re-disables it)
        if self.piper_model() and self._piper_bin() and self._player(22050):
            return "piper"
        return "sapi"                                    # the built-in Windows voice: always there, so Pakman is never mute

    def _current_delivery(self):
        gen, d = self._delivery
        from .voiceprofile import PROFILES
        return d if d is not None and gen == getattr(self._tls, "speech_gen", self._gen) else PROFILES["normal"]

    _sapi_cache: tuple = (0.0, [])

    def sapi_voices(self) -> list[dict]:
        """Windows voices [{name, culture, gender}] (cached 10 min). Empty off Windows or when PowerShell can't answer."""
        t, cached = Voice._sapi_cache
        if cached and time.time() - t < 600:
            return cached
        out: list[dict] = []
        if os.name == "nt":
            try:
                from ..compat import CREATE_NO_WINDOW
                r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                                    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;Add-Type -AssemblyName System.Speech;"
                                    "@((New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()|%{$i=$_.VoiceInfo;"
                                    "@{name=$i.Name;culture=$i.Culture.Name;gender=[string]$i.Gender}})|ConvertTo-Json -Compress"],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=CREATE_NO_WINDOW)
                data = json.loads(r.stdout.strip() or "[]")
                out = [d for d in (data if isinstance(data, list) else [data]) if isinstance(d, dict)]
            except (OSError, subprocess.SubprocessError, ValueError):
                out = []
        Voice._sapi_cache = (time.time(), out)
        return out

    def sapi_choice(self) -> dict:
        """The Windows voice sapi_command() will use: your choice, else a British male, else any British voice, else the default."""
        vs = self.sapi_voices()
        want = str(self.cfg.get("voice.sapi_voice", "") or "")
        pick = next((v for v in vs if v.get("name") == want), None) if want else None
        pick = pick or next((v for v in vs if v.get("culture") == "en-GB" and v.get("gender") == "Male"), None) \
            or next((v for v in vs if v.get("culture") == "en-GB"), None) or (vs[0] if vs else None)
        return pick or {}

    def voice_status(self) -> dict:
        """Everything the Voice page shows: what speaks, in which accent, whether that is the British default, health and state."""
        from .voiceprofile import ACCENTS, DEFAULT_ACCENT, DEFAULT_VOICE, PROFILES, describe_choice
        eng = self.engine()
        model = self.piper_model()
        chose = bool((self.cfg.get("voice.piper_model") or "").strip() or (self.cfg.get("voice.piper_voice") or "").strip())
        accent = str(self.cfg.get("voice.accent", DEFAULT_ACCENT) or DEFAULT_ACCENT)
        default = str(self.cfg.get("voice.default_voice", DEFAULT_VOICE) or DEFAULT_VOICE)
        sc = self.sapi_choice() if eng == "sapi" else {}
        d = describe_choice(eng, model if eng == "piper" else None, chose, default, accent, sc.get("culture", ""), sc.get("name", ""))
        if eng == "sapi" and self.piper_failures >= 2:
            d["fallback"] = (f"The Piper voice made no sound twice, so the Windows voice is speaking until "
                             f"{time.strftime('%H:%M', time.localtime(self._piper_retry_at))}, then Piper is tried again. " + d["fallback"]).strip()
        elif eng == "sapi" and self.cfg.get("voice.force_windows_voice", False):
            d["note"], d["fallback"] = "You chose the built-in Windows voice. " + d["fallback"], ""
        installed = {os.path.basename(f)[:-5] for f in glob.glob(str(paths.home() / "voices" / "*.onnx"))}
        d.update({"default_voice": default, "default_installed": default in installed, "wanted_accent": ACCENTS.get(accent, accent),
                  "installed": sorted(installed), "delivery": str(self.cfg.get("voice.delivery", "auto") or "auto"),
                  "profiles": {k: p.label for k, p in PROFILES.items()},
                  "compute": "CPU (Piper voices run on the processor)" if eng == "piper" else "Windows speech service",
                  "pitch_supported": eng == "sapi", "last_error": self.last_error, "speaking": self.is_busy(), "listening": bool(self.listening),
                  "healthy": not self.last_error and not (eng == "sapi" and self.piper_failures >= 2)})
        return d

    def report_fallback(self) -> str:
        """Say ONCE (bus event + notification) when what speaks isn't the British default the owner expects; '' when all is well."""
        try:
            why = self.voice_status().get("fallback", "")
        except Exception:  # noqa: BLE001 - status must never break speech
            return ""
        if why and why != self._announced:
            self._announced = why
            if self.bus:
                self.bus.publish("voice_fallback", reason=why)
            if self.notifier:
                try:
                    self.notifier.send("Pakman's voice", why, "normal")
                except Exception:  # noqa: BLE001
                    pass
        return why

    def _tts_cmds(self, text: str) -> tuple[list[str], list[str] | None]:
        """Returns (command, player-or-None). With a player, the command's stdout is piped into it. The delivery profile of what is
        being said nudges pace, pauses, loudness and (Piper) expressiveness around the voice's own defaults - same voice, other mood."""
        eng = self.engine()
        dv = self._current_delivery()
        user_vol = max(0.05, min(1.0, float(self.cfg.get("voice.volume", 1.0) or 1.0) * dv.volume))
        if eng == "piper":
            model = self.piper_model()
            st = self._style()
            speed = max(0.5, min(2.0, float(self.cfg.get("voice.speed", 1.0) or 1.0) * (st.speed if st else 1.0) * dv.speed))
            pause = max(0.0, min(1.5, float(self.cfg.get("voice.pause", 0.14) or 0.0) * dv.pause))
            conf = piper_config(model)
            extra = []
            if dv.expressive != 1.0:
                from .voiceprofile import voice_inference
                extra = ["--noise_scale", f"{voice_inference(model).get('noise_scale', 0.667) * dv.expressive:.3f}"]
            return (self._piper_bin() + ["--model", model] + (["--config", conf] if conf else []) + ["--output-raw", "--length_scale", f"{1 / speed:.2f}",
                    "--sentence_silence", f"{pause:g}"] + extra,
                    self._player(self._model_rate(model), user_vol * (st.volume if st else 1.0)))
        st = self._style()
        if eng == "sapi":
            speed = max(0.5, min(2.0, float(self.cfg.get("voice.speed", 1.0) or 1.0) * (st.speed if st else 1.0) * dv.speed))
            return sapi_command(speed, int(100 * user_vol * (st.volume if st else 1.0)), str(self.cfg.get("voice.sapi_voice", "") or ""),
                                pitch=int(self.cfg.get("voice.pitch", 0) or 0)), None
        return [], None

    def _say_now(self, text: str) -> None:
        # The queue generation is the cancellation token for this exact utterance.
        # Never let an old sentence revive playback after shut_up() has advanced it.
        gen = getattr(self._tls, "speech_gen", self._gen)
        if gen != self._gen or self._stop.is_set():
            return
        cmd, player = self._tts_cmds(text)
        if not cmd or gen != self._gen or self._stop.is_set():
            return
        try:
            if player:
                tts = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._piper_log())
                if not self._register_procs([tts], gen):
                    return
                tee = self.aec is not None and self.engine() == "piper"
                play = subprocess.Popen(player, stdin=subprocess.PIPE if tee else tts.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if not self._register_procs([tts, play], gen):
                    return
                pump = None
                if tee:                                   # copy the audio on its way to the speakers: it is the reference the echo canceller subtracts
                    pump = threading.Thread(target=self._pump_audio, args=(tts, play, self._model_rate(self.piper_model() or "")), daemon=True, name="voice-pump")
                    pump.start()
                else:
                    tts.stdout.close()
                try:
                    tts.stdin.write(text.encode() + b"\n")
                    tts.stdin.close()
                except (BrokenPipeError, OSError):
                    pass
                play.wait(timeout=90)
                try:
                    tts.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                if not self._stopped_by_user() and (play.returncode not in (0, None) or tts.returncode not in (0, None)):
                    silent = play.returncode == 4 or tts.returncode not in (0, None)
                    self.last_error = ("the Piper voice made no sound (exit %s); switched to the Windows voice" % tts.returncode if silent
                                       else f"speaker helper failed (exit {play.returncode}); used the Windows voice instead")
                    if silent:
                        self.piper_failures += 1                 # twice in a row: stop using Piper for 5 minutes (engine() -> sapi)
                        if self.piper_failures >= 2:
                            self._piper_retry_at = time.time() + 300
                    if self.bus:
                        self.bus.publish("voice_fallback", reason=self.last_error)
                    self._say_sapi(text, gen)
                elif play.returncode == 0:
                    self.piper_failures = 0
            else:
                p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if not self._register_procs([p], gen):
                    return
                try:
                    p.stdin.write(text.encode("utf-8"))        # SAPI reads the text from stdin (no quoting problems); other engines ignore it
                    p.stdin.close()
                except (BrokenPipeError, OSError):
                    pass
                p.wait(timeout=90)
        except (OSError, subprocess.TimeoutExpired) as exc:
            # If Piper or its player cannot even start, use Windows SAPI instead.
            # A user interrupt must never trigger a fallback utterance.
            interrupted = gen != self._gen or self._stop.is_set()
            self._kill_procs()
            if player and not interrupted and gen == self._gen and not self._stop.is_set():
                self.piper_failures += 1
                if self.piper_failures >= 2:
                    self._piper_retry_at = time.time() + 300
                self.last_error = f"Piper/player could not start ({exc}); switched to the Windows voice"
                if self.bus:
                    self.bus.publish("voice_fallback", reason=self.last_error)
                self._say_sapi(text, gen)

    def _pump_audio(self, tts, play, rate: int) -> None:
        try:
            while True:
                chunk = tts.stdout.read1(4096)
                if not chunk:
                    break
                try:
                    self.aec.push_reference(chunk, rate)
                except Exception:  # noqa: BLE001 - the reference is a nicety; the audio must keep flowing
                    pass
                play.stdin.write(chunk)
                play.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            for f in (play.stdin, tts.stdout):
                try:
                    f.close()
                except (OSError, ValueError):
                    pass

    def _stopped_by_user(self) -> bool:
        return self._killed or self._stop.is_set()

    def _say_sapi(self, text: str, gen: int | None = None) -> None:
        gen = self._gen if gen is None else gen
        if gen != self._gen or self._stop.is_set():
            return
        # Keep the Windows fallback consistent with Piper: honour the user's speed,
        # voice-volume setting and the current time/mood style multiplier.
        try:
            st = self._style()
            dv = self._current_delivery()
            speed = float(self.cfg.get("voice.speed", 1.0) or 1.0) * (st.speed if st else 1.0) * dv.speed
            volume = float(self.cfg.get("voice.volume", 1.0) or 1.0) * (st.volume if st else 1.0) * dv.volume
            speed = max(0.5, min(2.0, speed))
            volume = max(0.05, min(1.0, volume))
            cmd = sapi_command(speed, int(100 * volume), str(self.cfg.get("voice.sapi_voice", "") or ""), pitch=int(self.cfg.get("voice.pitch", 0) or 0))
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not self._register_procs([p], gen):
                return
            p.stdin.write(text.encode("utf-8"))
            p.stdin.close()
            p.wait(timeout=90)
        except (OSError, subprocess.TimeoutExpired) as exc:
            # SAPI is the final fallback. Report its failure without recursively
            # trying SAPI again or referencing the Piper-only player variable.
            interrupted = gen != self._gen or self._stop.is_set()
            self._kill_procs()
            if not interrupted and gen == self._gen and not self._stop.is_set():
                self.last_error = f"Windows speech fallback failed ({exc})"
                if self.bus:
                    self.bus.publish("voice_fallback", reason=self.last_error)

    def _register_procs(self, procs: list[subprocess.Popen], gen: int) -> bool:
        """Publish spawned audio processes only if their utterance is still current.

        An interrupt can land between Popen() and assigning _procs. In that window
        shut_up() cannot see the child, so registration must re-check the generation
        and kill stale children before they can emit audio.
        """
        with self._proc_lock:
            if gen != self._gen or self._stop.is_set():
                for p in procs:
                    try:
                        if p.poll() is None:
                            p.kill()
                    except (OSError, AttributeError):
                        pass
                return False
            self._procs = list(procs)
            self._killed = False
            return True

    def _kill_procs(self) -> None:
        with self._proc_lock:
            self._killed = True
            for p in self._procs:
                try:
                    if p.poll() is None:
                        p.kill()
                except OSError:
                    pass

    def _speaker_loop(self) -> None:
        while True:
            try:
                gen, sentence, last, follow = self._q.get(timeout=30)
            except queue.Empty:
                # Do not lose a sentence queued at the exact moment the worker is
                # exiting. speak()/end_turn enqueue under this same lock.
                with self._speaker_lock:
                    if self._q.empty():
                        self._speaker = None
                        return
                continue
            if gen != self._gen:
                continue
            if sentence:                                # "" is the end-of-turn marker from end_turn(): nothing to say, only reopen listening
                if not self._speaking.is_set() and self.bus:
                    self.bus.publish("speaking", on=True)
                self._speaking.set()
                try:
                    self.now_saying = sentence
                    self._tls.speech_gen = gen
                    self._say_now(sentence)
                    if gen == self._gen and sentence not in self.ACKS:
                        self._turn_spoken.append(sentence)
                finally:
                    if self._q.empty():
                        self.now_saying = ""
                        time.sleep(0.2)                     # let the room echo die before listening again
                        self._speaking.clear()
                        if self.bus:
                            self.bus.publish("speaking", on=False)
            if last and follow and gen == self._gen:
                secs = self.followup_secs(self._last_spoken)
                if secs > 0 and self.listening:
                    self._followup_until = time.time() + secs

    _last_spoken = ""
    _last_queued = (None, "")
    now_saying = ""                     # the sentence being spoken right now (live captions)
    style_fn = None                     # set by the app: () -> core.style.Style
    presence_fn = None                  # set by the app: () -> True / False / None (at the desk?)
    on_features = None                  # set by the app: (text, audio) -> None, to read the tone of a request
    _ack_timer: threading.Timer | None = None

    def spoken_this_turn(self) -> str:
        """What Pakman has actually said out loud since your last request (so an interruption knows where it was cut off)."""
        return " ".join(self._turn_spoken)

    def turn_text(self) -> str:
        """Everything Pakman meant to say in answer to your last request."""
        return " ".join(self._turn_full)

    def wake_free_now(self) -> bool:
        """True while 'listen without the wake word at my desk' is on AND you are at the desk."""
        if not self.cfg.get("voice.wake_free", False):
            return False
        try:
            return bool(self.presence_fn and self.presence_fn() is True)
        except Exception:  # noqa: BLE001
            return False

    def wake_free_utterance(self) -> bool:
        """Did the request being handled on this thread arrive WITHOUT a wake word (so it must pass the crisp-command check)?"""
        return bool(getattr(self._tls, "wake_free", False))
    ACKS_ACT = ("On it.", "Right away.", "Sure thing.", "Doing that now.")
    ACKS_ASK = ("Let me think.", "Good question, one moment.", "Let me check.", "Hmm, one second.")
    ACKS_ANY = ("One moment.", "Working on it.", "Just a second.", "Checking.")
    ACKS = ACKS_ACT + ACKS_ASK + ACKS_ANY

    @classmethod
    def ack_kind(cls, text: str) -> tuple:
        """Which kind of 'I heard you' fits what was said: a command ('open...', 'play...') or a question ('why...', 'how...')."""
        t = (text or "").strip().lower()
        first = t.split()[0] if t.split() else ""
        if first in ("open", "play", "start", "launch", "search", "find", "make", "build", "create", "send", "write", "turn", "set", "close",
                     "take", "show", "go", "run", "put", "remind", "add", "delete", "download", "install", "look", "check", "fix", "pause", "stop"):
            return cls.ACKS_ACT
        if first in ("what", "what's", "why", "how", "who", "when", "where", "which", "is", "are", "can", "could", "do", "does", "explain", "tell", "should") or t.endswith("?"):
            return cls.ACKS_ASK
        return cls.ACKS_ANY

    def followup_secs(self, last_spoken: str = "") -> float:
        """How long to keep listening after speaking. A question gets a much longer window: you're expected to answer it."""
        base = float(self.cfg.get("voice.follow_up_secs", 8))
        if base > 0 and last_spoken.rstrip().endswith("?"):
            return max(base * 2.5, 20.0)
        return base

    def _cancel_ack(self) -> None:
        t, self._ack_timer = self._ack_timer, None
        if t:
            t.cancel()

    def _arm_ack(self, text: str = "") -> None:
        """If the answer takes longer than `voice.ack_after_secs`, say a short 'one moment' so you know it heard you."""
        after = float(self.cfg.get("voice.ack_after_secs", 1.4))
        if after <= 0 or self.engine() == "none":
            return
        self._cancel_ack()
        self._ack_n = getattr(self, "_ack_n", -1) + 1
        pool = self.ack_kind(text)
        self._ack_timer = threading.Timer(after, lambda: self.speak(pool[self._ack_n % len(pool)], follow=False, _ack=True))
        self._ack_timer.daemon = True
        self._ack_timer.start()

    def _speech_peak(self) -> int:
        """Loudness that counts as speech: your tuned `speech_peak`, scaled by the 'voice activity sensitivity' slider (1-10, 6 = as tuned)."""
        base = int(self.cfg.get("voice.speech_peak", 1500))
        return max(150, int(base * (1.6 - 0.1 * max(1, min(10, int(self.cfg.get("voice.vad_sensitivity", 6)))))))

    def turn_id(self) -> int:
        """Token for the request being answered now. Pass it to speak(turn=...): if you interrupt or ask something new, late text from the
        old answer (a slow model still writing) is silently dropped instead of being read out over your new request."""
        return self._turn

    def speak(self, text: str, follow: bool = True, _ack: bool = False, turn: int | None = None, delivery: str = "") -> None:
        """Queue text to be spoken, sentence by sentence (so speech starts quickly). follow=True re-opens the
        'no wake word needed' window afterwards. `delivery` hints a profile (e.g. 'urgent' for alerts); see voiceprofile.choose."""
        if turn is not None and turn != self._turn:
            return
        if not _ack:
            self._cancel_ack()
            self._last_spoken = text
            self._turn_full.append(text)
        st = self._style()
        from .voiceprofile import choose, load_lexicon, speakable
        from ..core.worklog import spoken as _ledger_spoken
        text = clean_for_speech(_ledger_spoken(text), int(st.max_chars if st else self.cfg.get("voice.max_spoken_chars", 400)))
        text = speakable(text, load_lexicon(self.cfg.get("voice.pronunciations", "")))
        sentences = split_sentences(text) if text else []
        if not sentences or self.engine() == "none":
            return
        self.report_fallback()
        with self._speaker_lock:
            if not _ack:
                self._delivery = (self._gen, choose(text, str(self.cfg.get("voice.delivery", "auto") or "auto"), delivery))
            for i, s in enumerate(sentences):
                key = (self._turn, s.strip().lower())
                if key == self._last_queued:                    # a streamed answer repeating its last sentence is never said twice
                    continue
                self._last_queued = key
                self._q.put((self._gen, s, i == len(sentences) - 1, follow))
            if not (self._speaker and self._speaker.is_alive()):
                self._speaker = threading.Thread(target=self._speaker_loop, name="tts", daemon=True)
                self._speaker.start()

    def is_busy(self) -> bool:
        return self._speaking.is_set() or not self._q.empty()

    def end_turn(self, turn: int | None = None) -> None:
        if turn is not None and turn != self._turn:
            return
        """The answer was spoken as it streamed in, so nothing is left to say - just reopen the 'no wake word needed' window afterwards."""
        self._cancel_ack()
        with self._speaker_lock:
            self._q.put((self._gen, "", True, True))
            if not (self._speaker and self._speaker.is_alive()):
                self._speaker = threading.Thread(target=self._speaker_loop, name="tts", daemon=True)
                self._speaker.start()

    def shut_up(self) -> None:
        self._cancel_ack()
        # Serialize cancellation with speak()/end_turn(): otherwise a fresh answer
        # can be enqueued after the generation changes but before the old queue is
        # drained, causing the cancellation to discard that new answer as well.
        with self._speaker_lock:
            self._gen += 1
            self._turn += 1
            try:                                        # drop everything still waiting to be said, not just the sentence being spoken
                while True:
                    self._q.get_nowait()
            except queue.Empty:
                pass
        self._followup_until = 0.0
        self._kill_procs()

    # ---------------------------------------------------------------- speech in
    def _model_path(self) -> str | None:
        p = self.cfg.get("voice.vosk_model") or ""
        if p and os.path.isdir(os.path.expanduser(p)):
            return os.path.expanduser(p)
        found = glob.glob(str(paths.home() / "models" / "vosk*")) + glob.glob(os.path.expanduser("~/vosk-model*"))
        return found[0] if found else None

    def check(self) -> tuple[bool, str]:
        problems = []
        try:
            import vosk  # noqa: F401
        except ImportError:
            problems.append("python package 'vosk' missing (run: pacman-ai voice-setup)")
        if not self._model_path():
            problems.append("no Vosk speech model found (run: pacman-ai voice-setup)")
        try:
            import sounddevice  # noqa: F401
        except Exception as e:  # noqa: BLE001
            problems.append(f"audio library missing ({e})")
        return (not problems), "; ".join(problems)

    def _recorder(self) -> list[str]:
        from .. import paths
        from ..winapp.platform import helper_cmd
        return helper_cmd("record", "--rate", "16000", "--device", str(self.cfg.get("audio.input_device", "auto") or "auto"),
                          "--gain", str(self.cfg.get("audio.mic_gain", "auto")), "--level-file", str(paths.file("mic_level.json")))

    def hear_test(self, secs: float = 6) -> tuple[str, int]:
        """Record a few seconds and return (what was understood, loudest sample). For tuning your mic/model: `pacman-ai voice-test`."""
        import struct
        ok, why = self.check()
        if not ok:
            raise RuntimeError(why)
        from vosk import KaldiRecognizer, Model
        import vosk
        vosk.SetLogLevel(-1)
        rec = KaldiRecognizer(Model(self._model_path()), 16000)
        p = subprocess.Popen(self._recorder(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        end, peak = time.time() + secs, 0
        try:
            while time.time() < end:
                data = p.stdout.read(4000)
                if not data:
                    break
                n = len(data) // 2
                peak = max(peak, max((abs(x) for x in struct.unpack("<" + "h" * n, data[:n * 2])), default=0))
                rec.AcceptWaveform(data)
        finally:
            p.kill()
        return json.loads(rec.FinalResult()).get("text", "").strip(), peak

    def listen_once(self, max_secs: float = 12.0, silence_secs: float | None = None) -> str:
        """Push-to-talk: record ONE request (no wake word needed) and return the text. Used by `pacman-ai ptt` and the window's mic button.
        `voice.stt_engine` = "vosk" (default, fast, offline) or "whisper" (much more accurate; needs faster-whisper or whisper.cpp,
        falls back to Vosk if it isn't installed)."""
        ok, why = self.check()
        if not ok:
            raise RuntimeError(why)
        silence_secs = float(silence_secs if silence_secs is not None else self.cfg.get("voice.silence_secs", 1.2))
        peak = self._speech_peak()
        if str(self.cfg.get("voice.stt_engine", "vosk")).lower() == "whisper":
            from ..computer.transcribe import Transcriber
            from ..security.voiceprint import capture_pcm
            from .voicetune import transcribe_pcm
            p = subprocess.Popen(self._recorder(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                pcm = capture_pcm(lambda: p.stdout.read(3200), max_secs, silence_secs, peak)
            finally:
                p.kill()
            if not pcm:
                return ""
            try:
                text, _eng = transcribe_pcm(pcm, Transcriber(self.cfg))
            except Exception:  # noqa: BLE001
                text = ""
            if text:
                return self.strip_wake(text).strip()
            # Whisper not installed / failed: fall through to Vosk on a fresh recording would lose the sentence, so transcribe what we have
            return self._vosk_text(pcm)
        import vosk
        from vosk import KaldiRecognizer, Model
        vosk.SetLogLevel(-1)
        rec = KaldiRecognizer(Model(self._model_path()), 16000)
        p = subprocess.Popen(self._recorder(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            return self.strip_wake(capture_utterance(lambda: p.stdout.read(3200), rec, max_secs, silence_secs, peak)).strip()
        finally:
            p.kill()

    def _vosk_text(self, pcm: bytes) -> str:
        import vosk
        from vosk import KaldiRecognizer, Model
        vosk.SetLogLevel(-1)
        rec = KaldiRecognizer(Model(self._model_path()), 16000)
        for i in range(0, len(pcm), 3200):
            rec.AcceptWaveform(pcm[i:i + 3200])
        return self.strip_wake(json.loads(rec.FinalResult()).get("text", "")).strip()

    # pure helpers (unit-tested; the audio loop below is not testable without a microphone)
    def wake_words(self) -> list[str]:
        ws = [w.lower() for w in self.cfg.get("voice.wake_words", ["pac man", "pacman"])]
        if ws == ["pac man", "pacman", "hey pac man"]:           # the old default: "Jarvis" works too now
            ws += ["jarvis", "hey jarvis"]
        return ws

    def is_wake(self, text: str) -> bool:
        text = normalize_wake_text(text)
        return any(w in text for w in self.wake_words())

    def strip_wake(self, text: str) -> str:
        text = normalize_wake_text(text.strip())
        for w in sorted(self.wake_words(), key=len, reverse=True):
            text = re.sub(rf"^(?:hey\s+)?{re.escape(w)}\b[ ,]*", "", text.strip())
        return text.strip()

    @staticmethod
    def is_end_phrase(text: str) -> bool:
        t = text.lower().strip(" .!,")
        t = re.sub(r"[ ,]+(?:pac ?man|please)$", "", t)
        return t in _END_PHRASES                 # whole utterance only, so "thanks, now open the file" stays a command

    def followup_active(self, now: float | None = None) -> bool:
        return (now or time.time()) < self._followup_until

    # ---- listening modes: dictation (everything you say becomes notes) and hot mic (no wake word for a while)
    dictation = False
    _hot_until = 0.0
    _NUM = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty".split())}
    _NUM.update({"fifteen": 15, "twenty": 20, "thirty": 30})

    def hot_active(self, now: float | None = None) -> bool:
        if self.cfg.get("voice.open_mic", False):                # always listening: no wake word (Voice page > open mic)
            return True
        return (now or time.time()) < self._hot_until

    def listen_now(self, secs: float = 20.0) -> None:
        """Take your next sentence without the wake word (used right after Pakman asks you a question)."""
        self._followup_until = time.time() + secs

    # ---- hold-to-talk (blueprint 64): while the hotkey is held, everything said is one request, pauses included
    _held = False
    _hold_new = False

    def hold_start(self) -> None:
        """The talk key went down and stayed down: stop talking, and listen until it comes up."""
        if self._speaking.is_set() or not self._q.empty():
            self.shut_up()
            self._speaking.clear()
        self._held = True
        self._hold_new = True
        if self.bus:
            self.bus.publish("voice_hold", state="down")

    def hold_end(self) -> None:
        """The talk key came up: what was said is taken now, without waiting for a pause."""
        self._held = False
        if self.bus:
            self.bus.publish("voice_hold", state="up")

    def set_hot(self, minutes: float) -> float:
        cap = float(self.cfg.get("voice.hot_max_minutes", 30))
        minutes = max(1.0, min(float(minutes), cap))
        self._hot_until = time.time() + minutes * 60
        return minutes

    def notes_file(self):
        d = paths.sub("notes")
        return d / f"dictation-{time.strftime('%Y-%m-%d')}.md"

    def dictate(self, text: str) -> None:
        with open(self.notes_file(), "a", encoding="utf-8") as f:
            f.write(f"- {time.strftime('%H:%M')} {text}\n")
        if self.bus:
            self.bus.publish("dictation", text=text)

    def route(self, text: str) -> str:
        """Decide what an utterance is. Returns: 'meta' (a listening-mode command, already handled), 'dictation' (saved as a note),
        'end' (end the conversation window) or 'command' (send to Pakman)."""
        t = text.lower().strip(" .!,")
        if re.match(r"^(?:start|begin)\s+(?:dictation|taking notes|notes)$|^take\s+(?:a\s+)?notes?$|^dictate$", t):
            self.dictation = True
            self.speak("Dictation on. Say stop dictation when you're done.", follow=False)
            return "meta"
        if re.match(r"^(?:stop|end|finish)\s+(?:dictation|dictating|notes|taking notes)$", t):
            was, self.dictation = self.dictation, False
            self.speak(f"Dictation off. Saved to {self.notes_file().name}." if was else "Dictation wasn't on.", follow=False)
            return "meta"
        m = re.match(r"^(?:stay awake|keep listening|stay on|listen)(?:\s+for\s+(\w+)\s+minutes?)?$", t)
        if m:
            raw = m.group(1) or "10"
            mins = self.set_hot(float(raw) if raw.isdigit() else self._NUM.get(raw, 10))
            self.speak(f"I'll keep listening for {int(mins)} minutes. Say go to sleep to stop.", follow=False)
            return "meta"
        if re.match(r"^(?:let'?s|lets)\s+(?:talk|chat|have a (?:conversation|chat))$|^conversation mode(?: on)?$|^talk to me$", t):
            mins = self.set_hot(float(self.cfg.get("voice.conversation_minutes", 10)))
            self.speak(f"Of course. I'm listening, no need to say my name for {int(mins)} minutes.", follow=False)
            return "meta"
        if re.match(r"^(?:go to sleep|stop listening|sleep mode|that's enough)$", t):
            self._hot_until = 0.0
            self._followup_until = 0.0
            self.speak("Going quiet.", follow=False)
            return "meta"
        if self.dictation:
            self.dictate(text)
            return "dictation"
        if self.is_end_phrase(text):
            return "end"
        if self.hot_active() and len(t.split()) < 2:
            return "meta"                                   # ignore stray one-word noises while the mic is hot
        return "command"

    _ears = None

    def ears(self):
        """The Whisper re-hearing (interface/stt.py), or None when it's off or not installed."""
        if self._ears is None:
            from .stt import WhisperEars
            self._ears = WhisperEars(self.cfg)
        e = self._ears
        return e if (e.wanted() and e.available()) else None

    def whisper_hint(self) -> str:
        """Words Whisper should expect: the wake words and the apps people ask for."""
        ww = ", ".join(w.title() for w in self.wake_words()[:3])
        return f"{ww}. Open Spotify, play music, pull up, YouTube, Chrome, Discord, weather, volume up, what am I looking at."

    def start(self) -> str:
        ok, why = self.check()
        if not ok:
            return f"voice input unavailable: {why}"
        if self._thread and self._thread.is_alive():
            if not self._stop.is_set():
                return "voice already listening"
            self._thread.join(5)                                # an old listener is still shutting down: let it finish first
            if self._thread.is_alive():
                self.last_error = "the old microphone stream didn't close in time; starting a new one anyway"
        self._stop.clear()
        self._thread = threading.Thread(target=self._supervise, name="voice", daemon=True)
        self._thread.start()
        if self.cfg.get("voice.warm_up", True):
            threading.Thread(target=self.warm_up, name="voice-warm", daemon=True).start()
            threading.Thread(target=lambda: self.ears() and self.ears().warm_up(), name="whisper-warm", daemon=True).start()
        return f"🎤 voice on ({self.engine()} voice) - say \"Pakman\" then your request"

    def warm_up(self) -> bool:
        """Say a silent line once so the voice model is already in memory when the first real answer comes (otherwise that one is slow).
        Output is thrown away: nothing is played. Returns whether it ran."""
        try:
            if self.engine() != "piper":
                return False
            cmd, _player = self._tts_cmds("ready")
            if not cmd:
                return False
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                p.communicate(b"Ready.\n", timeout=25)
            except subprocess.TimeoutExpired:
                p.kill()
            return True
        except Exception:  # noqa: BLE001 - warming up is a nicety, never a failure
            return False

    def _supervise(self) -> None:
        """Keep the ears alive: if the microphone stream ends or anything crashes, say so, wait, and start again (with a growing pause)."""
        delay = 2.0
        me = threading.current_thread()
        while not self._stop.is_set() and self._thread is me:     # a newer start() owns the mic now: this old one bows out
            t0 = time.time()
            try:
                self._loop()
                reason = "the microphone stream ended"
            except Exception as e:  # noqa: BLE001
                reason = f"{type(e).__name__}: {e}"
            if self._stop.is_set() or self._thread is not me:
                return
            self.listening = False
            self.last_error = f"voice stopped ({reason}); restarting"
            self.restarts += 1
            if self.bus:
                self.bus.publish("voice_error", reason=reason, restarts=self.restarts)
            delay = 2.0 if time.time() - t0 > 60 else min(60.0, delay * 2)         # it ran fine for a while: reset the pause
            self._stop.wait(delay)

    def stop(self, wait: float = 4.0) -> None:
        """Stop listening AND wait until the old listener has really finished, so an immediate start() works
        (a restart used to find the old thread still closing, say "already listening", and leave the mic off for good)."""
        self._stop.set()
        self.shut_up()
        rec = getattr(self, "_rec", None)
        if rec is not None:
            try:
                if rec.poll() is None:
                    rec.kill()                                  # unblocks the read in _loop right away
            except OSError:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(wait)
        self.listening = False

    # ---- whose voice is it? (see security/voiceprint.py: a convenience filter, not security)
    def voiceprint(self):
        if self._vp is None:
            from ..security.voiceprint import VoicePrint
            self._vp = VoicePrint()
        return self._vp

    def speaker_mode(self) -> str:
        m = str(self.cfg.get("voice.speaker_mode", "off")).lower()
        return m if m in ("soft", "strict") else "off"

    def guest_mode_on(self) -> bool:
        return time.time() < self._guest_until

    def set_guest(self, minutes: float) -> str:
        """Let other voices in as limited guests for a while (in strict mode they're otherwise ignored). minutes<=0 turns it off."""
        if minutes <= 0:
            self._guest_until = 0.0
            return "Guest mode off."
        self._guest_until = time.time() + minutes * 60
        return (f"Guest mode on for {minutes:.0f} minutes: other voices can ask for the time, volume, music and stop - nothing else. "
                "Say 'guest mode off' to end it early.")

    def speaker(self) -> str:
        """'owner' or 'guest' for the request being handled on THIS thread."""
        return getattr(self._tls, "who", "owner")

    def identify(self, pcm: bytes, text: str) -> tuple[str, str]:
        from ..security.voiceprint import classify
        return classify(self.voiceprint(), self.speaker_mode(), float(self.cfg.get("voice.speaker_strictness", 1.0)), pcm, text, self.guest_mode_on())

    def ignore(self, text: str, why: str) -> None:
        """An utterance that isn't a request (room noise, a lone 'the'): nothing is shown, nothing is said, nothing is cancelled."""
        self._cancel_ack()
        self.stats["noise_ignored"] = self.stats.get("noise_ignored", 0) + 1
        if self.bus:
            self.bus.publish("voice_ignored", text=str(text)[:80], why=why)

    @staticmethod
    def _intent(text: str):
        try:
            from ..core import offline
            return offline.intent(text)
        except Exception:  # noqa: BLE001
            return None

    def _dispatch(self, text: str, who: str = "owner", audio: bytes = b"", wake_free: bool = False, words=None) -> None:
        from .noisegate import collapse_repeats, verdict
        text = collapse_repeats(text)
        if not (audio and self.ears() is not None):         # no better ears coming: judge Vosk's words now. With Whisper, wait for
            keep, why = verdict(text, self._intent)         # it - Vosk's "an air drops" may really be "open spotify"
            if not keep and not self.fixer_waiting():
                self.ignore(text, why)
                return
        self._turn += 1
        self._turn_spoken, self._turn_full = [], []

        def run():
            nonlocal text, words
            self._tls.who = who
            ears = self.ears() if audio else None
            heard = ""
            if ears is not None:
                try:                                    # Whisper re-hears the finished request (here, so the mic loop never waits): far fewer "An air drops."
                    better = ears.hear(audio, self.whisper_hint())
                    heard = getattr(ears, "last_verdict", "") or ""
                    if better:
                        from .stt import pick
                        picked = collapse_repeats(self.strip_wake(pick(text, better)).strip())
                        if picked and picked != text:
                            self.stats["whisper_fixed"] = self.stats.get("whisper_fixed", 0) + 1
                            text, words = picked, None   # Vosk's per-word confidences no longer apply
                except Exception as e:  # noqa: BLE001 - better ears are a bonus; Vosk's text still works
                    self.last_error = f"Whisper: {e}"[:200]
            keep, why = verdict(text, self._intent, heard)   # Whisper was sure nobody spoke: Vosk's guess is dropped too
            if not keep and not self.fixer_waiting():
                self.ignore(text, why)
                return
            if self.bus:                                  # shown ONCE, after the better ears: what was really said
                self.bus.publish("voice_heard", text=text, speaker=who)
            self._arm_ack(text)
            if who == "owner" and self.cfg.get("voice.disfluency", True):
                try:                                              # "um, open open chrome, no wait, firefox" -> "open firefox"
                    from .disfluency import clean
                    cleaned = clean(text)
                    if cleaned != text:
                        text, words = cleaned, None               # the word-by-word confidences no longer line up
                except Exception:  # noqa: BLE001
                    pass
            fx = self.fixer
            if fx is not None and who == "owner":
                try:
                    reply = fx.pending_reply(text)               # "yes"/"no" to "did you say ...?"
                    if reply is not None:
                        if not reply:
                            self._cancel_ack()
                            self.speak("Okay. Say it again when you're ready.", follow=True)
                            return
                        text = reply
                    else:
                        fixed = fx.correction(text)                # "no, I said open firefox"
                        out = fx.process(fixed if fixed else text, None if fixed else words, b"" if fixed else audio)
                        text = out.text
                        if not out.unsure:
                            from .understand import punctuate
                            text = punctuate(text)
                        if out.unsure:
                            self._cancel_ack()
                            if self.bus:
                                self.bus.publish("voice_unsure", text=out.text)
                            self.speak(out.question, follow=True)
                            return
                except Exception as e:  # noqa: BLE001 - hearing repair must never stop Pakman from hearing you
                    self.last_error = f"voice repair failed: {e}"
            self._tls.wake_free = wake_free
            if self.on_features and who == "owner":
                t = threading.Thread(target=self._features_safely, args=(text, audio), daemon=True)
                t.start()
                t.join(0.4)                               # read the tone first, but never hold up your request for more than a moment
            self.last_heard = (text, time.time())
            self.on_text(text)
        threading.Thread(target=run, daemon=True).start()

    def fixer_waiting(self) -> bool:
        """Pakman just asked 'did you say ...?': a short 'yes'/'no' is the answer, so the noise gate lets it through."""
        fx = self.fixer
        try:
            pending = getattr(fx, "pending", None) if fx is not None else None
            return bool(pending) and getattr(fx, "now", time.time)() - float(pending[1]) <= 30
        except Exception:  # noqa: BLE001
            return False

    def _features_safely(self, text: str, audio: bytes) -> None:
        try:
            self.on_features(text, audio)
        except Exception:  # noqa: BLE001 - tone reading is a nicety
            pass

    def _loop(self) -> None:
        import struct
        from vosk import KaldiRecognizer, Model
        import vosk
        vosk.SetLogLevel(-1)
        model = Model(self._model_path())
        wake_rec = KaldiRecognizer(model, 16000, json.dumps(self.wake_words() + ["[unk]"]))
        wake_rec.SetWords(True)
        cmd_rec = KaldiRecognizer(model, 16000)
        try:
            cmd_rec.SetWords(True)                             # per-word confidence: lets Pakman tell "heard clearly" from "guessed"
        except Exception:  # noqa: BLE001
            pass
        # (created ONCE and Reset() per command: building one per utterance was a visible delay
        rec = subprocess.Popen(self._recorder(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._rec = rec
        self.listening = True
        mode, deadline = "wake", 0.0
        carry, holds = "", 0
        hold_utt = False                                       # this request is a hold-to-talk one
        hold_max = float(self.cfg.get("voice.hold_max_secs", 60))
        gain = None
        if self.cfg.get("voice.auto_gain", True):
            from .agc import MicGain
            gain = MicGain()
        cmd_buf = bytearray()                                  # this request's audio, for the speaker check
        chunk = int(self.cfg.get("voice.chunk_bytes", 1600))     # 50 ms of audio: fast endpointing, and an interruption is noticed within ~0.2 s
        chunk_ms = chunk // 32
        barge = BargeIn(int(self.cfg.get("voice.interrupt_sensitivity", 6)), chunk_ms)
        recent_chunks: collections.deque = collections.deque(maxlen=barge.needed + 3)
        min_conf = float(self.cfg.get("voice.wake_confidence", 0.5))
        use_barge = bool(self.cfg.get("voice.barge_in", True))
        stopw = StopWatch(KaldiRecognizer(model, 16000, json.dumps(STOP_WORDS + ["[unk]"]))) if self.cfg.get("voice.stop_word", True) else None
        me = threading.current_thread()
        try:
            while not self._stop.is_set() and (self._thread is me or self._thread is None):
                data = rec.stdout.read(chunk)
                if not data:
                    break
                if gain is not None:
                    data = gain.apply(data)                         # a quiet microphone is brought up to a healthy level
                tap = self._tap
                if tap is not None:                                 # someone (voice enrolment) is borrowing the microphone stream
                    tap(data)
                    continue
                if self._hold_new:                                  # the talk key is down: this is one request until it's up
                    self._hold_new = False
                    if mode != "command":                           # (already listening after the key press: keep those words)
                        cmd_rec.Reset()
                        cmd_buf.clear()
                        carry = ""
                    mode, deadline, hold_utt, holds = "command", time.time() + hold_max, True, 0
                    self._followup_from_window = False
                if self._speaking.is_set() or not self._q.empty():
                    if self.aec is not None:
                        try:
                            data = self.aec.clean(data)       # Pakman's own voice taken out of what the microphone heard
                        except Exception:  # noqa: BLE001
                            pass
                    if stopw is not None and stopw.feed(data):            # you said "stop": be quiet, drop the request, listen
                        self.shut_up()
                        self._speaking.clear()
                        cmd_rec.Reset()
                        cmd_buf.clear()
                        mode, deadline = "command", time.time() + 9
                        self._followup_from_window = False
                        if self.bus:
                            self.bus.publish("voice_stop")
                        continue
                    if use_barge and mode == "wake":
                        recent_chunks.append(data)
                        if barge.feed(rms_of(data)):          # you talked over Pakman: stop talking at once and listen
                            heard_first = list(recent_chunks)            # the first words of your interruption were already spoken: keep them
                            recent_chunks.clear()
                            self.shut_up()
                            self._speaking.clear()
                            cmd_rec.Reset()
                            cmd_buf.clear()
                            mode, deadline = "command", time.time() + 9
                            self._followup_from_window = False
                            self.stats["barge_ins"] = self.stats.get("barge_ins", 0) + 1
                            if self.bus:
                                self.bus.publish("voice_barge_in")
                            joined = b"".join(heard_first)
                            cmd_rec.AcceptWaveform(joined)            # one call: the recogniser gets your first words, not a chopped-up stream
                            cmd_buf.extend(joined)
                    continue                                  # otherwise: don't transcribe our own voice
                barge.reset()
                recent_chunks.clear()
                if mode == "wake":
                    wf = self.wake_free_now()
                    if self.dictation or self.hot_active() or self.followup_active() or wf:   # no wake word needed right now
                        self._wf_utt = wf and not (self.dictation or self.hot_active() or self.followup_active())
                        cmd_rec.Reset()
                        cmd_buf.clear()
                        mode, deadline = "command", time.time() + 9
                        self._followup_from_window = True
                        continue
                    if wake_rec.AcceptWaveform(data):
                        raw = wake_rec.Result()
                        text = json.loads(raw).get("text", "")
                        if self.is_wake(text) and wake_confident(raw, min_conf):
                            if self.bus:
                                self.bus.publish("voice_wake")
                            self._chime()
                            self._wf_utt = False
                            cmd_rec.Reset()
                            cmd_buf.clear()
                            mode, deadline = "command", time.time() + 9
                            self._followup_from_window = False
                else:
                    if len(cmd_buf) < 640000:
                        cmd_buf += data
                    done = cmd_rec.AcceptWaveform(data)
                    timeout = time.time() > deadline
                    if hold_utt and self._held and not timeout:
                        if done:                                    # a pause while the key is held: keep the words, keep listening
                            piece = self.strip_wake(json.loads(cmd_rec.Result()).get("text", "").strip())
                            if piece:
                                carry = (carry + " " + piece).strip()
                        continue
                    released = hold_utt                             # the key came up (or the hold hit its limit): take it now
                    if done or timeout or released:
                        res = json.loads(cmd_rec.Result() if done else cmd_rec.FinalResult())
                        text = res.get("text", "").strip()
                        words = res.get("result") or []
                        text = self.strip_wake(text)
                        if carry:                                   # you trailed off earlier and kept going: join the two halves
                            text, words = (carry + " " + text).strip(), []
                            carry = ""
                        if text and holds < 2 and not timeout and not hold_utt and self.cfg.get("voice.wait_for_finish", True):
                            from .disfluency import is_unfinished
                            if is_unfinished(text):                 # "open the..." / "remind me to um": give you a moment instead of acting on half a sentence
                                carry, holds = text, holds + 1
                                cmd_rec.Reset()
                                deadline = time.time() + 3.5
                                if self.bus:
                                    self.bus.publish("voice_waiting", text=text)
                                continue
                        if timeout and carry:
                            text, carry = (carry + " " + text).strip(), ""
                        holds = 0
                        hold_utt = False
                        mode = "wake"
                        wake_rec.Reset()
                        who = "owner"
                        if text and self.speaker_mode() != "off":
                            who, why = self.identify(bytes(cmd_buf), text)
                            if who == "owner" and self.cfg.get("voice.speaker_adapt", False) and self.voiceprint() is not None:
                                try:
                                    self.voiceprint().adapt(bytes(cmd_buf))
                                except Exception:  # noqa: BLE001
                                    pass
                            if who == "ignore":                  # another voice (strict mode): act as if nothing was said
                                if self.bus:
                                    self.bus.publish("voice_rejected", why=why)
                                cmd_buf.clear()
                                continue
                        audio = bytes(cmd_buf)
                        cmd_buf.clear()
                        if who == "guest":                       # guests never switch listening modes or take dictation
                            kind = "command" if text else "none"
                        else:
                            kind = self.route(text) if text else "none"
                        if kind == "end":
                            self._followup_until = 0.0
                            self.speak("Very good.", follow=False)
                        elif kind == "command":
                            self._followup_until = 0.0     # re-armed after the next spoken answer
                            self._dispatch(text, who, audio, wake_free=self._wf_utt, words=words)
                        elif kind == "none" and self._followup_from_window:
                            self._followup_until = 0.0     # silence for the whole window: back to wake word
        finally:
            rec.kill()
            if self._thread is me or self._thread is None:
                self.listening = False

    _followup_from_window = False
    _wf_utt = False
    _tap = None

    def record_sentence(self, max_secs: float = 10.0, silence_secs: float = 1.0, wait_idle: float = 20.0) -> bytes:
        """Borrow the running microphone stream for ONE sentence (two programs can't both record from the same device). Waits until Pakman
        has finished talking, then returns the raw 16-bit 16 kHz audio of the next thing you say ('' if you said nothing)."""
        import queue
        from ..security.voiceprint import capture_pcm
        t_end = time.time() + wait_idle
        while (self._speaking.is_set() or not self._q.empty()) and time.time() < t_end:
            time.sleep(0.1)
        time.sleep(0.4)                                             # let the room go quiet
        q: queue.Queue = queue.Queue()
        self._tap = q.put

        def read():
            try:
                return q.get(timeout=2.0)
            except queue.Empty:
                return b""
        try:
            return capture_pcm(read, max_secs, silence_secs, self._speech_peak())
        finally:
            self._tap = None

    def _chime(self) -> None:
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_OK)
        except Exception:  # noqa: BLE001
            pass
