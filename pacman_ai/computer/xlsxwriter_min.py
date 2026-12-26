"""A small .xlsx writer and checker using only the standard library (blueprint 350). The installer bundles no spreadsheet package.

`write(path, sheets)` makes a real Office Open XML workbook: a bold header row, numbers stored as numbers (so Excel can add them
up), text as inline strings, and frozen headers. `verify(path)` opens the file again and reads back every sheet's
rows. A file only counts as written when the read-back matches what was meant (the 'verified formatting' part).
"""
from __future__ import annotations

import re
import zipfile
from xml.sax.saxutils import escape

_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref: str, v, bold: bool) -> str:
    st = ' s="1"' if bold else ""
    if isinstance(v, bool) or v is None:
        v = "" if v is None else str(v)
    if isinstance(v, (int, float)):
        return f'<c r="{ref}"{st}><v>{v}</v></c>'
    return f'<c r="{ref}"{st} t="inlineStr"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>'


def _sheet(rows: list[list]) -> str:
    out = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{_NS}">',
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
           "<sheetData>"]
    for r, row in enumerate(rows, 1):
        out.append(f'<row r="{r}">' + "".join(_cell(f"{_col(c)}{r}", v, r == 1) for c, v in enumerate(row)) + "</row>")
    out.append("</sheetData></worksheet>")
    return "".join(out)


def write(path: str, sheets: dict[str, list[list]]) -> str:
    names = [re.sub(r"[\[\]:*?/\\]", "_", n)[:31] or f"Sheet{i + 1}" for i, n in enumerate(sheets)]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                             for i in range(len(names))) + "</Types>")
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{_NS}" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{escape(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
                             for i in range(len(names)))
                   + f'<Relationship Id="rId{len(names) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="{_NS}">'
                   '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
                   '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
                   '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
                   '<cellXfs count="2"><xf fontId="0"/><xf fontId="1" applyFont="1"/></cellXfs></styleSheet>')
        for i, rows in enumerate(sheets.values()):
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", _sheet(rows))
    return path


def verify(path: str) -> dict[str, list[list]]:
    """Read every sheet back: {name: rows}. Numbers come back as numbers. Raises on a broken file."""
    import xml.etree.ElementTree as ET
    ns = {"m": _NS}
    with zipfile.ZipFile(path) as z:
        from ..util import ZIP_MEMBER_LIMIT, zip_read
        budget = [ZIP_MEMBER_LIMIT]
        wb = ET.fromstring(zip_read(z, "xl/workbook.xml", budget=budget))
        names = [s.get("name") for s in wb.find("m:sheets", ns)]
        out = {}
        for i, name in enumerate(names):
            root = ET.fromstring(zip_read(z, f"xl/worksheets/sheet{i + 1}.xml", budget=budget))
            rows = []
            for row in root.find("m:sheetData", ns):
                vals = []
                for c in row:
                    if c.get("t") == "inlineStr":
                        vals.append("".join(t.text or "" for t in c.iter(f"{{{_NS}}}t")))
                    else:
                        v = c.find("m:v", ns)
                        txt = v.text if v is not None else ""
                        vals.append(float(txt) if txt and re.fullmatch(r"-?\d+(\.\d+)?", txt) else txt)
                rows.append(vals)
            out[name] = rows
    return out
