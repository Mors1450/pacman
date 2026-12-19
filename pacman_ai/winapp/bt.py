"""Bluetooth devices: which are paired, which are connected right now, what kind they are, and battery level where Windows
exposes it. Read-only.

  Paired devices + connection state   WinRT Windows.Devices.Bluetooth (BluetoothDevice / BluetoothLEDevice .ConnectionStatus),
                                      the documented API Windows Settings uses.
  Battery                             the PnP property {104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2 that Windows fills in for
                                      hands-free headsets and LE devices that report it (many devices don't).

Connecting or disconnecting ONE specific device is NOT offered: Windows has no supported user-mode API for it (Settings does it
through private interfaces), and the admin route (disabling the device's driver) is not the same thing and can leave it broken.
Pakman says so and can open Settings > Bluetooth instead. Turning the whole Bluetooth radio on/off is control_win.bluetooth()."""
from __future__ import annotations

import re

from . import winps

SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); if (-not $t.Wait(8000)) { throw 'timed out' }; $t.Result }
[Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Enumeration.DeviceInformationCollection, Windows.Devices.Enumeration, ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Bluetooth.BluetoothDevice, Windows.Devices.Bluetooth, ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Bluetooth.BluetoothLEDevice, Windows.Devices.Bluetooth, ContentType=WindowsRuntime] | Out-Null
$out = [ordered]@{ devices = @(); battery = @(); radio = ''; errors = @() }
try {
  [Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType=WindowsRuntime] | Out-Null
  $radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
  $bt = $radios | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1
  $out.radio = if ($bt) { [string]$bt.State } else { 'none' }
} catch { $out.errors += 'radio: ' + $_.Exception.Message }
foreach ($kind in 'classic', 'le') {
  try {
    if ($kind -eq 'classic') { $sel = [Windows.Devices.Bluetooth.BluetoothDevice]::GetDeviceSelectorFromPairingState($true) }
    else { $sel = [Windows.Devices.Bluetooth.BluetoothLEDevice]::GetDeviceSelectorFromPairingState($true) }
    $infos = Await ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($sel)) ([Windows.Devices.Enumeration.DeviceInformationCollection])
    foreach ($i in $infos) {
      $row = [ordered]@{ name = [string]$i.Name; type = $kind; id = [string]$i.Id; connected = $null; address = ''; category = '' }
      try {
        if ($kind -eq 'classic') {
          $d = Await ([Windows.Devices.Bluetooth.BluetoothDevice]::FromIdAsync($i.Id)) ([Windows.Devices.Bluetooth.BluetoothDevice])
          if ($d) { $row.category = [string]$d.ClassOfDevice.MajorClass + '/' + [string]$d.ClassOfDevice.MinorClass }
        } else {
          $d = Await ([Windows.Devices.Bluetooth.BluetoothLEDevice]::FromIdAsync($i.Id)) ([Windows.Devices.Bluetooth.BluetoothLEDevice])
          if ($d) { $row.category = [string]$d.Appearance.Category + '/' + [string]$d.Appearance.SubCategory }
        }
        if ($d) { $row.connected = ([string]$d.ConnectionStatus -eq 'Connected'); $row.address = '{0:X12}' -f $d.BluetoothAddress; $d.Dispose() }
      } catch { $out.errors += ($row.name + ': ' + $_.Exception.Message) }
      $out.devices += [pscustomobject]$row
    }
  } catch { $out.errors += ($kind + ': ' + $_.Exception.Message) }
}
try {
  Get-PnpDevice -PresentOnly -ErrorAction Stop | Where-Object { $_.InstanceId -match '^(BTHENUM|BTHLE|BTHLEDEVICE)\\' } | ForEach-Object {
    $p = Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue
    if ($p -and $p.Data -ne $null) { $out.battery += [pscustomobject]@{ instance = [string]$_.InstanceId; name = [string]$_.FriendlyName; percent = [int]$p.Data } }
  }
} catch { $out.errors += 'battery: ' + $_.Exception.Message }
$out | ConvertTo-Json -Depth 4 -Compress
"""

KINDS = {"audiovideo": "audio", "peripheral": "keyboard/mouse/controller", "phone": "phone", "computer": "computer", "wearable": "wearable",
         "imaging": "printer/camera", "health": "health", "toy": "toy", "networkaccesspoint": "network"}
LE_KINDS = {"keyboard": "keyboard", "mouse": "mouse", "gamepad": "controller", "joystick": "controller", "headset": "audio",
            "earbud": "audio", "headphones": "audio", "speaker": "audio", "watch": "watch", "phone": "phone", "computer": "computer",
            "humaninterfacedevice": "keyboard/mouse/controller", "pen": "pen"}


def address_in(instance_id: str) -> str:
    """The 12-hex-digit Bluetooth address inside a PnP instance id, or ''."""
    s = (instance_id or "").upper()
    m = re.search(r"DEV_([0-9A-F]{12})", s) or re.search(r"[&_\\]([0-9A-F]{12})(?:_C[0-9A-F]+)?$", s)
    return m.group(1) if m else ""


def kind_of(d: dict) -> str:
    cat = str(d.get("category") or "").lower()
    if d.get("type") == "le":
        # BluetoothLEAppearanceCategories / HID subcategories (numbers when WinRT returns the raw appearance)
        num = re.fullmatch(r"(\d+)/(\d+)", cat)
        if num:
            c, sub = int(num.group(1)), int(num.group(2))
            if c == 15:
                return {1: "keyboard", 2: "mouse", 3: "controller", 4: "controller", 5: "pen"}.get(sub, "keyboard/mouse/controller")
            return {1: "phone", 2: "computer", 3: "watch"}.get(c, "LE device")
        for k, v in LE_KINDS.items():
            if k in cat:
                return v
        return "LE device"
    major = cat.split("/")[0]
    return KINDS.get(major, "device")


def merge(raw: dict) -> dict:
    """One row per physical device (classic + LE entries of the same address merged), with battery attached by address."""
    battery_by_addr: dict[str, int] = {}
    for b in winps.as_list(raw.get("battery")):
        a = address_in(b.get("instance", ""))
        if a and b.get("percent") is not None:
            battery_by_addr[a] = int(b["percent"])
    rows: dict[str, dict] = {}
    for d in winps.as_list(raw.get("devices")):
        key = d.get("address") or d.get("id") or d.get("name")
        row = rows.setdefault(key, {"name": d.get("name") or "(unnamed)", "address": d.get("address", ""), "types": [], "connected": None,
                                    "kind": kind_of(d), "battery": None})
        row["types"].append(d.get("type"))
        if d.get("connected") is not None:
            row["connected"] = bool(row["connected"]) or bool(d["connected"])
        if row["kind"] in ("device", "LE device"):
            row["kind"] = kind_of(d)
        if row["address"] in battery_by_addr:
            row["battery"] = battery_by_addr[row["address"]]
    return {"radio": raw.get("radio") or "", "devices": sorted(rows.values(), key=lambda r: (not r["connected"], r["name"].lower())),
            "errors": winps.as_list(raw.get("errors"))}


def fmt_address(a: str) -> str:
    return ":".join(a[i:i + 2] for i in range(0, 12, 2)) if len(a) == 12 else a


def describe(info: dict) -> str:
    radio = info.get("radio")
    head = {"On": "Bluetooth is on.", "Off": "Bluetooth is OFF (say 'turn on bluetooth').", "none": "This PC has no Bluetooth radio.",
            "Disabled": "Bluetooth is disabled in Windows."}.get(radio, f"Bluetooth radio: {radio or 'unknown'}.")
    devs = info.get("devices") or []
    if not devs:
        return head + " No paired Bluetooth devices."
    lines = [head, f"{len(devs)} paired device(s):"]
    for d in devs:
        state = "connected" if d["connected"] else "not connected" if d["connected"] is False else "connection unknown"
        bat = f", battery {d['battery']}%" if d.get("battery") is not None else ""
        lines.append(f"  {d['name']} ({d['kind']}, {fmt_address(d['address'])}) - {state}{bat}")
    if info.get("errors"):
        lines.append("Some details Windows didn't give: " + "; ".join(str(e) for e in info["errors"][:3]))
    lines.append("Connecting or disconnecting one device isn't something Windows lets other apps do; use Settings > Bluetooth & devices.")
    return "\n".join(lines)


def devices(runner=None) -> dict:
    if runner is None:
        winps.need_windows()
    return merge(winps.run_json(SCRIPT, timeout=60, runner=runner) or {})


def report(runner=None) -> str:
    return describe(devices(runner))
