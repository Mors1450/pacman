"""Read documents so Pakman can understand homework sheets, PDFs, Word/PowerPoint files, web pages and images (OCR)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from ..util import ZIP_MEMBER_LIMIT, zip_read
from ..paths import expand as _expand

MAX_BYTES = 40 * 1024 * 1024


def _xml_text(xml: str) -> str:
    xml = re.sub(r"</w:p>|</a:p>|<w:br\s*/>|<w:tab\s*/>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    import html
    return html.unescape(re.sub(r"\n{3,}", "\n\n", xml)).strip()


def read(path: str, max_chars: int = 12000) -> str:
    p = Path(_expand(path))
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
            text = _xml_text(zip_read(z, "word/document.xml").decode("utf8", "replace"))
    elif ext == ".pptx":
        with zipfile.ZipFile(p) as z:
            slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
            budget = [ZIP_MEMBER_LIMIT]
            text = "\n\n".join(f"--- slide {i} ---\n" + _xml_text(zip_read(z, n, budget=budget).decode("utf8", "replace"))
                               for i, n in enumerate(slides, 1))
    elif ext == ".pdf":
        from .pdftext import pdf_text
        text = pdf_text(p)
        if text is None:
            raise RuntimeError("no PDF reader is installed (py -m pip install pypdf, or winget install --id oschwartz10612.Poppler -e)")
        if len(text.strip()) < 20:                       # scanned PDF: fall back to OCR if possible
            if shutil.which("pdftoppm") and shutil.which("tesseract"):
                import tempfile
                with tempfile.TemporaryDirectory() as td:
                    subprocess.run(["pdftoppm", "-r", "150", "-l", "6", "-png", str(p), f"{td}/pg"], timeout=120)
                    text = "\n".join(subprocess.run(["tesseract", str(f), "stdout"], capture_output=True, text=True, timeout=60).stdout
                                     for f in sorted(Path(td).glob("pg*.png")))
            else:
                text = text or "(scanned PDF: to read it, install Tesseract and Poppler: winget install --id UB-Mannheim.TesseractOCR -e, then winget install --id oschwartz10612.Poppler -e)"
    elif ext in (".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".gif", ".webp"):
        from ..intel.vision import ocr
        text = ocr(str(p))
    else:
        raise ValueError(f"don't know how to read '{ext or 'this'}' files (supported: text, code, html, docx, pptx, pdf, images)")
    text = text.strip()
    if not text:
        return "(no readable text found)"
    return text[:max_chars] + (f"\n...[truncated, {len(text)} chars total]" if len(text) > max_chars else "")


def _words_diff(a: str, b: str) -> str:
    """'the [-old-]{+new+} words' for one changed paragraph."""
    import difflib
    aw, bw = a.split(), b.split()
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=aw, b=bw, autojunk=False).get_opcodes():
        if tag == "equal":
            seg = aw[i1:i2]
            out.append(" ".join(seg if len(seg) <= 8 else seg[:3] + ["..."] + seg[-3:]))
        else:
            if i2 > i1:
                out.append("[-" + " ".join(aw[i1:i2]) + "-]")
            if j2 > j1:
                out.append("{+" + " ".join(bw[j1:j2]) + "+}")
    return " ".join(x for x in out if x)


def compare_text(old: str, new: str, name_a: str = "old", name_b: str = "new", max_items: int = 15) -> str:
    """Paragraph-level comparison of two versions, with word-level detail for changed paragraphs (blueprint 360)."""
    import difflib
    pa = [" ".join(x.split()) for x in old.splitlines() if x.strip()]
    pb = [" ".join(x.split()) for x in new.splitlines() if x.strip()]
    sm = difflib.SequenceMatcher(a=pa, b=pb, autojunk=False)
    added = removed = changed = 0
    items = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            for k in range(max(i2 - i1, j2 - j1)):
                a = pa[i1 + k] if i1 + k < i2 else ""
                b = pb[j1 + k] if j1 + k < j2 else ""
                if a and b and difflib.SequenceMatcher(a=a, b=b).ratio() >= 0.4:
                    changed += 1
                    items.append(f"CHANGED (paragraph {j1 + k + 1}): {_words_diff(a, b)[:400]}")
                else:
                    if a:
                        removed += 1
                        items.append(f"REMOVED: {a[:300]}")
                    if b:
                        added += 1
                        items.append(f"ADDED (paragraph {j1 + k + 1}): {b[:300]}")
        elif tag == "delete":
            removed += i2 - i1
            items += [f"REMOVED: {a[:300]}" for a in pa[i1:i2]]
        else:
            added += j2 - j1
            items += [f"ADDED (paragraph {j1 + 1 + n}): {b[:300]}" for n, b in enumerate(pb[j1:j2])]
    if not items:
        return f"{name_a} and {name_b} have the same text ({len(pa)} paragraphs); only formatting, if anything, differs."
    wa, wb = len(old.split()), len(new.split())
    head = (f"{name_b} vs {name_a}: {round(100 * sm.ratio())}% the same text; {changed} paragraph(s) changed, {added} added, "
            f"{removed} removed; {wb - wa:+,} words ({wa:,} -> {wb:,}). [-removed-] {{+added+}}")
    more = f"\n... and {len(items) - max_items} more change(s)." if len(items) > max_items else ""
    return head + "\n" + "\n".join(items[:max_items]) + more


def compare(path_a: str, path_b: str, max_items: int = 15) -> str:
    """Two versions of a document (any format read() understands, e.g. two .docx or a .docx and a .pdf)."""
    a, b = read(path_a, 400_000), read(path_b, 400_000)
    return compare_text(a, b, os.path.basename(path_a), os.path.basename(path_b), max_items)


def tables_from_docx(path: str) -> list[list[list[str]]]:
    import html as _h
    with zipfile.ZipFile(path) as z:
        xml = zip_read(z, "word/document.xml").decode("utf8", "replace")
    out = []
    for tbl in re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S):            # nested tables are rare; each top-level one is a table
        rows = []
        for tr in re.findall(r"<w:tr[ >].*?</w:tr>", tbl, re.S):
            cells = [_h.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", " ", tc))).strip()
                     for tc in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S)]
            rows.append([" ".join(c.split()) for c in cells])
        if rows:
            out.append(rows)
    return out


def tables_from_html(text: str) -> list[list[list[str]]]:
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tables, self.stack, self.cell = [], [], None

        def handle_starttag(self, tag, attrs):
            if tag == "table":
                self.stack.append([])
            elif tag == "tr" and self.stack:
                self.stack[-1].append([])
            elif tag in ("td", "th") and self.stack and self.stack[-1]:
                self.cell = []

        def handle_endtag(self, tag):
            if tag in ("td", "th") and self.cell is not None and self.stack and self.stack[-1]:
                self.stack[-1][-1].append(" ".join("".join(self.cell).split()))
                self.cell = None
            elif tag == "table" and self.stack:
                t = [r for r in self.stack.pop() if r]
                if t:
                    self.tables.append(t)

        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)

    p = P()
    p.feed(text)
    return p.tables


def extract_tables(path: str, folder: str | None = None) -> str:
    """Tables in a Word or web page document -> one CSV per table (opens in Excel), next to the file unless a folder is given."""
    import csv
    p = Path(_expand(path))
    if not p.is_file():
        raise FileNotFoundError(str(p))
    ext = p.suffix.lower()
    if ext == ".docx":
        tables = tables_from_docx(str(p))
    elif ext in (".html", ".htm"):
        tables = tables_from_html(p.read_text(encoding="utf-8", errors="replace"))
    else:
        raise ValueError("I can pull tables out of Word (.docx) and web pages (.html) files")
    if not tables:
        return f"No tables found in {p.name}."
    dest = Path(_expand(folder)) if folder else p.parent
    dest.mkdir(parents=True, exist_ok=True)
    made = []
    for i, t in enumerate(tables, 1):
        out = dest / f"{p.stem} table {i}.csv"
        tmp = out.with_suffix(".csv.tmp")
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:       # utf-8-sig: Excel shows accents correctly
            csv.writer(f).writerows(t)
        os.replace(tmp, out)
        made.append(f"{out} ({len(t)} rows x {max(len(r) for r in t)} columns)")
    return f"Saved {len(made)} table(s) as CSV (open in Excel):\n" + "\n".join(made)
