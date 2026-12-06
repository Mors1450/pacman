"""PDF -> text without needing poppler: uses `pdftotext` when it is there (Linux), otherwise the pure-Python `pypdf` (bundled with the Windows app)."""
from __future__ import annotations

import shutil
import subprocess


def pdf_text(path, timeout: int = 90, max_pages: int = 400) -> str | None:
    """The text of the PDF, '' if it has none (a scan), or None if no PDF reader is available at all."""
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-q", "-layout", str(path), "-"], capture_output=True, text=True, timeout=timeout)
        return r.stdout
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        rd = PdfReader(str(path))
        if getattr(rd, "is_encrypted", False):
            try:
                rd.decrypt("")
            except Exception:  # noqa: BLE001
                return ""
        out = []
        for i, pg in enumerate(rd.pages):
            if i >= max_pages:
                break
            try:
                out.append(pg.extract_text() or "")
            except Exception:  # noqa: BLE001 - one odd page must not lose the whole document
                continue
        return "\n".join(out)
    except Exception:  # noqa: BLE001 - corrupt PDF
        return ""
