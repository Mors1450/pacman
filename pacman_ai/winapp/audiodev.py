"""Windows audio endpoints: list speakers/microphones (with their state), see which is the Windows default, change the default,
read it back, and play a test tone on a chosen speaker.

Listing and reading use the documented Core Audio API (IMMDeviceEnumerator / IMMDevice / IPropertyStore).
Changing the default uses IPolicyConfig (CLSID_PolicyConfigClient). IMPORTANT: IPolicyConfig is UNDOCUMENTED by Microsoft. It is
the interface the Windows Sound control panel itself uses, and the de-facto standard way to do this (EarTrumpet, SoundSwitch,
AudioDeviceCmdlets and NirSoft tools all rely on it); its layout has been stable from Windows 7 through Windows 11. Because it is
undocumented, every change is read back through the documented GetDefaultAudioEndpoint and reported as failed if it didn't stick.

All COM calls go through ctypes vtable calls (no pywin32/comtypes) in a dedicated thread with its own COM apartment.
The `CoreAudio` class is the Windows layer; unit tests replace it with a labelled fake."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import tempfile
import threading
import uuid

from . import winps

RENDER, CAPTURE = 0, 1
CONSOLE, MULTIMEDIA, COMMUNICATIONS = 0, 1, 2
ROLE_NAMES = {CONSOLE: "default", MULTIMEDIA: "multimedia", COMMUNICATIONS: "communications"}
STATES = {1: "active", 2: "disabled", 4: "not present", 8: "unplugged"}
STATE_ALL = 0xF
E_NOTFOUND = 0x80070490

CLSID_MMDeviceEnumerator = "BCDE0395-E52F-467C-8E3D-C4579291692E"
IID_IMMDeviceEnumerator = "A95664D2-9614-4F35-A746-DE8DB63617E6"
CLSID_PolicyConfigClient = "870AF99C-171D-4F9E-AF0D-E63DF40C2BC9"
IID_IPolicyConfig = "F8679F50-850A-41CF-9C72-430F290290C8"          # undocumented (Windows 7-11); see the module docstring
PKEY_FriendlyName = ("A45C254E-DF1C-4EFD-8020-67D146A850E0", 14)     # "Speakers (Realtek(R) Audio)"
PKEY_DeviceDesc = ("A45C254E-DF1C-4EFD-8020-67D146A850E0", 2)        # "Speakers"
PKEY_InterfaceName = ("026E516E-B814-414B-83CD-856D6FEF4822", 2)     # "Realtek(R) Audio"


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, s: str) -> GUID:
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("ptr", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


def _hex(hr: int) -> str:
    return f"0x{hr & 0xFFFFFFFF:08X}"


class ComError(RuntimeError):
    def __init__(self, what: str, hr: int):
        super().__init__(f"{what} failed ({_hex(hr)})")
        self.hr = hr & 0xFFFFFFFF


def _call(obj, index: int, what: str, argtypes: list, *args) -> None:
    """Call method #index of a COM interface pointer; raise ComError on a failing HRESULT."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
    hr = proto(vtbl[index])(obj, *args)
    if hr < 0:
        raise ComError(what, hr)


def _release(obj) -> None:
    if obj:
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])(obj)


def in_com_thread(fn, timeout: float = 20):
    """Run fn() in a fresh thread with its own single-threaded COM apartment (never disturbs the caller's COM state)."""
    box: dict = {}

    def work():
        ole = ctypes.WinDLL("ole32")
        hr = ole.CoInitializeEx(None, 0x2)                         # COINIT_APARTMENTTHREADED
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["e"] = e
        finally:
            if hr in (0, 1):
                ole.CoUninitialize()
    t = threading.Thread(target=work, name="pakman-coreaudio", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise RuntimeError("Windows audio didn't answer in time")
    if "e" in box:
        raise box["e"]
    return box.get("v")


class CoreAudio:
    """Real Windows Core Audio + IPolicyConfig through ctypes. Windows only."""

    def __init__(self):
        winps.need_windows()
        self.ole = ctypes.WinDLL("ole32")
        self.ole.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        self.ole.CoCreateInstance.restype = ctypes.c_long
        self.ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self.ole.PropVariantClear.argtypes = [ctypes.POINTER(PROPVARIANT)]

    def _create(self, clsid: str, iid: str, what: str):
        p = ctypes.c_void_p()
        hr = self.ole.CoCreateInstance(ctypes.byref(GUID.of(clsid)), None, 0x17, ctypes.byref(GUID.of(iid)), ctypes.byref(p))   # CLSCTX_ALL
        if hr < 0:
            raise ComError(what, hr)
        return p

    def _prop(self, store, key: tuple[str, int]) -> str:
        pk = PROPERTYKEY(GUID.of(key[0]), key[1])
        pv = PROPVARIANT()
        try:
            _call(store, 5, "IPropertyStore.GetValue", [ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT)], ctypes.byref(pk), ctypes.byref(pv))
            return ctypes.wstring_at(pv.ptr) if pv.vt == 31 and pv.ptr else ""      # VT_LPWSTR
        except ComError:
            return ""
        finally:
            self.ole.PropVariantClear(ctypes.byref(pv))

    def _describe(self, dev) -> dict:
        pid = ctypes.c_void_p()
        _call(dev, 5, "IMMDevice.GetId", [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(pid))
        try:
            dev_id = ctypes.wstring_at(pid.value)
        finally:
            self.ole.CoTaskMemFree(pid)
        state = ctypes.c_uint32()
        _call(dev, 6, "IMMDevice.GetState", [ctypes.POINTER(ctypes.c_uint32)], ctypes.byref(state))
        store = ctypes.c_void_p()
        info = {"id": dev_id, "state": STATES.get(state.value, str(state.value)), "name": "", "description": "", "interface": ""}
        try:
            _call(dev, 4, "IMMDevice.OpenPropertyStore", [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)], 0, ctypes.byref(store))   # STGM_READ
            info["name"] = self._prop(store, PKEY_FriendlyName)
            info["description"] = self._prop(store, PKEY_DeviceDesc)
            info["interface"] = self._prop(store, PKEY_InterfaceName)
        except ComError:
            pass
        finally:
            _release(store)
        return info

    def _endpoints(self, flow: int) -> list[dict]:
        en = self._create(CLSID_MMDeviceEnumerator, IID_IMMDeviceEnumerator, "creating the audio device list")
        coll = ctypes.c_void_p()
        out = []
        try:
            _call(en, 3, "EnumAudioEndpoints", [ctypes.c_int, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)], flow, STATE_ALL, ctypes.byref(coll))
            n = ctypes.c_uint32()
            _call(coll, 3, "IMMDeviceCollection.GetCount", [ctypes.POINTER(ctypes.c_uint32)], ctypes.byref(n))
            for i in range(n.value):
                dev = ctypes.c_void_p()
                _call(coll, 4, "IMMDeviceCollection.Item", [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)], i, ctypes.byref(dev))
                try:
                    out.append(self._describe(dev))
                finally:
                    _release(dev)
        finally:
            _release(coll)
            _release(en)
        return out

    def _default(self, flow: int, role: int) -> str:
        en = self._create(CLSID_MMDeviceEnumerator, IID_IMMDeviceEnumerator, "creating the audio device list")
        dev = ctypes.c_void_p()
        try:
            try:
                _call(en, 4, "GetDefaultAudioEndpoint", [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)], flow, role, ctypes.byref(dev))
            except ComError as e:
                if e.hr == E_NOTFOUND:
                    return ""
                raise
            return self._describe(dev)["id"]
        finally:
            _release(dev)
            _release(en)

    def _set_default(self, dev_id: str, role: int) -> None:
        pc = self._create(CLSID_PolicyConfigClient, IID_IPolicyConfig, "opening Windows' sound policy (IPolicyConfig)")
        try:
            _call(pc, 13, "IPolicyConfig.SetDefaultEndpoint", [ctypes.c_wchar_p, ctypes.c_int], dev_id, role)
        finally:
            _release(pc)

    # public, each in its own COM thread
    def endpoints(self, flow: int) -> list[dict]:
        return in_com_thread(lambda: self._endpoints(flow))

    def default_id(self, flow: int, role: int = CONSOLE) -> str:
        return in_com_thread(lambda: self._default(flow, role))

    def set_default(self, dev_id: str, role: int) -> None:
        in_com_thread(lambda: self._set_default(dev_id, role))


# ================================================================================================ the logic the tools use
def kind_flow(kind: str) -> int:
    k = str(kind or "").strip().lower()
    if k in ("output", "playback", "speaker", "speakers", "headphones", "render", "out"):
        return RENDER
    if k in ("input", "recording", "microphone", "mic", "capture", "in"):
        return CAPTURE
    raise ValueError("kind is output (speakers/headphones) or input (microphone)")


def parse_roles(roles) -> list[int]:
    r = str(roles or "all").strip().lower()
    if r in ("all", "both", ""):
        return [CONSOLE, MULTIMEDIA, COMMUNICATIONS]
    if r in ("default", "console", "multimedia", "normal"):
        return [CONSOLE, MULTIMEDIA]
    if r in ("communications", "communication", "calls"):
        return [COMMUNICATIONS]
    raise ValueError("roles is all, default or communications")


def pick(endpoints: list[dict], name: str) -> dict:
    """Exactly one ACTIVE endpoint matching `name` (exact name, then id, then a unique part of the name)."""
    n = str(name or "").strip().lower()
    if not n:
        raise ValueError("say which device, e.g. 'headphones' or 'Speakers (Realtek)'")
    active = [e for e in endpoints if e["state"] == "active"]
    for test in (lambda e: e["name"].lower() == n, lambda e: e["id"].lower() == n,
                 lambda e: n in e["name"].lower() or n in e.get("description", "").lower() or n in e.get("interface", "").lower()):
        hits = [e for e in active if test(e)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise RuntimeError(f"more than one device matches '{name}': " + "; ".join(e["name"] for e in hits) + ". Say the full name.")
    off = [e for e in endpoints if e["state"] != "active" and n in e["name"].lower()]
    if off:
        raise RuntimeError(f"'{off[0]['name']}' is {off[0]['state']}, so Windows can't use it right now (plug it in or enable it in Sound settings)")
    raise RuntimeError(f"no active device matches '{name}'. Active: " + ("; ".join(e["name"] for e in active) or "none"))


class AudioDevices:
    def __init__(self, api=None, audit=None, run=subprocess.run):
        self._api = api
        self.audit = audit
        self.run = run

    @property
    def api(self):
        if self._api is None:
            self._api = CoreAudio()
        return self._api

    def inventory(self) -> dict:
        out = {}
        for flow, key in ((RENDER, "outputs"), (CAPTURE, "inputs")):
            eps = self.api.endpoints(flow)
            dflt = {role: self.api.default_id(flow, role) for role in (CONSOLE, COMMUNICATIONS)}
            for e in eps:
                e["default"] = e["id"] == dflt[CONSOLE]
                e["default_communications"] = e["id"] == dflt[COMMUNICATIONS]
            out[key] = eps
        return out

    def report(self, show_inactive: bool = False) -> str:
        inv = self.inventory()
        lines = []
        for key, label in (("outputs", "Speakers/headphones"), ("inputs", "Microphones")):
            eps = [e for e in inv[key] if show_inactive or e["state"] == "active"]
            lines.append(f"{label}:" if eps else f"{label}: none active")
            for e in eps:
                tags = [t for t, on in (("DEFAULT", e["default"]), ("calls default", e["default_communications"])) if on]
                st = "" if e["state"] == "active" else f" [{e['state']}]"
                lines.append(f"  {e['name']}{st}" + (f"  <- {', '.join(tags)}" if tags else ""))
        return "\n".join(lines)

    def set_default(self, kind: str, name: str, roles: str = "all") -> str:
        flow = kind_flow(kind)
        role_list = parse_roles(roles)
        target = pick(self.api.endpoints(flow), name)
        before = {r: self.api.default_id(flow, r) for r in role_list}
        if all(v == target["id"] for v in before.values()):
            return f"'{target['name']}' is already the Windows default {'speaker' if flow == RENDER else 'microphone'}."
        errors = []
        for r in role_list:
            try:
                self.api.set_default(target["id"], r)
            except RuntimeError as e:
                errors.append(f"{ROLE_NAMES[r]}: {e}")
        after = {r: self.api.default_id(flow, r) for r in role_list}
        ok = all(v == target["id"] for v in after.values())
        if self.audit is not None:
            self.audit.log("audio_default", kind="output" if flow == RENDER else "input", device=target["name"], roles=[ROLE_NAMES[r] for r in role_list],
                           ok=ok, errors=errors[:3])
        what = "speaker" if flow == RENDER else "microphone"
        if ok:
            return f"Windows' default {what} is now '{target['name']}' (read back from Windows for: {', '.join(ROLE_NAMES[r] for r in role_list)})."
        stuck = [ROLE_NAMES[r] for r in role_list if after[r] != target["id"]]
        return (f"Didn't fully work: Windows still reports a different default {what} for {', '.join(stuck)}"
                + (f" ({'; '.join(errors)})" if errors else "") + ". Open Settings > System > Sound to pick it there.")

    def test_tone(self, name: str = "") -> str:
        """Play a short beep on the named speaker (blank = the Windows default) through Pakman's own audio helper, and check which
        device the helper actually opened. Whether you HEARD it is something only you can confirm."""
        from . import platform as P
        dev = ""
        if str(name or "").strip():
            dev = pick(self.api.endpoints(RENDER), name)["name"]
        fd, rep = tempfile.mkstemp(prefix="pakman-tone-", suffix=".json")
        os.close(fd)
        try:
            args = ["tone", "--report-file", rep] + (["--device", dev] if dev else [])
            r = self.run(P.helper_cmd(*args), capture_output=True, text=True, timeout=30, creationflags=winps.CREATE_NO_WINDOW)
            try:
                with open(rep, encoding="utf-8") as f:
                    report = json.load(f)
            except (OSError, ValueError):
                report = {}
        finally:
            try:
                os.remove(rep)
            except OSError:
                pass
        played = str(report.get("device") or "")
        if r.returncode != 0 or not report.get("bytes"):
            tail = (r.stderr or "").strip().splitlines()[-1:] or ["no detail"]
            return f"The test tone didn't play on {dev or 'the default speaker'}: {tail[0][:200]}"
        if dev and dev.lower() not in played.lower() and played.lower() not in dev.lower():
            return f"A tone played, but on '{played}', not '{dev}'."
        return f"Played a {report.get('seconds', 0.6)} s test tone on '{played or dev or 'the default speaker'}'. Did you hear it?"
