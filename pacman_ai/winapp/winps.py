"""Structured PowerShell for device adapters: a fixed script, arguments as JSON data, a JSON result on stdout.

Device names, printer names and job IDs come from users, other apps and Windows itself, so they are never pasted into script
text. The script is sent base64-encoded (-EncodedCommand, so no command-line quoting rules apply) and its arguments arrive as
base64 JSON in the PAKMAN_PS_ARGS environment variable, decoded into `$A`. A failure inside the script is caught and returned
as {"__error": message} so Windows' own message reaches the user (stderr from -EncodedCommand is CLIXML and unreadable)."""
from __future__ import annotations

import base64
import json
import os
import subprocess

from ..compat import CREATE_NO_WINDOW

ENV = "PAKMAN_PS_ARGS"
PRELUDE = ("$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; "
           "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
           f"$A = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:{ENV})) | ConvertFrom-Json; ")


def windows_ps_module_path(value: str) -> str:
    """Drop PowerShell 7 module folders from PSModulePath. When Pakman is started from a pwsh window (or CI), powershell.exe 5.1
    inherits pwsh's module paths and then fails to load its own built-in modules, e.g. Microsoft.PowerShell.Security
    (Get-AuthenticodeSignature). Windows PowerShell's own folders contain 'WindowsPowerShell' and are kept."""
    import re
    parts = [p for p in str(value or "").split(";") if p]                   # Windows separator
    keep = [p for p in parts if not re.search(r"[\\/](?:powershell)[\\/]", p, re.I) or re.search(r"windowspowershell", p, re.I)]
    return ";".join(keep)


def need_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("this works in the Windows app only")


def full_script(script: str) -> str:
    return PRELUDE + "try {\n" + script + "\n} catch { @{ __error = [string]$_.Exception.Message } | ConvertTo-Json -Compress }"


def argv_for(script: str) -> list[str]:
    enc = base64.b64encode(full_script(script).encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc]


def run_json(script: str, args: dict | None = None, timeout: float = 30, runner=None):
    """Run `script` (which must end by writing ONE JSON document) and return the parsed value.
    `runner` is subprocess.run; unit tests pass a labelled fake."""
    run = runner or subprocess.run
    env = dict(os.environ)
    env[ENV] = base64.b64encode(json.dumps(args or {}).encode("utf-8")).decode("ascii")
    for k in [k for k in env if k.upper() == "PSMODULEPATH"]:          # os.environ keys are upper-case on Windows
        env[k] = windows_ps_module_path(env[k])
    try:
        r = run(argv_for(script), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                env=env, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Windows didn't answer within {int(timeout)} s") from None
    except OSError as e:
        raise RuntimeError(f"couldn't start PowerShell: {e}") from None
    out = (r.stdout or "").strip()
    value = None
    if out:
        start = min([i for i in (out.find("{"), out.find("[")) if i >= 0], default=-1)
        try:
            value = json.loads(out[start:] if start >= 0 else out)
        except ValueError:
            raise RuntimeError("Windows returned something that isn't JSON: " + out[:160]) from None
    if isinstance(value, dict) and "__error" in value:
        raise RuntimeError(str(value["__error"]).strip()[:300] or "Windows reported an error")
    if r.returncode and value is None:
        raise RuntimeError(f"PowerShell exited with code {r.returncode}")
    return value


def as_list(v) -> list:
    """ConvertTo-Json turns a one-item array into a bare object and an empty one into nothing."""
    if v is None:
        return []
    return v if isinstance(v, list) else [v]
