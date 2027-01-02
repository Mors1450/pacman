"""Edit EXISTING Word, Excel and PowerPoint files (blueprint 350): replace text in a .docx or .pptx, add a
paragraph to a .docx, read and set cells in an .xlsx. No Office needed and nothing installed: the file is a zip of XML parts,
and only the parts that change are rewritten - every other part is copied byte for byte. Each edit keeps a backup copy
first, writes the new file whole (temp file + replace), then re-opens it and reads the change back before reporting it.

Honest limits: a replaced phrase that spans differently formatted pieces of one paragraph takes the formatting of the
paragraph's first piece; cells are written as plain text or numbers (formulas are left alone, and the workbook is marked
to recalculate when Excel opens it)."""
from __future__ import annotations

import os
import re
import shutil
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from ..util import ZIP_MEMBER_LIMIT, zip_read

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


class OfficeEditError(ValueError):
    pass


# ------------------------------------------------------------------ shared plumbing
def _open(path: str, kinds: tuple[str, ...]) -> Path:
    raw = Path(os.path.expanduser(str(path or "").strip().strip('"')))
    p = raw.resolve()
    if not raw.is_absolute() and not p.is_file():                  # a bare name: look in the usual places, never guess between two
        home = Path(os.path.expanduser("~"))
        hits = [c for c in (home / d / raw for d in ("Documents", "Desktop", "Downloads", "OneDrive/Documents")) if c.is_file()]
        if len(hits) > 1:
            raise OfficeEditError(f"there is more than one {raw.name}: " + ", ".join(str(h) for h in hits) + ". Say which (the full path).")
        if hits:
            p = hits[0].resolve()
    if p.suffix.lower() not in kinds:
        raise OfficeEditError(f"{p.name} isn't a {' or '.join(kinds)} file")
    if not p.is_file():
        raise OfficeEditError(f"{p} doesn't exist")
    if p.name.startswith("~$"):
        raise OfficeEditError("that's Office's temporary lock file, not the document")
    try:
        with zipfile.ZipFile(p) as z:
            z.testzip()
    except zipfile.BadZipFile:
        raise OfficeEditError(f"{p.name} isn't a valid Office file (it may be an old .doc/.xls/.ppt, or damaged)") from None
    return p


def _backup(p: Path) -> Path:
    from .. import paths
    d = paths.sub("backups") / "office"
    d.mkdir(parents=True, exist_ok=True)
    b = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{p.name}"
    i = 1
    while b.exists():
        b = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{i}-{p.name}"
        i += 1
    shutil.copy2(p, b)
    return b


def _rewrite(p: Path, changed: dict[str, bytes]) -> None:
    """Write a new zip with `changed` parts replaced and every other part copied as-is, then swap it in."""
    tmp = p.with_name(p.name + ".pakman-tmp")
    try:
        with zipfile.ZipFile(p) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
            budget = [ZIP_MEMBER_LIMIT * 4]
            have = set()
            for info in src.infolist():
                data = changed[info.filename] if info.filename in changed else zip_read(src, info, budget=budget)
                dst.writestr(info, data)
                have.add(info.filename)
            for name, data in changed.items():                       # new parts (a new slide)
                if name not in have:
                    dst.writestr(name, data)
        os.replace(tmp, p)
    except PermissionError:
        raise OfficeEditError(f"{p.name} is open in another program (probably Office). Close it there and ask again.") from None
    finally:
        if tmp.exists():
            tmp.unlink()


# ------------------------------------------------------------------ text in paragraphs (Word w:p/w:t, PowerPoint a:p/a:t)
def _replace_in_paragraphs(xml: str, p_tag: str, t_tag: str, find: str, repl: str) -> tuple[str, int]:
    count = 0
    t_re = re.compile(rf"(<{t_tag}(?:\s[^>]*)?>)(.*?)(</{t_tag}>)", re.S)

    def para(m):
        nonlocal count
        body = m.group(0)
        parts = t_re.findall(body)
        if not parts:
            return body
        from html import unescape
        text = "".join(unescape(x[1]) for x in parts)
        n = text.count(find)
        if not n:
            return body
        count += n
        new = text.replace(find, repl)
        first = [True]

        def piece(tm):
            if first[0]:
                first[0] = False
                open_tag = tm.group(1)
                if t_tag == "w:t" and "xml:space" not in open_tag:
                    open_tag = open_tag[:-1] + ' xml:space="preserve">'
                return open_tag + escape(new) + tm.group(3)
            return tm.group(1) + tm.group(3)
        return t_re.sub(piece, body)
    out = re.sub(rf"<{p_tag}(?:\s[^>]*)?>.*?</{p_tag}>", para, xml, flags=re.S)
    return out, count


def _paragraph_texts(xml: str, p_tag: str, t_tag: str) -> list[str]:
    from html import unescape
    t_re = re.compile(rf"<{t_tag}(?:\s[^>]*)?>(.*?)</{t_tag}>", re.S)
    return ["".join(unescape(x) for x in t_re.findall(m.group(0)))
            for m in re.finditer(rf"<{p_tag}(?:\s[^>]*)?>.*?</{p_tag}>", xml, re.S)]


def _parts(p: Path) -> list[str]:
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
    if p.suffix.lower() == ".docx":
        return [n for n in names if re.fullmatch(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml", n)]
    return sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))


def replace_text(path: str, find: str, replace: str) -> str:
    """Replace every `find` with `replace` in a .docx (body, headers, footers, notes) or .pptx (all slides)."""
    if not find:
        raise OfficeEditError("say what text to replace")
    p = _open(path, (".docx", ".pptx"))
    tags = ("w:p", "w:t") if p.suffix.lower() == ".docx" else ("a:p", "a:t")
    changed, total = {}, 0
    with zipfile.ZipFile(p) as z:
        for part in _parts(p):
            xml = zip_read(z, part).decode("utf-8")
            new, n = _replace_in_paragraphs(xml, *tags, find, replace)
            if n:
                changed[part], total = new.encode("utf-8"), total + n
    if not total:
        return f"'{find}' isn't in {p.name}, so nothing changed."
    backup = _backup(p)
    _rewrite(p, changed)
    with zipfile.ZipFile(p) as z:                                           # read it back
        left = sum("".join(_paragraph_texts(zip_read(z, part).decode("utf-8"), *tags)).count(find) for part in changed)
        now = sum("".join(_paragraph_texts(zip_read(z, part).decode("utf-8"), *tags)).count(replace) for part in changed) if replace else 0
    if left and find not in replace:
        raise OfficeEditError(f"I wrote {p.name} but '{find}' is still in it {left} time(s); the original is kept at {backup}")
    return (f"Replaced {total} occurrence(s) of '{find}' with '{replace}' in {p.name} (checked by reading the file back"
            + (f": '{replace}' now appears {now} time(s)" if replace else "") + f"). Backup of the original: {backup}")


def append_paragraph(path: str, text: str) -> str:
    """Add a paragraph at the end of a .docx body."""
    if not str(text or "").strip():
        raise OfficeEditError("say what to add")
    p = _open(path, (".docx",))
    with zipfile.ZipFile(p) as z:
        xml = zip_read(z, "word/document.xml").decode("utf-8")
    paras = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>' for line in str(text).splitlines() or [""])
    m = re.search(r"<w:sectPr[\s>]", xml)
    end = xml.rfind("</w:body>")
    if end < 0:
        raise OfficeEditError(f"{p.name} has no document body I recognise")
    at = m.start() if m and m.start() < end else end
    new = xml[:at] + paras + xml[at:]
    backup = _backup(p)
    _rewrite(p, {"word/document.xml": new.encode("utf-8")})
    with zipfile.ZipFile(p) as z:
        texts = _paragraph_texts(zip_read(z, "word/document.xml").decode("utf-8"), "w:p", "w:t")
    last = [t for t in texts if t.strip()][-len(str(text).splitlines()):]
    if [x.strip() for x in last] != [x.strip() for x in str(text).splitlines() if x.strip()]:
        raise OfficeEditError(f"I wrote {p.name} but the new text doesn't read back at the end; the original is at {backup}")
    return f"Added {len(str(text).splitlines())} paragraph(s) at the end of {p.name} (checked by reading it back). Backup: {backup}"


# ------------------------------------------------------------------ Excel cells
_REF = re.compile(r"^([A-Za-z]{1,3})([1-9]\d{0,6})$")


def _col_num(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def _sheet_part(z: zipfile.ZipFile, sheet: str) -> tuple[str, str]:
    wb = zip_read(z, "xl/workbook.xml").decode("utf-8")
    rels = zip_read(z, "xl/_rels/workbook.xml.rels").decode("utf-8")
    sheets = re.findall(r'<sheet\b[^>]*\bname="([^"]*)"[^>]*\br:id="([^"]*)"', wb)
    if not sheets:
        raise OfficeEditError("the workbook lists no sheets")
    from html import unescape
    want = str(sheet or "").strip().lower()
    pick = next(((n, r) for n, r in sheets if unescape(n).lower() == want), None) if want else sheets[0]
    if pick is None:
        raise OfficeEditError(f"no sheet called '{sheet}' (sheets: {', '.join(unescape(n) for n, _ in sheets)})")
    target = re.search(rf'<Relationship\b[^>]*\bId="{re.escape(pick[1])}"[^>]*\bTarget="([^"]+)"', rels) or \
        re.search(rf'<Relationship\b[^>]*\bTarget="([^"]+)"[^>]*\bId="{re.escape(pick[1])}"', rels)
    if not target:
        raise OfficeEditError("the workbook's sheet links are damaged")
    t = target.group(1).lstrip("/")
    return unescape(pick[0]), (t if t.startswith("xl/") else "xl/" + t)


def _shared(z: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in z.namelist():
        return []
    from html import unescape
    xml = zip_read(z, "xl/sharedStrings.xml").decode("utf-8")
    return ["".join(unescape(t) for t in re.findall(r"<t(?:\s[^>]*)?>(.*?)</t>", si, re.S))
            for si in re.findall(r"<si>(.*?)</si>", xml, re.S)]


def _cell_value(cell_xml: str, shared: list[str]) -> str:
    from html import unescape
    t = re.search(r'\bt="([^"]+)"', cell_xml.split(">", 1)[0])
    kind = t.group(1) if t else ""
    if kind == "inlineStr":
        return "".join(unescape(x) for x in re.findall(r"<t(?:\s[^>]*)?>(.*?)</t>", cell_xml, re.S))
    v = re.search(r"<v>(.*?)</v>", cell_xml, re.S)
    if not v:
        return ""
    if kind == "s":
        i = int(v.group(1))
        return shared[i] if 0 <= i < len(shared) else ""
    return unescape(v.group(1))


def get_cell(path: str, ref: str, sheet: str = "") -> str:
    p = _open(path, (".xlsx", ".xlsm"))
    m = _REF.match(str(ref or "").strip())
    if not m:
        raise OfficeEditError(f"'{ref}' isn't a cell like B2")
    ref = ref.strip().upper()
    with zipfile.ZipFile(p) as z:
        name, part = _sheet_part(z, sheet)
        xml = zip_read(z, part).decode("utf-8")
        cell = re.search(rf'<c\b[^>]*\br="{ref}"[^>]*?(?:/>|>.*?</c>)', xml, re.S)
        return _cell_value(cell.group(0), _shared(z)) if cell else ""


def set_cell(path: str, ref: str, value, sheet: str = "", backup: bool = True) -> str:
    """Set one cell to a number or text. A formula in that cell is replaced only if you asked for that cell."""
    p = _open(path, (".xlsx", ".xlsm"))
    m = _REF.match(str(ref or "").strip())
    if not m:
        raise OfficeEditError(f"'{ref}' isn't a cell like B2")
    ref, row = ref.strip().upper(), int(m.group(2))
    sval = str(value if value is not None else "")
    number = re.fullmatch(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", sval.strip()) is not None
    style = ""
    with zipfile.ZipFile(p) as z:
        name, part = _sheet_part(z, sheet)
        xml = zip_read(z, part).decode("utf-8")
        wb = zip_read(z, "xl/workbook.xml").decode("utf-8")
    old = re.search(rf'<c\b[^>]*\br="{ref}"[^>]*?(?:/>|>.*?</c>)', xml, re.S)
    if old:
        s = re.search(r'\bs="(\d+)"', old.group(0).split(">", 1)[0])
        style = f' s="{s.group(1)}"' if s else ""
    new_cell = (f'<c r="{ref}"{style}><v>{sval.strip()}</v></c>' if number else
                f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{escape(sval)}</t></is></c>')
    if old:
        xml = xml[:old.start()] + new_cell + xml[old.end():]
    else:
        rowm = re.search(rf'<row\b[^>]*\br="{row}"[^>]*?(?:/>|>.*?</row>)', xml, re.S)
        if rowm:
            r = rowm.group(0)
            if r.endswith("/>"):
                r2 = r[:-2] + ">" + new_cell + "</row>"
            else:
                cells = list(re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"', r))
                after = next((c for c in cells if _col_num(c.group(1)) > _col_num(m.group(1))), None)
                at = rowm.start() + after.start() if after else rowm.start() + len(r) - len("</row>")
                r2 = None
                xml = xml[:at] + new_cell + xml[at:]
            if r2 is not None:
                xml = xml[:rowm.start()] + r2 + xml[rowm.end():]
        else:
            data = re.search(r"<sheetData\s*/>|<sheetData(?:\s[^>]*)?>", xml)
            if not data:
                raise OfficeEditError(f"sheet '{name}' has no cell data area I recognise")
            if data.group(0).endswith("/>"):
                xml = xml[:data.start()] + f'<sheetData><row r="{row}">{new_cell}</row></sheetData>' + xml[data.end():]
            else:
                rows = list(re.finditer(r'<row\b[^>]*\br="(\d+)"', xml))
                after = next((x for x in rows if int(x.group(1)) > row), None)
                at = after.start() if after else xml.index("</sheetData>")
                xml = xml[:at] + f'<row r="{row}">{new_cell}</row>' + xml[at:]
    changed = {part: xml.encode("utf-8")}
    if "fullCalcOnLoad" not in wb:                                            # formulas refresh when Excel opens it
        wb2 = re.sub(r"<calcPr\b", '<calcPr fullCalcOnLoad="1"', wb, count=1) if "<calcPr" in wb else \
            wb.replace("</workbook>", '<calcPr fullCalcOnLoad="1"/></workbook>')
        changed["xl/workbook.xml"] = wb2.encode("utf-8")
    backup = _backup(p) if backup else "(made before this change)"
    _rewrite(p, changed)
    got = get_cell(str(p), ref, name)
    if got.strip() != sval.strip():
        raise OfficeEditError(f"I wrote {p.name} but {ref} reads back as '{got}', not '{sval}'; the original is at {backup}")
    return f"Set {name}!{ref} to '{sval}' in {p.name} (checked by reading it back). Backup: {backup}"


def _col_letters(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _rows(z: zipfile.ZipFile, part: str) -> list[tuple[int, dict[int, str]]]:
    """[(row number, {column number: shown value})] for every row with a cell, in order."""
    xml = zip_read(z, part).decode("utf-8")
    shared = _shared(z)
    out = []
    for rm in re.finditer(r'<row\b[^>]*\br="(\d+)"[^>]*?(?:/>|>(.*?)</row>)', xml, re.S):
        cells = {}
        for cm in re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"[^>]*?(?:/>|>.*?</c>)', rm.group(2) or "", re.S):
            v = _cell_value(cm.group(0), shared)
            f = re.search(r"<f>(.*?)</f>", cm.group(0), re.S)
            if f and v == "":
                from html import unescape
                v = "=" + unescape(f.group(1))
            if v != "":
                cells[_col_num(cm.group(1))] = v
        if cells:
            out.append((int(rm.group(1)), cells))
    return out


def read_sheet(path: str, sheet: str = "", max_rows: int = 40) -> str:
    """The used cells of a sheet as a small table (row numbers and column letters), at most `max_rows` rows."""
    p = _open(path, (".xlsx", ".xlsm"))
    with zipfile.ZipFile(p) as z:
        name, part = _sheet_part(z, sheet)
        rows = _rows(z, part)
    if not rows:
        return f"{p.name} › {name} is empty."
    cols = sorted({c for _, cells in rows for c in cells})
    shown = rows[:max(1, min(int(max_rows), 500))]
    lines = ["     " + " | ".join(_col_letters(c) for c in cols)]
    for r, cells in shown:
        lines.append(f"{r:>4} " + " | ".join(str(cells.get(c, ""))[:40] for c in cols))
    more = f"\n(+{len(rows) - len(shown)} more rows)" if len(rows) > len(shown) else ""
    return f"{p.name} › {name} ({len(rows)} rows used):\n" + "\n".join(lines) + more


def append_row(path: str, values, sheet: str = "") -> str:
    """Add one row under the last used row, starting in the sheet's first used column (A for an empty sheet).
    Every cell is read back; the original is backed up first."""
    if isinstance(values, str):
        values = [v.strip() for v in re.split(r"\s*[,;|]\s*", values)]
    values = [str(v) for v in (values or [])]
    if not values or not any(v.strip() for v in values):
        raise OfficeEditError("give the values for the new row, e.g. '27 Dec, coffee, 4.50'")
    if len(values) > 200:
        raise OfficeEditError("that's more than 200 columns")
    p = _open(path, (".xlsx", ".xlsm"))
    with zipfile.ZipFile(p) as z:
        name, part = _sheet_part(z, sheet)
        rows = _rows(z, part)
        xml = zip_read(z, part).decode("utf-8")
    last = max((int(n) for n in re.findall(r'<row\b[^>]*\br="(\d+)"', xml)), default=0)
    used_last = rows[-1][0] if rows else 0
    row = max(last, used_last) + 1 if rows else 1
    first = min((c for _, cells in rows for c in cells), default=1)
    if row > 1048576:
        raise OfficeEditError("the sheet is full")
    refs, backup = [], _backup(p)
    for i, v in enumerate(values):
        if v == "":
            continue
        ref = f"{_col_letters(first + i)}{row}"
        set_cell(str(p), ref, v, name, backup=False)           # each one inserted in order and read back
        refs.append(ref)
    got = [get_cell(str(p), r, name) for r in refs]
    want = [v for v in values if v != ""]
    if [g.strip() for g in got] != [w.strip() for w in want]:
        raise OfficeEditError(f"I added row {row} to {p.name} but it reads back as {got}")
    return f"Added row {row} to {p.name} › {name}: {', '.join(want)} (checked by reading it back). Backup: {backup}"


def texts(path: str, max_items: int = 20000) -> list[str]:
    """The readable text pieces of an Office file, in reading order: Word paragraphs (body, headers, footers), PowerPoint
    paragraphs slide by slide, or Excel cells row by row (every sheet). Used to pick ONE value out ('the total')."""
    p = _open(path, (".docx", ".pptx", ".xlsx", ".xlsm"))
    out: list[str] = []
    with zipfile.ZipFile(p) as z:
        if p.suffix.lower() in (".docx", ".pptx"):
            tags = ("w:p", "w:t") if p.suffix.lower() == ".docx" else ("a:p", "a:t")
            for part in _parts(p):
                out += [t for t in _paragraph_texts(zip_read(z, part).decode("utf-8"), *tags) if t.strip()]
        else:
            parts = sorted((n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                           key=lambda n: int(re.findall(r"\d+", n)[-1]))
            for part in parts:
                for _r, cells in _rows(z, part):
                    out += [str(cells[c]) for c in sorted(cells)]
    return out[:max_items]


# ------------------------------------------------------------------ PowerPoint: add a slide to an existing deck
P_NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _rel_target(rels: str, rid: str) -> str:
    m = re.search(rf'<Relationship\b[^>]*\bId="{re.escape(rid)}"[^>]*>', rels)
    t = re.search(r'\bTarget="([^"]+)"', m.group(0)) if m else None
    return t.group(1) if t else ""


def _deck_order(z: zipfile.ZipFile) -> list[str]:
    """Slide part names in the order the deck shows them (presentation.xml's slide list)."""
    pres = zip_read(z, "ppt/presentation.xml").decode("utf-8")
    rels = zip_read(z, "ppt/_rels/presentation.xml.rels").decode("utf-8")
    out = []
    for rid in re.findall(r'<p:sldId\b[^>]*\br:id="([^"]+)"', pres):
        t = _rel_target(rels, rid).lstrip("/")
        out.append(t if t.startswith("ppt/") else "ppt/" + t)
    return out


def _slide_title(xml: str) -> str:
    from html import unescape
    for sp in re.findall(r"<p:sp>.*?</p:sp>", xml, re.S):
        if re.search(r'<p:ph\b[^>]*\btype="(?:title|ctrTitle)"', sp):
            return " ".join(unescape(t) for t in re.findall(r"<a:t>(.*?)</a:t>", sp, re.S)).strip()
    return ""


def slide_titles(path: str) -> list[str]:
    p = _open(path, (".pptx",))
    with zipfile.ZipFile(p) as z:
        return [_slide_title(zip_read(z, n).decode("utf-8")) for n in _deck_order(z)]


def _layout_for(z: zipfile.ZipFile, order: list[str]) -> tuple[str, str, str]:
    """(layout part, title ph xml, body ph xml) - the layout of the last slide that has a title and a body, else any
    layout in the deck with both. Placeholders are copied from the layout so the new slide inherits its look."""
    names = set(z.namelist())

    def phs(layout):
        xml = zip_read(z, layout).decode("utf-8")
        title = body = None
        for ph in re.findall(r"<p:ph\b[^>]*/>|<p:ph\b[^>]*>.*?</p:ph>", xml, re.S):
            typ = (re.search(r'\btype="([^"]+)"', ph) or [None, ""])[1]
            idx = (re.search(r'\bidx="(\d+)"', ph) or [None, ""])[1]
            if typ in ("title", "ctrTitle") and title is None:
                title = f'<p:ph type="{typ}"/>'
            elif typ in ("", "body", "obj") and idx and body is None:
                body = f'<p:ph{" type=" + chr(34) + typ + chr(34) if typ else ""} idx="{idx}"/>'
        return title, body

    cands = []
    for n in reversed(order):
        rp = n.replace("ppt/slides/", "ppt/slides/_rels/") + ".rels"
        if rp in names:
            rels = zip_read(z, rp).decode("utf-8")
            m = re.search(r'Target="\.\./slideLayouts/(slideLayout\d+\.xml)"', rels)
            if m:
                cands.append("ppt/slideLayouts/" + m.group(1))
    cands += sorted(n for n in names if re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", n))
    for layout in dict.fromkeys(cands):
        if layout in names:
            t, b = phs(layout)
            if t and b:
                return layout, t, b, "<p:spPr/>", "<p:spPr/>", ""
    # the layout has no placeholders (slides carry their own positions): copy the last title+text slide's boxes instead
    for n, layout in zip(reversed(order), cands):
        xml = zip_read(z, n).decode("utf-8") if n in names else ""
        t = b = None
        for spx in re.findall(r"<p:sp>.*?</p:sp>", xml, re.S):
            ph = re.search(r"<p:ph\b[^>]*/>", spx)
            pr = re.search(r"<p:spPr\b.*?</p:spPr>|<p:spPr\s*/>", spx, re.S)
            if not ph:
                continue
            if re.search(r'type="(?:title|ctrTitle)"', ph.group(0)) and t is None:
                t = (ph.group(0), pr.group(0) if pr else "<p:spPr/>")
            elif re.search(r'idx="\d+"', ph.group(0)) and not re.search(r'type="(?:dt|ftr|sldNum|pic)"', ph.group(0)) and b is None:
                ppr = re.search(r"<a:pPr\b[^>]*/>|<a:pPr\b.*?</a:pPr>", spx, re.S)     # its bullet style, if the slide set one
                b = (ph.group(0), pr.group(0) if pr else "<p:spPr/>", ppr.group(0) if ppr else "")
        if t and b:
            return layout, t[0], b[0], t[1], b[1], b[2]
    raise OfficeEditError("this deck has no slide layout with a title and a text box, so I can't add a matching slide")


def add_slide(path: str, title: str, bullets=None, after: int | None = None) -> str:
    """Add a title + bullets slide to an EXISTING .pptx, using the deck's own layout (so it matches its design), at the
    end or after slide `after`. Backed up first; the deck is re-read to check the slide is there, in place, with that text."""
    title = str(title or "").strip()
    if not title:
        raise OfficeEditError("say the new slide's title")
    if isinstance(bullets, str):
        bullets = [b.strip() for b in re.split(r"\s*(?:\n|;|\|)\s*", bullets) if b.strip()]
    bullets = [str(b).strip().lstrip("-*•").strip() for b in (bullets or []) if str(b).strip().lstrip("-*•").strip()]
    p = _open(path, (".pptx",))
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        order = _deck_order(z)
        pres = zip_read(z, "ppt/presentation.xml").decode("utf-8")
        prels = zip_read(z, "ppt/_rels/presentation.xml.rels").decode("utf-8")
        ctypes = zip_read(z, "[Content_Types].xml").decode("utf-8")
        layout, t_ph, b_ph, t_pr, b_pr, b_ppr = _layout_for(z, order)
    n = 1 + max([int(x) for x in re.findall(r"ppt/slides/slide(\d+)\.xml", " ".join(names))] or [0])
    part = f"ppt/slides/slide{n}.xml"
    rids = [int(x) for x in re.findall(r'\bId="rId(\d+)"', prels)]
    rid = f"rId{max(rids or [0]) + 1}"
    sid = max([int(x) for x in re.findall(r'<p:sldId\b[^>]*\bid="(\d+)"', pres)] or [255]) + 1

    def sp(i, name, ph, pr, paras):
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{escape(name)}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
                f'<p:nvPr>{ph}</p:nvPr></p:nvSpPr>{pr}<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>')
    tpara = f'<a:p><a:r><a:rPr lang="en-US" dirty="0"/><a:t>{escape(title)}</a:t></a:r></a:p>'
    bparas = "".join(f'<a:p>{b_ppr}<a:r><a:rPr lang="en-US" dirty="0"/><a:t>{escape(b)}</a:t></a:r></a:p>' for b in bullets) \
        or '<a:p><a:endParaRPr lang="en-US"/></a:p>'
    slide = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld {P_NS}><p:cSld><p:spTree>'
             '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
             + sp(2, "Title 1", t_ph, t_pr, tpara) + sp(3, "Content Placeholder 2", b_ph, b_pr, bparas) +
             '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')
    srels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             f'<Relationship Id="rId1" Type="{_REL}/slideLayout" Target="../slideLayouts/{layout.rsplit("/", 1)[1]}"/></Relationships>')
    prels2 = prels.replace("</Relationships>", f'<Relationship Id="{rid}" Type="{_REL}/slide" Target="slides/slide{n}.xml"/></Relationships>')
    entry = f'<p:sldId id="{sid}" r:id="{rid}"/>'
    if "<p:sldIdLst" not in pres:
        pres2 = re.sub(r"(<p:sldMasterIdLst>.*?</p:sldMasterIdLst>)", r"\1<p:sldIdLst>" + entry + "</p:sldIdLst>", pres, count=1, flags=re.S)
    else:
        items = list(re.finditer(r"<p:sldId\b[^>]*/>", pres))
        k = len(items) if after is None else max(0, min(int(after), len(items)))
        if pres.find("<p:sldIdLst/>") >= 0:
            pres2 = pres.replace("<p:sldIdLst/>", "<p:sldIdLst>" + entry + "</p:sldIdLst>", 1)
        elif k == 0:
            at = pres.index(">", pres.index("<p:sldIdLst")) + 1
            pres2 = pres[:at] + entry + pres[at:]
        else:
            at = items[k - 1].end()
            pres2 = pres[:at] + entry + pres[at:]
    ctypes2 = ctypes if f'PartName="/{part}"' in ctypes else ctypes.replace(
        "</Types>", f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/></Types>')
    backup = _backup(p)
    _rewrite(p, {part: slide.encode("utf-8"), part.replace("ppt/slides/", "ppt/slides/_rels/") + ".rels": srels.encode("utf-8"),
                 "ppt/_rels/presentation.xml.rels": prels2.encode("utf-8"), "ppt/presentation.xml": pres2.encode("utf-8"),
                 "[Content_Types].xml": ctypes2.encode("utf-8")})
    with zipfile.ZipFile(p) as z:
        order2 = _deck_order(z)
        got = zip_read(z, part).decode("utf-8") if part in z.namelist() else ""
    pos = order2.index(part) + 1 if part in order2 else 0
    want_pos = len(order) + 1 if after is None else max(0, min(int(after), len(order))) + 1
    from html import unescape
    texts = [unescape(t) for t in re.findall(r"<a:t>(.*?)</a:t>", got, re.S)]
    if pos != want_pos or _slide_title(got) != title or texts[1:] != bullets:
        raise OfficeEditError(f"I wrote {p.name} but the new slide doesn't read back right (position {pos}); the original is at {backup}")
    return (f"Added slide {pos} '{title}'" + (f" with {len(bullets)} bullet(s)" if bullets else "") +
            f" to {p.name} using its own layout (checked by reading the deck back; it now has {len(order2)} slides). Backup: {backup}")
