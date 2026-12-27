"""Configuration system: JSON file with defaults, dotted get/set, atomic saves."""
from __future__ import annotations

import tempfile

import copy
import json
import os
import threading
from pathlib import Path

from . import paths

# Windows 10/11 is the only supported product platform. Keep security and scan defaults
# aligned with the real per-user locations used by the installer and runtime.
_USER_PROFILE = Path.home()
_ROAMING_APP_DATA = Path(os.environ.get("APPDATA") or (_USER_PROFILE / "AppData" / "Roaming"))
_LOCAL_APP_DATA = Path(os.environ.get("LOCALAPPDATA") or (_USER_PROFILE / "AppData" / "Local"))
_TEMP_DIR = Path(os.environ.get("TEMP") or (_LOCAL_APP_DATA / "Temp"))
_PAKMAN_DATA = _ROAMING_APP_DATA / "PacMan"


def _outside_profile(p: str) -> list[str]:
    try:
        Path(p).resolve().relative_to(_USER_PROFILE.resolve())
        return []
    except ValueError:
        return [p]


_TEMP_ROOT = _outside_profile(tempfile.gettempdir())

DEFAULTS: dict = {
    "name": "Pakman",
    "user_name": "",
    "brain": {
        "mode": "auto",                      # auto (local models) | local | hybrid (local first, cloud for harder tasks) | cloud
        "providers": {},                     # per catalog provider (core/catalog.py): {"deepseek": {"model": "...", "enabled": true}}
        "routes": {},                        # task -> "provider[:model]", e.g. {"code": "deepseek:deepseek-v4-pro", "general": "ollama"}
        "agent_routes": {},                  # specialist agent role -> "provider[:model]", e.g. {"software_engineer": "anthropic"}
        "cloud_budget_usd_day": 1.0,         # cloud spending stops for the day at this estimate (0 = no limit)
        "cloud_budget_usd_month": 0.0,       # cloud spending stops for the calendar month at this estimate (0 = no limit)
        "unpriced_usd_per_mtok": [5.0, 25.0],  # cost assumed for a cloud model with no known price (in, out per 1M tokens), so budgets still hold
        "cloud_share_context": False,        # False: cloud providers never see your memories, documents, goals or PC details
        "prices": {},                        # your own price overrides: {"provider:model": [usd_per_1M_in, usd_per_1M_out]}
        "preferred_provider": "auto",       # auto | ollama | openai_compatible | anthropic_fast | anthropic
        "agent_profile": "balanced",       # balanced | research | coding; inspired by OpenJarvis's named agent presets
        "allow_paid_calls": False,            # remote providers need a deliberate cloud-mode selection and this explicit opt-in
        "ollama_url": "http://127.0.0.1:11434",
        "ollama_model": "llama3.1:8b",
        "openai_compatible_url": "http://127.0.0.1:1234/v1",
        "openai_compatible_model": "",
        "openai_compatible_key_name": "openai_compatible_api_key",
        "openai_compatible_vision": False,
        "openai_url": "https://api.openai.com/v1",
        "openai_model": "",
        "openai_key_name": "openai_api_key",
        "openai_vision": False,
        "gemini_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini_model": "",
        "gemini_key_name": "gemini_api_key",
        "gemini_vision": False,
        "auto_download": False,               # never download a model without your consent: the AI model page offers it with one click
        "base_model": "",                  # the open model your 'pacman' model is built on
        "num_ctx": 8192,                   # context window sent to Ollama (needs ~1-3 GB extra RAM); raise to 16384+ if you have the memory
        "keep_alive": "24h",               # keep the model loaded on the GPU all day so replies never wait for a reload
        "ollama_vision_model": "llava",
        "cloud_model": "claude-sonnet-5-5",
        "cloud_fast_model": "claude-haiku-5-5",
        "anthropic_key_name": "anthropic_api_key",
        "max_tokens": 2048,
        "temperature": 0.3,
        "timeout": 120,
        "context_chars": 16000,
        "max_steps": 14,
        "max_cloud_calls_per_day": 500,
        "auto_model": False,               # True = pick a different INSTALLED model per task. Off by default: swapping models reloads gigabytes every time. Vision still switches when needed.
        "fast_path": True,                 # simple commands (time, volume, music, math, open app...) run instantly without the model
        "direct_answer": True,             # a short tool result is the answer; no second model call to read it back
        "max_tools": 16,                   # tools shown to the model per request (fewer = faster prompt evaluation)
        "max_tokens_quick": 600,           # reply cap for simple requests
        "smalltalk": True,                 # hello / thanks / how are you / who are you / jokes are answered instantly, without the model
        "lean_prompt": True,               # plain questions get a small prompt (no knowledge base, recipes, goals; 6 tools): several times faster to start answering
        "lean_tools": 6, "max_tokens_lean": 300,
        "auto_fast": True,                 # use a small installed model (<= 4B, e.g. llama3.2:3b) for plain chat if you have one
        "fast_model": "", "fast_num_ctx": 4096,
        "auto_strong": True,               # HARD tasks use a bigger installed model only when it fits in this PC's GPU memory (core/hardware)
        "hard_model": "",                  # or name the model for hard tasks yourself
        "openai_compatible_stream_usage": False,  # ask a custom endpoint for token counts while streaming (only if it supports stream_options)
        "prewarm": True,
        "verify_actions": True,            # after an action, check it really happened before claiming success                   # load the models into memory when Pakman starts
        "native_tools": True,              # structured tool calling for local models that support it (JSON protocol is the fallback)
    },
    "security": {
        "check_downloads": True,                 # check each finished download locally and warn only when it needs a look
        "autonomy": "balanced",              # cautious | balanced | autonomous
        "approval_timeout": 120,
        "fs_roots": [str(_USER_PROFILE)] + _TEMP_ROOT,   # + %TEMP% only when it is redirected outside the profile
        "protected_paths": [str(_USER_PROFILE / ".ssh"), str(_USER_PROFILE / ".gnupg"),
                            str(_PAKMAN_DATA / "vault.enc"), str(_PAKMAN_DATA / "audit.log"),
                            str(_PAKMAN_DATA / "config.json")],
        "scan_paths": [str(_TEMP_DIR), str(_USER_PROFILE / "Downloads"), str(_USER_PROFILE)],
        "monitor_interval": 3,
        "file_scan_interval": 900,
        "integrity_interval": 3600,
        "alert_cooldown": 300,
        "notify_min_severity": "high",
    },
    "permissions": {},
    "notify": {"enabled": True},
    "automation": {"tick": 1.0, "trigger_poll": 5.0},
    "calendar": {"sources": [], "alert_minutes": 15, "allow_private": False},
    "mail": {"imap_host": "", "imap_port": 993, "user": "", "local_only": True, "smtp_host": "", "smtp_port": 465},
    "mode": {"current": "normal"},
    "backup": {"auto": True, "keep": 7, "copy_to": ""},
    "digest": {"weekly": True, "weekly_day": 0, "last_weekly": ""},
    "crm": {"followup_days": 7, "stale_days": 21},
    "style": {"formality": 4, "humor": 3, "verbosity": 5, "auto_time": True, "auto_mood": True, "night_start": "22:00", "night_end": "06:00",
              "morning_end": "09:00", "night_volume": 0.6},
    "mood": {"enabled": True, "audio": True, "min_confidence": 0.5, "baseline_frozen": False},      # tone hint: local, labels only, 14 days
    "dialog": {"enabled": True, "ttl_minutes": 30, "interrupt_secs": 25},                         # follow-ups: "send that to him", "no, the other one"
    "nudges": {"stuck": True, "stuck_minutes": 10, "breaks": True, "break_after_minutes": 110, "mute_after": 4},
    "presence": {"enabled": True, "camera": False, "camera_secs": 20, "desk_secs": 120, "break_idle_secs": 300, "interval": 30},
    "autopilot": {"max_steps": 30, "max_minutes": 20, "max_checkpoints": 25},
    "messaging": {"kdeconnect_device": ""},
    "news": {"feeds": [], "allow_private": False},
    "companion": {"local_only": True},                # talk-mode replies come from a model on YOUR PC only (set false to allow Claude API)
    "downloads": {"max_mb": 200},
    "shopping": {"monthly_limit": 0},                # dollars; 0 = no limit. Pakman never places orders itself.
    "money": {"skills": [], "opportunity_queries": []},   # e.g. skills ["python","video editing"]
    "proactive": {"enabled": True, "max_per_day": 6},
    "knowledge": {"watch_paths": []},                # folders Pakman keeps re-reading, e.g. ["~/Documents/notes", "~/school"]
    "school": {"canvas_url": "", "allow_private": False},
    "screen_agent": {"max_steps": 40, "pause_on_user_input": True, "takeover_move_px": 40, "allow_terminal": False, "use_accessibility": True, "stuck_after": 5,
                     "local_only": True},                 # desktop-control screenshots go to a vision model on THIS PC only (blueprint 82/88)
    "persona": {"address": "", "style": "pakman", "language": ""},   # language: reply in this language ("" = English)       # how Pakman addresses you ("sir", "boss", your name...)
    "briefing": {"on_start": True, "speak_on_start": True, "morning": "wake", "morning_time": "07:30", "weather_location": "", "news": False, "mail": True},
    "evolve": {"enabled": True, "tune": True, "study": True, "code": True, "auto_apply": False,
               "interval_minutes": 30, "max_proposals_per_day": 3},
    "voice": {
        "enabled": False,
        "wake_words": ["pac man", "pacman", "hey pac man", "hey pakman"],
        "vosk_model": "",                    # path to an unpacked Vosk model directory
        "speak_replies": True,
        "piper_model": "",                   # path to a Piper .onnx voice (much nicer than the Windows SAPI voice); auto-detected in %APPDATA%\\PacMan\\voices
        "rate": 165,                         # base speaking rate (words per minute; SAPI is scaled from this)
        "follow_up_secs": 8,
        "hot_max_minutes": 30,                 # after answering, keep listening this long without needing the wake word
        "max_spoken_chars": 280,
        "min_command_conf": 0.6, "second_opinion": True, "confirm_unsure": True,   # smarter ears (interface/repair.py)
        "sapi_voice": "",                    # Windows built-in voice name (blank = the Windows default)
        "force_windows_voice": False,        # Settings > Voice: use the built-in Windows voice instead of Piper
        "hear_confirmed": False,             # you pressed Yes on "Can you hear me?" (until then the Pakman screen asks once per launch)
        "piper_voice": "",                   # name of an installed voice in %APPDATA%\PacMan\voices (see: pacman-ai voice-setup --list)
        "default_voice": "en_GB-alan-medium",  # Pakman's own voice when none is chosen: calm British male (bundled)
        "accent": "en_GB",                   # the accent Pakman should speak in; any other accent is reported as a fallback, never silent
        "delivery": "auto",                  # auto | normal | professional | casual | analytical | urgent | reassuring (interface/voiceprofile.py)
        "pitch": 0,                          # -10..10 (Windows voice only: Piper voices have no honest pitch control)
        "pronunciations": "",                # your pronunciation dictionary, one 'word = how to say it' per line
        "speed": 1.0,                        # speaking speed (0.5 - 2.0); 1.0 is a calm, unhurried Jarvis pace
        "volume": 1.0, "pause": 0.14,        # voice loudness (0.05-1) and the gap between sentences (seconds)
        "vad_sensitivity": 6, "interrupt_sensitivity": 6,   # 1-10: how readily it notices you speaking / talking over it
        "echo_cancel": True, "echo_parts": 16,   # hear you over its own voice on speakers (interface/aec.py); 16 parts = up to 0.8 s of speaker delay
        "auto_gain": True,                   # raise a quiet microphone to a healthy level (interface/agc.py)
        "warm_up": True,                     # load the voice model silently at start so the first answer is not slow
        "barge_in": True,                    # talk over Pakman and it stops at once (best with headphones; sensitivity: interrupt_sensitivity)
        "hold_to_talk": True,                # hold the hotkey (app.hotkey) to talk: listens until you let go, pauses included
        "hold_max_secs": 60,                 # a hold longer than this is taken anyway (a stuck key)
        "disfluency": True,                  # understand "um", stutters and "no wait, I mean..." (pacman_ai/interface/disfluency.py)
        "wait_for_finish": True,             # a sentence that trails off ("open the...") gets a few more seconds instead of being acted on
        "barge_ratio": 2.4, "barge_floor": 2500,
        "ack_after_secs": 0,                  # no canned spoken filler; enable with a positive delay if you prefer it
        "conversation_minutes": 10,          # "let's talk": no wake word needed for this long
        "wake_confidence": 0.5,              # ignore a wake word the recogniser was unsure about
        "chunk_bytes": 1600,                  # 50 ms at 16 kHz mono; quicker wake-word and interruption response
        "speaker_mode": "off",               # off | soft (unknown voices get safe requests only) | strict (unknown voices are ignored)
        "speaker_strictness": 1.0,           # >1 = pickier about whose voice it is
        "speaker_adapt": False,              # slowly follow your voice as it changes (only from sentences that match you confidently)
        "stt_engine": "auto",                # auto = Whisper re-hears each request when it is installed (the Windows app bundles it), else Vosk | vosk | whisper
        "whisper_model": "",                 # a faster-whisper model folder; blank = bundled distilled small.en
        "whisper_gpu": True,                 # use the graphics card for Whisper when CUDA is available (falls back to the CPU)
        "speech_peak": 1500,                 # how loud counts as speech: `pacman-ai voice-tune` sets this for your mic and room
        "silence_secs": 1.2,                 # how long a pause ends a push-to-talk sentence
        "stream": True, "stop_word": True, "wake_free": False, "open_mic": False,                   # no wake word needed, always listening (best with speaker_mode soft/strict)
        "narrate": True,                     # in `jarvis` mode, say short updates while it works ("Opening Firefox.")
        "announce": True,                    # in `jarvis` mode, say when a background job / mission finishes or a serious alert fires
        "quiet_hours": "23:00-07:00",        # nothing is spoken unprompted then (except CRITICAL security alerts)
        "announce_per_hour": 12,
        "approve_by_voice": True,            # answer "yes"/"no" out loud when Pakman asks (high-risk actions need the word "approve")
    },
    "audio": {"input_device": "auto", "output_device": "auto", "mic_gain": "auto"},       # "auto" = whatever Windows has selected in Sound settings
    "config_version": 3,                     # see migrate(): bumps change old shipped defaults in saved configs
    "awareness": {"enabled": True},
    "notifications": {"read": False},
    "app": {"start_with_windows": False, "start_minimized": False, "close_to_tray": True, "orb": True, "check_updates": True, "update_url": "https://github.com/Mors1450/pacman/releases/download/v4-latest/latest.json", "update_skip": "", "setup_done": False, "hotkey": "ctrl+alt+space", "hotkey_opens": "mini", "worker_after_quit": False, "worker_horizon_minutes": 120, "worker_max_hours": 12},   # worker_*: keep your scheduled/queued jobs running after you quit (winapp/worker.py)
    "routines": {"enabled": True},
    "lectures": {"local_only": True, "keep_audio": False, "reminder_minutes": 20, "max_hours": 3},
    "transcribe": {"engine": "auto", "model": "small", "whisper_model": ""},
    "overnight": {"start": "01:00", "end": "06:00", "max_per_night": 3, "minutes_per_job": 25},
    "activity": {"enabled": False, "interval": 10, "keep_days": 30, "idle_secs": 300, "paused": False},
    "eyes": {"local_only": True, "keep_shots": False},
    "vision": {"cloud_region": "screen"},
    "control": {"blocked_apps": [], "allowed_apps": []},
    "network": {"authorized_targets": []},   # extra hosts/subnets YOU authorised for Nmap scans (winapp/nmapscan.py); this PC and your own LAN are always in scope
    "browser": {"history_access": False},
    "privacy": {"mode": False, "clipboard_read": "allow"},   # mode: one switch for screen/mic/camera/clipboard capture; clipboard_read: allow / ask / never
    "web": {"blocked_domains": "", "only_domains": ""},   # your website rules (comma-separated); only_domains empty = no allow-list
    "dev": {"protected_branches": ["main", "master", "release", "release/*", "production", "prod"]},   # git writes there ask (dev/gitops.py)                  # read Edge/Chrome/Firefox history only when YOU turn this on (computer/browserhistory.py)    # per-app input permissions (winapp/apppolicy.py); empty allow-list = any app
    "study": {"window_start": "16:00", "window_end": "21:00", "session_minutes": 45},   # study.plan (core/weekplan.py)                   # what a cloud model may see of a screenshot: screen | window (computer/screenshare.py)
    "jarvis": {"briefing": True, "last_briefing": "", "offered_enroll": False},
    "ui": {"default": "face", "core_style": "both"},          # what plain `pacman-ai` opens: face (full-screen, hands-free) | terminal
    "face": {"angle": 75, "captions": "alerts", "browser": "", "fullscreen": True, "size": ""},
    "selftrain": {"enabled": True, "min_examples": 300, "min_days_between": 7, "epochs": 2, "max_hours": 6,
                  "hf_base": "", "hf_base_dir": "", "convert_script": "", "finetune_script": ""},
    "objects": {"local_only": True, "threshold": 0.80, "margin": 0.03},
    "termwatch": {"enabled": False, "notify": True, "max_per_hour": 8},
    "repos": {"watch": []},
    "desktop": {"hotkey": "Ctrl+Alt+Space", "voice": True, "approval_timeout": 120},
    "history": {"clipboard": False, "screen": False, "keep_days": 30, "clip_interval": 2.0, "screen_interval": 120, "paused": False},
    "index": {"folders": [], "packs": {}, "max_files": 20000},
    "focus": {"distractions": [], "suggest_cards": True},
    "phone": {"enabled": False, "chat_ids": [], "allow_high": False, "push_notifications": False, "rate_per_minute": 12, "approval_timeout": 120, "voice_notes": False},   # voice_notes: transcribe Telegram voice notes ON THIS PC (ext/phone.py), audio deleted after
    "remote": {"enabled": False, "bind": "", "port": 8766, "skew": 60, "approval_ttl": 120, "rate_per_minute": 120, "asks_per_minute": 6},
    "home": {"url": "", "allow_sensitive": False, "timeout": 10},
    "hud": {"port": 8765, "allow_actions": False},
    "translate": {"local_only": False},
    "learning": {"auto_reflect": True, "phrases": True, "reflect_min_steps": 1, "auto_skills": True, "record_traces": True, "record_execution_details": False,
                 "auto_apply_lessons": True,   # learning loop (intel/learnloop.py): needs record_execution_details (opt-in) to have any data
                 "interests": [],                                   # e.g. ["rust", "windows security"]: topics Pakman studies on its own
                 "web": {"enabled": True, "max_topics_per_day": 6, "use_goals": False}},
    "research": {"max_sources": 5, "timeout": 15, "search_backend": "ddg", "searxng_url": ""},
    "api": {"socket": True},
    "backups": {"keep": 10},
    "integrations": {},
}


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def _windows_defaults() -> None:
    """On Windows the 'protected' places are Windows' own, not /etc and /usr."""
    import os
    import tempfile
    home = str(Path.home())
    data = str(paths.default_home())
    DEFAULTS["security"]["fs_roots"] = [home] + _outside_profile(tempfile.gettempdir())   # %TEMP% only if redirected outside the profile
    DEFAULTS["security"]["protected_paths"] = [os.environ.get("SystemRoot", r"C:\Windows"), os.environ.get("ProgramFiles", r"C:\Program Files"),
                                               os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramData", r"C:\ProgramData"),
                                               home + r"\.ssh", home + r"\.gnupg", home + r"\AppData\Roaming\Microsoft", data + r"\vault.enc",
                                               data + r"\audit.log", data + r"\config.json"]
    DEFAULTS["security"]["scan_paths"] = [tempfile.gettempdir(), home + r"\Downloads", home + r"\AppData\Local\Temp"]
    DEFAULTS["hud"]["allow_actions"] = True               # the desktop app IS the local GUI (still token + same-origin protected)
    DEFAULTS["voice"]["enabled"] = True


if os.name == "nt":
    _windows_defaults()


CONFIG_VERSION = 3


def migrate(saved: dict) -> dict:
    """Upgrade a saved config from an older Pakman. config.json stores EVERY value, including defaults the user never
    touched, so a changed default never reached existing installs (found on the user's PC: Whisper stayed off because the
    old default "vosk" was saved, and auto-updates stayed off because the old empty update_url was saved). Only values that
    equal an old shipped default are changed; anything the user picked is kept. Runs once per version step."""
    ver = int(saved.get("config_version", 1) or 1)
    if ver < 2:
        voice, app = saved.get("voice"), saved.get("app")
        if isinstance(voice, dict) and voice.get("stt_engine") == "vosk":
            voice["stt_engine"] = DEFAULTS["voice"]["stt_engine"]          # Whisper re-hears requests when it's installed
        if isinstance(app, dict) and app.get("update_url", None) == "":
            app["update_url"] = DEFAULTS["app"]["update_url"]              # new versions are noticed by the app
    if ver < 3:                                                           # calm British Jarvis pace (user's request, 2026-12-08)
        voice = saved.get("voice")
        if isinstance(voice, dict):
            if voice.get("speed") == 1.15:
                voice["speed"] = DEFAULTS["voice"]["speed"]
            if voice.get("pause") == 0.06:
                voice["pause"] = DEFAULTS["voice"]["pause"]
    saved["config_version"] = CONFIG_VERSION
    return saved


class Config:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.file("config.json")
        self._lock = threading.RLock()
        self.data: dict = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    saved = json.loads(self.path.read_text(encoding="utf-8"))
                    # These were internal defaults, not user-facing preferences. Migrate
                    # their old shipped values so existing installs also get low-latency
                    # voice chunks and no repetitive spoken filler.
                    if isinstance(saved, dict) and isinstance(saved.get("voice"), dict):
                        voice = saved["voice"]
                        if voice.get("chunk_bytes") == 3200:
                            voice["chunk_bytes"] = 1600
                        if voice.get("ack_after_secs") == 1.4:
                            voice["ack_after_secs"] = 0.0
                    if isinstance(saved, dict):
                        migrate(saved)
                    _merge(self.data, saved)
                except (OSError, ValueError):
                    pass

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)

    def get(self, key: str, default=None):
        with self._lock:
            cur = self.data
            for part in key.split("."):
                if not isinstance(cur, dict) or part not in cur:
                    return default
                cur = cur[part]
            return cur

    def set(self, key: str, value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        with self._lock:
            parts = key.split(".")
            cur = self.data
            for part in parts[:-1]:
                cur = cur.setdefault(part, {})
            cur[parts[-1]] = value
            self.save()
        return value

    def section(self, name: str) -> dict:
        return self.data.setdefault(name, {})
