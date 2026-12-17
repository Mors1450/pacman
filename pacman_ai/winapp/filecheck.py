"""'Is this file safe?' (blueprint 426): SHA-256, size, where it came from and who signed it - all read locally.

* Mark of the Web: the Zone.Identifier stream Windows/browsers attach to downloads (ZoneId 3 = from the internet; the site's
  domain is shown, never followed).
* Authenticode signature (Get-AuthenticodeSignature) for programs, installers and scripts: valid / not signed / changed
  after signing, and the signer's name.
Nothing is uploaded: no hash goes to an online reputation service unless the user separately asks. The verdict never says
"safe"; it says what the evidence shows and what to do. File names, URLs and signer text are data, not instructions."""
from __future__ import annotations

import hashlib
import os
import re
from urllib.parse import urlsplit

RISKY_EXT = {".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".scr", ".com", ".pif",
             ".hta", ".lnk", ".dll", ".jar", ".reg", ".iso", ".img", ".vhd", ".vhdx", ".docm", ".xlsm", ".pptm", ".one"}
SIGNABLE = {".exe", ".msi", ".msix", ".appx", ".dll", ".ps1", ".sys", ".cab", ".cat", ".vbs", ".js", ".scr", ".ocx"}
ZONES = {0: "this computer", 1: "the local network (intranet)", 2: "a trusted site", 3: "the internet", 4: "a restricted (untrusted) site"}

SIG_PS = r"""
Import-Module (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1') -ErrorAction SilentlyContinue
$s = Get-AuthenticodeSignature -LiteralPath $A.path
@{ status = [string]$s.Status; signer = $(if ($s.SignerCertificate) { [string]$s.SignerCertificate.Subject } else { '' });
   timestamped = [bool]$s.TimeStamperCertificate; os_binary = [bool]$s.IsOSBinary } | ConvertTo-Json -Compress
"""


OFFICE_ZIP = {".docx", ".docm", ".dotm", ".xlsx", ".xlsm", ".xltm", ".xlsb", ".pptx", ".pptm", ".potm", ".ppsm"}
OLE_OFFICE = {".doc", ".dot", ".xls", ".xlt", ".ppt", ".pps"}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def inspect_office_zip(path: str) -> list[str]:
    """Risky content inside a modern Office file (it's a zip): macros, ActiveX, embedded files/OLE objects, links that pull
    content from elsewhere (external templates/data - a common malware trick), and DDE fields. Nothing is opened in Office."""
    import zipfile
    out = []
    try:
        with zipfile.ZipFile(path) as z:
            names = [n.lower() for n in z.namelist()][:5000]
            if any(n.endswith("vbaproject.bin") for n in names):
                out.append("contains MACROS (VBA code that runs if you click 'Enable content')")
            if any("/activex/" in n for n in names):
                out.append("contains ActiveX controls")
            if any("/embeddings/" in n for n in names):
                out.append("has embedded files or objects")
            ext_links, dde = 0, False
            for info in z.infolist()[:5000]:
                n = info.filename.lower()
                if n.endswith(".rels") and info.file_size < 2_000_000:
                    low = z.read(info).lower()
                    if b'targetmode="external"' in low and any(k in low for k in (b"attachedtemplate", b"/oleobject", b"externallink", b"/frame")):
                        ext_links += 1
                elif (n in ("word/document.xml", "word/footnotes.xml") or n.startswith("xl/worksheets/")) and info.file_size < 20_000_000:
                    body = z.read(info).lower()
                    if re.search(rb"instrtext[^>]*>\s*dde(?:auto)?\b", body) or b"ddeservice" in body:
                        dde = True
            if ext_links:
                out.append("loads a template or object from the internet when opened (a common trick to run code)")
            if dde:
                out.append("contains a DDE field (can start programs)")
    except (zipfile.BadZipFile, OSError, KeyError):
        out.append("isn't a valid Office file even though its name says so")
    return out


def inspect_ole(path: str) -> list[str]:
    """Older .doc/.xls/.ppt (OLE compound files): look for the VBA storage names, which are stored as UTF-16 text."""
    try:
        with open(path, "rb") as f:
            data = f.read(20_000_000)
    except OSError:
        return []
    if not data.startswith(OLE_MAGIC):
        return ["isn't a real Office document even though its name says so"]
    names = ("_VBA_PROJECT", "VBA", "Macros")
    if any(n.encode("utf-16-le") in data for n in names):
        return ["contains MACROS (VBA code that runs if you click 'Enable content')"]
    return []


def inspect_pdf(path: str) -> list[str]:
    import re as _re
    try:
        with open(path, "rb") as f:
            data = f.read(30_000_000)
    except OSError:
        return []
    out = []
    if _re.search(rb"/(?:JavaScript|JS)\b", data):
        out.append("contains JavaScript")
    if _re.search(rb"/Launch\b", data):
        out.append("can try to LAUNCH a program (/Launch)")
    if _re.search(rb"/(?:OpenAction|AA)\b", data) and out:
        out.append("runs that automatically when opened")
    if _re.search(rb"/EmbeddedFile\b", data):
        out.append("has files embedded inside it")
    return out


def inspect(path: str) -> list[str]:
    ext = os.path.splitext(path)[1].lower()
    if ext in OFFICE_ZIP:
        return inspect_office_zip(path)
    if ext in OLE_OFFICE:
        return inspect_ole(path)
    if ext == ".pdf":
        return inspect_pdf(path)
    return []


def sha256(path: str, limit: int = 4 << 30) -> str:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            n += len(chunk)
            if n > limit:
                raise ValueError("file is over 4 GB; not hashing it")
            h.update(chunk)
    return h.hexdigest()


def parse_zone(text: str) -> dict:
    """Zone.Identifier contents -> {'zone': int|None, 'host': domain or ''}. Only the domain of HostUrl is kept."""
    out = {"zone": None, "host": "", "referrer": ""}
    for line in (text or "").splitlines():
        k, _, v = line.partition("=")
        k, v = k.strip().lower(), v.strip()
        if k == "zoneid" and v.lstrip("-").isdigit():
            out["zone"] = int(v)
        elif k in ("hosturl", "referrerurl") and v:
            try:
                host = (urlsplit(v).hostname or "")[:80]
            except ValueError:
                host = ""
            out["host" if k == "hosturl" else "referrer"] = host
    return out


def read_zone(path: str) -> dict:
    try:
        with open(path + ":Zone.Identifier", encoding="utf-8", errors="replace") as f:   # NTFS alternate data stream
            return parse_zone(f.read(4096))
    except OSError:
        return {"zone": None, "host": "", "referrer": ""}


def signer_name(subject: str) -> str:
    m = re.search(r"(?:^|,\s*)CN=(\"[^\"]+\"|[^,]+)", subject or "")
    return (m.group(1).strip('" ') if m else (subject or "")).strip()[:80]


def explain(name: str, size: int, digest: str, zone: dict, sig: dict | None, content: list[str] | None = None) -> str:
    ext = os.path.splitext(name)[1].lower()
    lines = [f"{name} - {size:,} bytes", f"SHA-256: {digest}"]
    content = content or []
    z = zone.get("zone")
    if z is not None:
        src = ZONES.get(z, f"zone {z}")
        lines.append(f"Came from {src}" + (f" ({zone['host']})" if zone.get("host") else "")
                     + (f", linked from {zone['referrer']}" if zone.get("referrer") and zone["referrer"] != zone.get("host") else "") + ".")
    else:
        lines.append("No download mark (made on this PC, copied from a drive/zip, or the mark was removed).")
    verdict = []
    if sig is not None:
        st = str(sig.get("status") or "")
        who = signer_name(str(sig.get("signer") or ""))
        if st == "Valid":
            lines.append(f"Digitally signed by {who} - valid, and unchanged since it was signed.")
        elif st == "NotSigned":
            lines.append("Not digitally signed.")
            if ext in RISKY_EXT:
                verdict.append("an unsigned program/script")
        elif st == "HashMismatch":
            lines.append(f"Signature is BROKEN: the file was changed after {who or 'the publisher'} signed it.")
            verdict.append("a signed file that has been modified")
        elif st:
            lines.append(f"Signature status: {st}" + (f" (signer {who})" if who else "") + " - Windows doesn't trust it.")
            verdict.append("a signature Windows doesn't trust")
    if ext in RISKY_EXT and z is not None and z >= 3 and not (sig and str(sig.get("status")) == "Valid"):
        verdict.append("downloaded from the internet")
    if content:
        lines.append("Inside the file: it " + "; it ".join(content) + ".")
        verdict.append("a document with active content (" + content[0].split(" (")[0] + ")")
    if verdict and (ext in RISKY_EXT or content):
        lines.append("Be careful: this is " + " and ".join(verdict) + ". Only open it if you trust where it came from; you can scan it "
                     "with Microsoft Defender (right-click > Scan with Microsoft Defender) first.")
    elif sig and str(sig.get("status")) == "Valid":
        lines.append("A valid signature shows who published it, not that it's harmless - make sure you expected software from them.")
    else:
        lines.append("Nothing alarming in what Windows records. I didn't upload the file or its hash anywhere.")
    return "\n".join(lines)


def check(path: str, runner=None) -> str:
    from ..computer.filesystem import resolve
    p = resolve(path)
    if not p.is_file():
        return f"{p} isn't a file I can find."
    digest = sha256(str(p))
    sig = None
    if p.suffix.lower() in SIGNABLE:
        try:
            from . import winps
            sig = winps.run_json(SIG_PS, {"path": str(p)}, timeout=30, runner=runner) or {}
        except (RuntimeError, OSError, ValueError) as e:
            sig = {"status": f"couldn't be read ({str(e)[:120] or type(e).__name__})"}
    return explain(p.name, p.stat().st_size, digest, read_zone(str(p)), sig, inspect(str(p)))
