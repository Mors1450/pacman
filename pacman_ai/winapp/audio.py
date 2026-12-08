"""Windows audio for Pakman: finds the right microphone and speaker by itself, records 16 kHz mono, plays speech, and recovers when a
device disappears. Everything hardware-specific goes through `sounddevice` (PortAudio, bundled in the installer).

Why helper processes? Pakman's voice engine already pipes raw audio through child processes (recorder -> recogniser, Piper -> player).
Running these helpers the same way keeps one proven design on every OS, and killing a helper is how "stop talking" works.

    Pakman.exe --pm-helper record [--device NAME] [--rate 16000] [--gain auto|1.5] [--level-file F]    raw s16le mono -> stdout
    Pakman.exe --pm-helper play   --rate 22050 [--device NAME] [--volume 0.8]                         raw s16le mono <- stdin
    Pakman.exe --pm-helper devices                                                                      JSON list
    Pakman.exe --pm-helper probe  [--device NAME]                                                       JSON: does it open, how loud
    Pakman.exe --pm-helper tone   [--device NAME]                                                       plays a short beep"""
from __future__ import annotations

import array
import json
import math
import os
import sys
import time

VIRTUAL = ("stereo mix", "what u hear", "loopback", "virtual", "voicemeeter", "vb-audio", "cable", "steam streaming", "oculus", "obs")


# ------------------------------------------------------------------------------------------------- device discovery
def _sd():
    import sounddevice as sd
    return sd


def list_devices(sd=None) -> dict:
    """List endpoints from every PortAudio host API, including WASAPI, DirectSound and MME when available.

    Each entry includes its host API so duplicate endpoint names remain distinguishable. Defaults still follow Windows' selected device.
    """
    sd = sd or _sd()
    try:
        hosts = sd.query_hostapis()
        if isinstance(hosts, dict):
            hosts = [hosts]
    except Exception:  # noqa: BLE001
        try:
            host = sd.query_hostapis(sd.default.hostapi) if hasattr(sd.default, "hostapi") else sd.query_hostapis(0)
            hosts = [host]
        except Exception:  # noqa: BLE001
            hosts = []
    devs = sd.query_devices()
    allowed = set()
    api_names = {}
    for api_index, host in enumerate(hosts):
        api_names[api_index] = str(host.get("name") or f"Host API {api_index}")
        allowed.update(host.get("devices") or ())
    if not allowed:
        allowed = set(range(len(devs)))
    try:
        default_api = int(getattr(sd.default, "hostapi", 0))
    except (TypeError, ValueError):
        default_api = 0
    host_default = next((h for i, h in enumerate(hosts) if i == default_api), {})
    din, dout = host_default.get("default_input_device", -1), host_default.get("default_output_device", -1)
    try:
        d = sd.default.device
        din = d[0] if d and d[0] is not None and d[0] >= 0 else din
        dout = d[1] if d and d[1] is not None and d[1] >= 0 else dout
    except Exception:  # noqa: BLE001
        pass
    out = {"inputs": [], "outputs": [], "default_input": din if din >= 0 else None, "default_output": dout if dout >= 0 else None}
    for i, d in enumerate(devs):
        if i not in allowed:
            continue
        api_index = int(d.get("hostapi", default_api) or 0)
        api_name = api_names.get(api_index, "Windows audio")
        item = {"index": i, "name": str(d["name"]).strip(), "hostapi": api_name, "rate": int(d.get("default_samplerate") or 0)}
        item["virtual"] = any(v in item["name"].lower() for v in VIRTUAL)
        if d.get("max_input_channels", 0) > 0:
            out["inputs"].append({**item, "channels": int(d["max_input_channels"]), "default": i == din})
        if d.get("max_output_channels", 0) > 0:
            out["outputs"].append({**item, "channels": int(d["max_output_channels"]), "default": i == dout})
    # The same Windows endpoint can appear once for WASAPI, DirectSound and MME. Label duplicate names clearly so
    # the settings page can expose every backend without silently selecting the wrong one.
    for key in ("inputs", "outputs"):
        counts = {}
        for d in out[key]:
            counts[d["name"].casefold()] = counts.get(d["name"].casefold(), 0) + 1
        for d in out[key]:
            if counts[d["name"].casefold()] > 1:
                d["name"] = f"{d['name']} [{d['hostapi']}]"
    return out


def candidates(kind: str, wanted: str, devices: dict, strict: bool = False) -> list:
    """Ordered devices to try. `wanted` is "auto"/"" or part of a device name. None means "Windows default" (follows the user's Sound settings).
    Order: your choice -> Windows default -> every real (non-virtual) device -> virtual ones last."""
    items = devices["inputs" if kind == "in" else "outputs"]
    order: list = []
    w = (wanted or "").strip().lower()
    if w and w not in ("auto", "default"):
        order += [d["index"] for d in items if w == d["name"].lower() or w in d["name"].lower()]
        if strict:
            return list(dict.fromkeys(order))
    order.append(None)
    order += [d["index"] for d in items if not d["virtual"]]
    order += [d["index"] for d in items if d["virtual"]]
    seen, out = set(), []
    for o in order:
        if o not in seen:
            seen.add(o)
            out.append(o)
    return out


# ------------------------------------------------------------------------------------------------- signal helpers
def peak_rms(block: bytes) -> tuple[int, int]:
    a = array.array("h")
    a.frombytes(block[: len(block) // 2 * 2])
    if not a:
        return 0, 0
    pk = max(max(a), -min(a))
    rms = int(math.sqrt(sum(x * x for x in a) / len(a)))
    return pk, rms


def apply_gain(block: bytes, gain: float) -> bytes:
    if abs(gain - 1.0) < 0.02:
        return block
    a = array.array("h")
    a.frombytes(block[: len(block) // 2 * 2])
    for i, x in enumerate(a):
        v = int(x * gain)
        a[i] = 32767 if v > 32767 else -32768 if v < -32768 else v
    return a.tobytes()


class AutoGain:
    """Lifts a quiet microphone so speech detection works, never lowers below 1x. Slow and smooth, so it can't pump or amplify silence."""

    def __init__(self, target: int = 4000, max_gain: float = 8.0, window_blocks: int = 200):
        self.target, self.max_gain, self.gain = target, max_gain, 1.0
        self.recent: list[int] = []
        self.window = window_blocks

    def update(self, block_peak: int) -> float:
        self.recent.append(block_peak)
        del self.recent[:-self.window]
        loud = max(self.recent)
        if loud > 300:                                   # there has been something that sounds like speech: aim its loudest part at `target`
            want = max(1.0, min(self.max_gain, self.target / loud))
            self.gain += (want - self.gain) * 0.05
        return self.gain


class Resampler:
    """Linear-interpolation sample-rate conversion for mono s16 (used only when a device won't open at the wanted rate)."""

    def __init__(self, src: int, dst: int):
        self.step, self.pos, self.tail = src / dst, 0.0, 0

    def feed(self, block: bytes) -> bytes:
        a = array.array("h")
        a.frombytes(block[: len(block) // 2 * 2])
        if not a:
            return b""
        out = array.array("h")
        prev, pos = self.tail, self.pos
        n = len(a)
        while pos < n:
            i = int(pos)
            frac = pos - i
            x0 = a[i - 1] if i > 0 else prev
            x1 = a[i]
            out.append(int(x0 + (x1 - x0) * frac) if i > 0 or frac else x1)
            pos += self.step
        self.pos = pos - n
        self.tail = a[-1]
        return out.tobytes()


def to_mono(block: bytes, channels: int) -> bytes:
    if channels <= 1:
        return block
    a = array.array("h")
    a.frombytes(block[: len(block) // 2 * 2])
    return array.array("h", (sum(a[i:i + channels]) // channels for i in range(0, len(a) - channels + 1, channels))).tobytes()


# ------------------------------------------------------------------------------------------------- helper modes
def _log(msg: str) -> None:
    """Helper children have no console; errors go to a file the GUI shows (and diagnostics read)."""
    try:
        from .. import paths
        with open(paths.file("audio_error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def _open_input(sd, wanted: str, rate: int):
    """Open the first microphone that works. Returns (stream, device_index, device_name, native_rate, channels)."""
    devs = list_devices(sd)
    names = {d["index"]: d["name"] for d in devs["inputs"]}
    selected = bool((wanted or "").strip() and wanted.strip().lower() not in ("auto", "default"))
    # A configured device is a preference, not a single point of failure. USB headsets
    # and Bluetooth microphones disappear; try the saved endpoint first, then the
    # Windows default and remaining physical microphones so the listener can recover.
    order = candidates("in", wanted, devs, strict=True) if selected else []
    if selected:
        order += candidates("in", "auto", devs)
    else:
        order = candidates("in", wanted, devs)
    order = list(dict.fromkeys(order))
    for dev in order:
        info = None
        try:
            info = sd.query_devices(dev, "input")
        except Exception:  # noqa: BLE001
            continue
        for sr, ch in ((rate, 1), (int(info.get("default_samplerate") or 48000), 1), (int(info.get("default_samplerate") or 48000), min(2, int(info["max_input_channels"])))):
            try:
                st = sd.RawInputStream(samplerate=sr, channels=ch, dtype="int16", device=dev, blocksize=int(sr * 0.1))
                st.start()
                idx = dev if dev is not None else (devs["default_input"] if devs["default_input"] is not None else -1)
                return st, idx, names.get(idx, str(info.get("name", "default"))), sr, ch
            except Exception as e:  # noqa: BLE001
                _log(f"input {dev!r} at {sr} Hz x{ch} failed: {e}")
    if selected:
        raise RuntimeError(f"selected microphone '{wanted}' and automatic microphone fallback are unavailable; check Windows input devices")
    raise RuntimeError("no working microphone found")


def record_main(argv: list[str], sd=None, out=None, max_seconds: float | None = None) -> int:
    opt = _opts(argv)
    sd = sd or _sd()
    out = out or sys.stdout.buffer
    rate = int(opt.get("rate", 16000))
    gain_opt = str(opt.get("gain", "auto"))
    auto = AutoGain() if gain_opt == "auto" else None
    fixed = 1.0 if auto else float(gain_opt)
    level_file = opt.get("level-file")
    t_start, last_level, fails = time.time(), 0.0, 0
    while True:
        try:
            st, idx, name, sr, ch = _open_input(sd, opt.get("device", "auto"), rate)
        except RuntimeError as e:
            _log(str(e))
            fails += 1
            if max_seconds is not None or "selected microphone" in str(e) or fails > 5:
                return 3
            time.sleep(min(10, 1 + fails * 2))                 # no mic right now (unplugged / privacy switch): keep trying
            continue
        fails = 0
        rs = Resampler(sr, rate) if sr != rate else None
        try:
            while True:
                data, _over = st.read(int(sr * 0.1))
                block = to_mono(bytes(data), ch)
                if rs:
                    block = rs.feed(block)
                pk, rms = peak_rms(block)
                g = auto.update(pk) if auto else fixed
                block = apply_gain(block, g)
                try:
                    out.write(block)
                    out.flush()
                except (BrokenPipeError, OSError):
                    return 0                                    # the reader went away: normal shutdown
                if level_file and time.time() - last_level > 0.4:
                    last_level = time.time()
                    _write_json(level_file, {"ts": time.time(), "peak": min(32767, int(pk * g)), "rms": int(rms * g), "gain": round(g, 2), "device": name, "rate": sr})
                if max_seconds is not None and time.time() - t_start >= max_seconds:
                    return 0
        except Exception as e:  # noqa: BLE001 - device unplugged / driver reset: reopen and carry on
            _log(f"recording stopped ({e}); reopening")
            try:
                st.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.0)


class WavFile:
    """A WAV file that stays valid while it grows: the header's sizes are rewritten about once a second, so stopping the
    recorder at ANY moment (Windows has no Ctrl+C for a background process) still leaves a playable file."""

    def __init__(self, path: str, rate: int = 16000):
        import struct
        self.struct, self.rate = struct, rate
        self.f = open(path, "wb")
        self.n = 0
        self._last = 0.0
        self._header()

    def _header(self) -> None:
        st = self.struct
        self.f.seek(0)
        self.f.write(b"RIFF" + st.pack("<I", 36 + self.n) + b"WAVEfmt " + st.pack("<IHHIIHH", 16, 1, 1, self.rate, self.rate * 2, 2, 16)
                     + b"data" + st.pack("<I", self.n))
        self.f.seek(0, 2)

    def write(self, block: bytes) -> None:
        self.f.write(block)
        self.n += len(block)

    def flush(self) -> None:
        if time.time() - self._last >= 1.0:
            self._last = time.time()
            self._header()
            self.f.flush()

    def close(self) -> None:
        self._header()
        self.f.close()


def record_wav_main(argv: list[str], sd=None) -> int:
    """Record the microphone into a WAV file (lectures, voice memos) for up to --max-secs, or until stopped."""
    opt = _opts(argv)
    out = WavFile(opt["out"], 16000)
    try:
        return record_main([a for a in argv], sd=sd, out=out, max_seconds=float(opt.get("max-secs", 3 * 3600)))
    finally:
        out.close()


def play_main(argv: list[str], sd=None, inp=None) -> int:
    opt = _opts(argv)
    sd = sd or _sd()
    inp = inp or sys.stdin.buffer
    rate = int(opt.get("rate", 22050))
    vol = max(0.0, min(1.0, float(opt.get("volume", 1.0))))
    wanted = str(opt.get("device", "auto") or "auto")
    selected = wanted.strip().lower() not in ("", "auto", "default")
    devs = list_devices(sd)
    stream, sr = None, rate
    for dev in candidates("out", wanted, devs, strict=selected):
        try:
            native = int(sd.query_devices(dev, "output").get("default_samplerate") or 48000)
        except Exception:  # noqa: BLE001
            continue
        for want in (rate, native):
            try:
                stream = sd.RawOutputStream(samplerate=want, channels=1, dtype="int16", device=dev)
                stream.start()
                sr = want
                break
            except Exception as e:  # noqa: BLE001
                _log(f"output {dev!r} at {want} Hz failed: {e}")
        if stream:
            break
    if not stream:
        _log(f"selected speaker '{wanted}' is unavailable or cannot be opened" if selected else "no working speaker found")
        return 2
    rs = Resampler(rate, sr) if sr != rate else None
    got, peak, t0 = 0, 0, time.time()
    try:
        while True:
            chunk = inp.read(4096)
            if not chunk:
                break
            chunk = chunk[: len(chunk) // 2 * 2]
            got += len(chunk)
            if peak < 32000:
                peak = max(peak, peak_rms(chunk[:2048])[0])
            if rs:
                chunk = rs.feed(chunk)
            stream.write(apply_gain(chunk, vol))
        stream.stop()                                            # waits for the buffered audio to finish
    except Exception as e:  # noqa: BLE001
        _log(f"playback failed: {e}")
        return 2
    finally:
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            pass
    name = next((d["name"] for d in devs["outputs"] if d["index"] == dev), None) if dev is not None else None
    if name is None and dev is None:
        name = next((d["name"] for d in devs["outputs"] if d["default"]), "Windows default speaker")
    report = {"ts": time.time(), "device": name, "rate": sr, "bytes": got, "seconds": round(got / 2 / max(1, rate), 2), "peak": int(peak * vol),
              "took": round(time.time() - t0, 2)}
    if opt.get("report-file"):
        _write_json(opt["report-file"], report)
    else:
        try:
            from .. import paths
            _write_json(str(paths.file("last_play.json")), report)
        except Exception:  # noqa: BLE001
            pass
    if got == 0:
        _log("no audio arrived to play (the voice engine produced nothing)")
        return 4                                                 # Pakman falls back to the Windows voice
    return 0


def tone_bytes(rate: int = 22050, secs: float = 0.6, freq: float = 660.0, volume: float = 0.5) -> bytes:
    n = int(rate * secs)
    a = array.array("h", (int(32767 * volume * math.sin(2 * math.pi * freq * i / rate) * min(1.0, i / 400, (n - i) / 400)) for i in range(n)))
    return a.tobytes()


def probe_main(argv: list[str], sd=None) -> dict:
    """Open the mic for ~1 s: does it work, which device, how loud. Used by the GUI's 'Test microphone'."""
    opt = _opts(argv)
    sd = sd or _sd()
    try:
        st, idx, name, sr, ch = _open_input(sd, opt.get("device", "auto"), 16000)
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    peak = 0
    try:
        for _ in range(10):
            data, _o = st.read(int(sr * 0.1))
            peak = max(peak, peak_rms(to_mono(bytes(data), ch))[0])
    finally:
        st.close()
    verdict = "silent" if peak < 60 else "very quiet" if peak < 600 else "good"
    result = {"ok": peak >= 60, "device": name, "index": idx, "rate": sr, "peak": peak, "verdict": verdict}
    if peak < 60:
        result["error"] = "the microphone opened but captured silence; check its mute switch, Windows input level, and selected device"
    return result


def scan_main(argv: list[str], sd=None) -> dict:
    """Listen on EVERY real microphone at the same time for a few seconds (the user talks), and report how loud each one heard them."""
    import threading
    import time as _t
    opt = _opts(argv)
    secs = max(1.0, min(float(opt.get("seconds", 3)), 8.0))
    sd = sd or _sd()
    devs = list_devices(sd)
    results: dict[int, dict] = {}
    lock = threading.Lock()

    def listen(d):
        entry = {"index": d["index"], "name": d["name"], "virtual": d["virtual"], "default": d["default"], "peak": 0, "rms": 0, "ok": False, "error": ""}
        try:
            info = sd.query_devices(d["index"], "input")
            sr = int(info.get("default_samplerate") or 16000)
            ch = 1
            st = sd.RawInputStream(samplerate=sr, channels=ch, dtype="int16", device=d["index"], blocksize=int(sr * 0.1))
            st.start()
            entry["ok"] = True
            end = _t.time() + secs
            rms_sum, n = 0, 0
            while _t.time() < end:
                data, _o = st.read(int(sr * 0.1))
                pk, rm = peak_rms(to_mono(bytes(data), ch))
                entry["peak"] = max(entry["peak"], pk)
                rms_sum, n = rms_sum + rm, n + 1
            entry["rms"] = int(rms_sum / max(1, n))
            st.close()
        except Exception as e:  # noqa: BLE001
            entry["error"] = str(e)[:120]
        with lock:
            results[d["index"]] = entry
    threads = [threading.Thread(target=listen, args=(d,), daemon=True) for d in devs["inputs"][:8]]
    for t in threads:
        t.start()
    for t in threads:
        t.join(secs + 6)
    return {"ok": True, "devices": sorted(results.values(), key=lambda e: -e["peak"])}


def whisper_check() -> dict:
    """Build smoke test: can THIS app load the bundled Whisper model and run it? (A tone has no words; this proves it runs.)"""
    t0 = time.time()
    try:
        from ..interface.stt import model_dir
        from faster_whisper import WhisperModel
        import numpy as np

        class _Cfg:
            @staticmethod
            def get(key, default=None):
                return default
        path = model_dir(_Cfg())
        if not path:
            return {"ok": False, "error": "no bundled Whisper model"}
        m = WhisperModel(path, device="cpu", compute_type="int8")
        audio = np.frombuffer(tone_bytes(rate=16000, secs=1.0), dtype=np.int16).astype(np.float32) / 32768.0
        segs, info = m.transcribe(audio, language="en", beam_size=1, without_timestamps=True)
        text = " ".join(s.text for s in segs)
        return {"ok": True, "model": path, "secs": round(time.time() - t0, 2), "duration": round(float(info.duration), 2), "text": text[:60]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}


def _opts(argv: list[str]) -> dict:
    o, i = {}, 0
    while i < len(argv):
        if argv[i].startswith("--"):
            k = argv[i][2:]
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                o[k], i = argv[i + 1], i + 2
            else:
                o[k], i = "1", i + 1
        else:
            i += 1
    return o


def _write_json(path: str, obj: dict) -> None:
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except OSError:
        pass


def main(argv: list[str]) -> int:
    mode, rest = (argv[0] if argv else ""), argv[1:]
    if mode == "record":
        return record_main(rest)
    if mode == "play":
        return play_main(rest)
    if mode == "record-wav":
        return record_wav_main(rest)
    if mode == "devices":
        print(json.dumps(list_devices()))
        return 0
    if mode == "probe":
        print(json.dumps(probe_main(rest)))
        return 0
    if mode == "scan":
        print(json.dumps(scan_main(rest)))
        return 0
    if mode == "whisper":
        print(json.dumps(whisper_check()))
        return 0
    if mode == "tone":
        import io
        return play_main(["--rate", "22050"] + rest, inp=io.BytesIO(tone_bytes()))
    print("usage: record | play | devices | probe | scan | tone", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
