"""Edit EXISTING Word, Excel and PowerPoint files (blueprint 368/371/373 family): replace text in a .docx or .pptx, add a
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
            for info in src.infolist():
                data = changed[info.filename] if info.filename in changed else zip_read(src, info, budget=budget)
                dst.writestr(info, data)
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


def set_cell(path: str, ref: str, value, sheet: str = "") -> str:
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
    backup = _backup(p)
    _rewrite(p, changed)
    got = get_cell(str(p), ref, name)
    if got.strip() != sval.strip():
        raise OfficeEditError(f"I wrote {p.name} but {ref} reads back as '{got}', not '{sval}'; the original is at {backup}")
    return f"Set {name}!{ref} to '{sval}' in {p.name} (checked by reading it back). Backup: {backup}"
