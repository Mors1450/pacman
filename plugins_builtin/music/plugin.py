"""Music plugin: control whatever player is running (Spotify, Firefox, VLC, mpd... via playerctl) and play a search
or a local file/folder with mpv. For online playback install mpv + yt-dlp:  sudo apt install mpv yt-dlp playerctl"""
import os
import shutil
import subprocess

_mpv = {"proc": None}


def _playerctl(*args):
    if not shutil.which("playerctl"):
        raise RuntimeError("playerctl isn't installed (sudo apt install playerctl)")
    r = subprocess.run(["playerctl", *args], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "no player is running")
    return r.stdout.strip()


def control(action: str) -> str:
    action = action.lower().strip()
    if _mpv["proc"] and _mpv["proc"].poll() is None and action in ("stop", "pause"):
        _mpv["proc"].terminate()
        return "stopped mpv playback"
    mapping = {"pause": "pause", "resume": "play", "play": "play", "next": "next", "skip": "next", "previous": "previous",
               "prev": "previous", "stop": "stop", "toggle": "play-pause"}
    if action not in mapping:
        raise ValueError("action must be one of: " + ", ".join(sorted(mapping)))
    _playerctl(mapping[action])
    return f"{action} done"


def status() -> str:
    try:
        return _playerctl("metadata", "--format", "{{status}}: {{artist}} - {{title}} ({{playerName}})")
    except RuntimeError as e:
        if _mpv["proc"] and _mpv["proc"].poll() is None:
            return "mpv is playing"
        return f"nothing playing ({e})"


def play(query: str) -> str:
    if not shutil.which("mpv"):
        raise RuntimeError("mpv isn't installed (sudo apt install mpv yt-dlp)")
    target = os.path.expanduser(query)
    if os.path.exists(target):
        args = [target]
    else:
        if not shutil.which("yt-dlp"):
            raise RuntimeError("yt-dlp isn't installed - needed to play a search (sudo apt install yt-dlp)")
        args = [f"ytdl://ytsearch1:{query}"]
    if _mpv["proc"] and _mpv["proc"].poll() is None:
        _mpv["proc"].terminate()
    _mpv["proc"] = subprocess.Popen(["mpv", "--no-video", "--really-quiet", *args], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return f"playing '{query}' (say 'stop music' to end it)"


def register(api):
    api.add_tool("play", "Play a song/artist (searched online) or a local file/folder", {"query": "song, artist, or path"}, play, risk=1)
    api.add_tool("control", "Control music playback", {"action": "pause|resume|next|previous|stop"}, control, risk=1)
    api.add_tool("status", "What's playing right now", {}, status, risk=0)
