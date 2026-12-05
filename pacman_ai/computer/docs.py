"""Read documents so PacMan can understand homework sheets, PDFs, Word/PowerPoint files, web pages and images (OCR)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

MAX_BYTES = 40 * 1024 * 1024


def _xml_text(xml: str) -> str:
    xml = re.sub(r"</w:p>|</a:p>|<w:br\s*/>|<w:tab\s*/>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    import html
    return html.unescape(re.sub(r"\n{3,}", "\n\n", xml)).strip()


def read(path: str, max_chars: int = 12000) -> str:
    p = Path(os.path.expanduser(path))
    if not p.is_file():
        raise FileNotFoundError(str(p))
    if p.stat().st_size > MAX_BYTES:
        raise ValueError("file is larger than 40 MB")
    ext = p.suffix.lower()
    if ext in (".txt", ".md", ".csv", ".tsv", ".json", ".py", ".js", ".html", ".htm", ".log", ".yml", ".yaml", ".rst", ".tex", ".c", ".cpp", ".java", ".sh"):
        text = p.read_text(errors="replace", encoding="utf-8")
        if ext in (".html", ".htm"):
            from .web import html_to_text
            text = html_to_text(text)[1]
    elif ext == ".docx":
        with zipfile.ZipFile(p) as z:
            text = _xml_text(z.read("word/document.xml").decode("utf8", "replace"))
    elif ext == ".pptx":
        with zipfile.ZipFile(p) as z:
            slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
            text = "\n\n".join(f"--- slide {i} ---\n" + _xml_text(z.read(n).decode("utf8", "replace")) for i, n in enumerate(slides, 1))
    elif ext == ".pdf":
        if not shutil.which("pdftotext"):
            raise RuntimeError("pdftotext isn't installed (sudo apt install poppler-utils)")
        r = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True, timeout=90)
        text = r.stdout
        if len(text.strip()) < 20:                       # scanned PDF: fall back to OCR if possible
            if shutil.which("pdftoppm") and shutil.which("tesseract"):
                import tempfile
                with tempfile.TemporaryDirectory() as td:
                    subprocess.run(["pdftoppm", "-r", "150", "-l", "6", "-png", str(p), f"{td}/pg"], timeout=120)
                    text = "\n".join(subprocess.run(["tesseract", str(f), "stdout"], capture_output=True, text=True, timeout=60).stdout
                                     for f in sorted(Path(td).glob("pg*.png")))
            else:
                text = text or "(scanned PDF: install tesseract-ocr and poppler-utils to read it)"
    elif ext in (".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".gif", ".webp"):
        from ..intel.vision import ocr
        text = ocr(str(p))
    else:
        raise ValueError(f"don't know how to read '{ext or 'this'}' files (supported: text, code, html, docx, pptx, pdf, images)")
    text = text.strip()
    if not text:
        return "(no readable text found)"
    return text[:max_chars] + (f"\n...[truncated, {len(text)} chars total]" if len(text) > max_chars else "")
