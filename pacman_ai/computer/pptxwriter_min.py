"""A small PowerPoint (.pptx) writer using only the standard library (blueprint 378).

Writes 16:9 slides with a real title placeholder (so PowerPoint's outline view and screen readers see the titles), bullet
points (one level of sub-bullets), and speaker notes on a notes page. `verify(path)` reads the file back and checks every
slide's title, bullets and notes, so success is reported only when the file really contains them.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument.presentationml"
W, H = 12192000, 6858000
GRP = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
       '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>')
CLRMAP = ('<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
          'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>')


def _x(s) -> str:
    """XML-safe text: escaped, and characters XML 1.0 forbids removed."""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(s))
    return escape(s, {'"': "&quot;"})


def _rels(items) -> str:
    body = "".join(f'<Relationship Id="{rid}" Type="{typ}" Target="{tgt}"/>' for rid, typ, tgt in items)
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{PKG}">{body}</Relationships>'


def _theme(name: str) -> str:
    def clr(tag, val, sys=False):
        return f'<a:{tag}>' + (f'<a:sysClr val="{val}" lastClr="{"000000" if val == "windowText" else "FFFFFF"}"/>' if sys
                                else f'<a:srgbClr val="{val}"/>') + f'</a:{tag}>'
    colours = (clr("dk1", "windowText", True) + clr("lt1", "window", True) + clr("dk2", "1F2A44") + clr("lt2", "E7E6E6")
               + clr("accent1", "1F6FEB") + clr("accent2", "E8590C") + clr("accent3", "2F9E44") + clr("accent4", "F59F00")
               + clr("accent5", "7048E8") + clr("accent6", "0CA678") + clr("hlink", "1C7ED6") + clr("folHlink", "862E9C"))
    fonts = ('<a:majorFont><a:latin typeface="Segoe UI Semibold"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
             '<a:minorFont><a:latin typeface="Segoe UI"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>')
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    line = '<a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    fmt = (f'<a:fillStyleLst>{fill * 3}</a:fillStyleLst><a:lnStyleLst>{line * 3}</a:lnStyleLst>'
           '<a:effectStyleLst>' + '<a:effectStyle><a:effectLst/></a:effectStyle>' * 3 + '</a:effectStyleLst>'
           f'<a:bgFillStyleLst>{fill * 3}</a:bgFillStyleLst>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="{_x(name)}"><a:themeElements>'
            f'<a:clrScheme name="Pakman">{colours}</a:clrScheme><a:fontScheme name="Pakman">{fonts}</a:fontScheme>'
            f'<a:fmtScheme name="Pakman">{fmt}</a:fmtScheme></a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>')


def _runs(text: str, size: int, bold: bool = False) -> str:
    b = ' b="1"' if bold else ""
    return f'<a:r><a:rPr lang="en-US" sz="{size}"{b} dirty="0"/><a:t>{_x(text)}</a:t></a:r>'


def _sp(sid: int, name: str, ph: str, x: int, y: int, cx: int, cy: int, paras: str) -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{_x(name)}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'</p:spPr><p:txBody><a:bodyPr wrap="square"><a:normAutofit/></a:bodyPr><a:lstStyle/>{paras}</p:txBody></p:sp>')


def _bullets(items: list) -> str:
    out = []
    for b in items or []:
        level = 1 if isinstance(b, str) and b.startswith(("  ", "\t")) else 0
        text = str(b).strip().lstrip("-*•").strip()
        if not text:
            continue
        mar, size = (685800, 2000) if level else (342900, 2400)
        out.append(f'<a:p><a:pPr marL="{mar}" lvl="{level}" indent="-285750"><a:buFont typeface="Arial"/><a:buChar char="'
                   f'{"–" if level else "•"}"/></a:pPr>{_runs(text, size)}</a:p>')
    return "".join(out) or '<a:p><a:endParaRPr lang="en-US"/></a:p>'


def _slide(i: int, s: dict) -> str:
    title = _sp(2, "Title 1", '<p:ph type="title"/>', 838200, 365125, 10515600, 1325563,
                f'<a:p>{_runs(s.get("title") or f"Slide {i}", 4000, True)}</a:p>')
    body = _sp(3, "Content Placeholder 2", '<p:ph idx="1"/>', 838200, 1825625, 10515600, 4351338, _bullets(s.get("bullets")))
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld {NS}><p:cSld><p:spTree>{GRP}{title}{body}'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def _notes(s: dict) -> str:
    img = ('<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" '
           'noChangeAspect="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm>'
           '<a:off x="381000" y="685800"/><a:ext cx="6096000" cy="3429000"/></a:xfrm></p:spPr></p:sp>')
    paras = "".join(f"<a:p>{_runs(p, 1200)}</a:p>" for p in re.split(r"\n+", str(s.get("notes") or "").strip()) if p.strip()) \
        or '<a:p><a:endParaRPr lang="en-US"/></a:p>'
    body = _sp(3, "Notes Placeholder 2", '<p:ph type="body" idx="1"/>', 685800, 4343400, 5486400, 4114800, paras)
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:notes {NS}><p:cSld><p:spTree>{GRP}{img}{body}'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>')


def write(path, slides: list[dict], title: str = "Presentation", author: str = "Pakman") -> Path:
    """slides: [{'title', 'bullets': [str, '  sub-bullet'], 'notes'}]. Written to a temp file, then moved into place."""
    if not slides:
        raise ValueError("a presentation needs at least one slide")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = len(slides)
    over = "".join(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="{CT}.slide+xml"/>'
                   f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="{CT}.notesSlide+xml"/>' for i in range(1, n + 1))
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             f'<Override PartName="/ppt/presentation.xml" ContentType="{CT}.presentation.main+xml"/>'
             f'<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="{CT}.slideMaster+xml"/>'
             f'<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="{CT}.slideLayout+xml"/>'
             f'<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="{CT}.notesMaster+xml"/>'
             '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
             '<Override PartName="/ppt/theme/theme2.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
             f'<Override PartName="/ppt/presProps.xml" ContentType="{CT}.presProps+xml"/>'
             f'<Override PartName="/ppt/viewProps.xml" ContentType="{CT}.viewProps+xml"/>'
             f'<Override PartName="/ppt/tableStyles.xml" ContentType="{CT}.tableStyles+xml"/>'
             '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
             '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
             f'{over}</Types>')
    pres = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:presentation {NS} saveSubsetFonts="1">'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            '<p:notesMasterIdLst><p:notesMasterId r:id="rId3"/></p:notesMasterIdLst><p:sldIdLst>'
            + "".join(f'<p:sldId id="{255 + i}" r:id="rId{6 + i}"/>' for i in range(1, n + 1)) +
            f'</p:sldIdLst><p:sldSz cx="{W}" cy="{H}"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    pres_rels = _rels([("rId1", f"{REL}/slideMaster", "slideMasters/slideMaster1.xml"), ("rId2", f"{REL}/theme", "theme/theme1.xml"),
                       ("rId3", f"{REL}/notesMaster", "notesMasters/notesMaster1.xml"), ("rId4", f"{REL}/presProps", "presProps.xml"),
                       ("rId5", f"{REL}/viewProps", "viewProps.xml"), ("rId6", f"{REL}/tableStyles", "tableStyles.xml")]
                      + [(f"rId{6 + i}", f"{REL}/slide", f"slides/slide{i}.xml") for i in range(1, n + 1)])
    master = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sldMaster {NS}><p:cSld><p:bg><p:bgRef idx="1001">'
              f'<a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree>{GRP}</p:spTree></p:cSld>{CLRMAP}'
              '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles>'
              '<p:titleStyle><a:lvl1pPr><a:defRPr sz="4000" b="1"><a:solidFill><a:schemeClr val="tx2"/></a:solidFill>'
              '<a:latin typeface="+mj-lt"/></a:defRPr></a:lvl1pPr></p:titleStyle><p:bodyStyle><a:lvl1pPr marL="342900" '
              'indent="-285750"><a:buFont typeface="Arial"/><a:buChar char="&#8226;"/><a:defRPr sz="2400"><a:solidFill>'
              '<a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="+mn-lt"/></a:defRPr></a:lvl1pPr></p:bodyStyle>'
              '<p:otherStyle><a:defPPr><a:defRPr lang="en-US"/></a:defPPr></p:otherStyle></p:txStyles></p:sldMaster>')
    layout = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sldLayout {NS} type="obj" preserve="1">'
              f'<p:cSld name="Title and Content"><p:spTree>{GRP}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/>'
              '</p:clrMapOvr></p:sldLayout>')
    nmaster = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:notesMaster {NS}><p:cSld><p:spTree>{GRP}</p:spTree>'
               f'</p:cSld>{CLRMAP}</p:notesMaster>')
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{_x(title)}</dc:title><dc:creator>{_x(author)}</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
            f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
    app = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties '
           'xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
           f'<Application>Pakman</Application><Slides>{n}</Slides><Notes>{n}</Notes></Properties>')
    tmp = p.with_name(p.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", _rels([("rId1", f"{REL}/officeDocument", "ppt/presentation.xml"),
                                         ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml"),
                                         ("rId3", f"{REL}/extended-properties", "docProps/app.xml")]))
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
        z.writestr("ppt/presentation.xml", pres)
        z.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        z.writestr("ppt/presProps.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:presentationPr {NS}/>')
        z.writestr("ppt/viewProps.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:viewPr {NS}/>')
        z.writestr("ppt/tableStyles.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><a:tblStyleLst '
                   'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>')
        z.writestr("ppt/slideMasters/slideMaster1.xml", master)
        z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", _rels([("rId1", f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml"),
                                                                          ("rId2", f"{REL}/theme", "../theme/theme1.xml")]))
        z.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", _rels([("rId1", f"{REL}/slideMaster", "../slideMasters/slideMaster1.xml")]))
        z.writestr("ppt/notesMasters/notesMaster1.xml", nmaster)
        z.writestr("ppt/notesMasters/_rels/notesMaster1.xml.rels", _rels([("rId1", f"{REL}/theme", "../theme/theme2.xml")]))
        z.writestr("ppt/theme/theme1.xml", _theme("Pakman"))
        z.writestr("ppt/theme/theme2.xml", _theme("Pakman Notes"))
        for i, s in enumerate(slides, 1):
            z.writestr(f"ppt/slides/slide{i}.xml", _slide(i, s))
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", _rels([("rId1", f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml"),
                                                                     ("rId2", f"{REL}/notesSlide", f"../notesSlides/notesSlide{i}.xml")]))
            z.writestr(f"ppt/notesSlides/notesSlide{i}.xml", _notes(s))
            z.writestr(f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels", _rels([("rId1", f"{REL}/notesMaster", "../notesMasters/notesMaster1.xml"),
                                                                               ("rId2", f"{REL}/slide", f"../slides/slide{i}.xml")]))
    tmp.replace(p)
    return p


def _texts(xml: bytes) -> list[str]:
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    return ["".join(t.text or "" for t in para.iter(a + "t")) for para in root.iter(a + "p")]


def read_back(path) -> list[dict]:
    """[{'title', 'bullets', 'notes'}] read from the file (any well-formed pptx written by this module)."""
    import xml.etree.ElementTree as ET
    out = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
        p = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
        a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        from ..util import ZIP_MEMBER_LIMIT, zip_read
        budget = [ZIP_MEMBER_LIMIT]
        for n in slides:
            root = ET.fromstring(zip_read(z, n, budget=budget))
            title, bullets = "", []
            for sp in root.iter(p + "sp"):
                ph = sp.find(f"{p}nvSpPr/{p}nvPr/{p}ph")
                paras = ["".join(t.text or "" for t in para.iter(a + "t")) for para in sp.iter(a + "p")]
                if ph is not None and ph.get("type") == "title":
                    title = " ".join(x for x in paras if x)
                else:
                    bullets += [x for x in paras if x]
            idx = re.findall(r"\d+", n)[0]
            nn = f"ppt/notesSlides/notesSlide{idx}.xml"
            notes = "\n".join(x for x in _texts(zip_read(z, nn, budget=budget)) if x) if nn in names else ""
            out.append({"title": title, "bullets": bullets, "notes": notes})
    return out


def verify(path, slides: list[dict]) -> list[str]:
    """Problems found reading the file back ([] = it holds exactly these slides, bullets and notes)."""
    try:
        got = read_back(path)
    except (OSError, zipfile.BadZipFile, KeyError, ValueError) as e:
        return [f"the file can't be read back: {e}"]
    problems = []
    if len(got) != len(slides):
        problems.append(f"{len(got)} slides in the file, expected {len(slides)}")
    for i, (want, have) in enumerate(zip(slides, got), 1):
        if (want.get("title") or f"Slide {i}").strip() != have["title"].strip():
            problems.append(f"slide {i} title differs")
        wb = [str(b).strip().lstrip("-*•").strip() for b in want.get("bullets") or [] if str(b).strip().lstrip("-*•").strip()]
        if wb != have["bullets"]:
            problems.append(f"slide {i} bullets differ")
        wn = [x.strip() for x in re.split(r"\n+", str(want.get("notes") or "").strip()) if x.strip()]
        if "\n".join(wn) != have["notes"]:
            problems.append(f"slide {i} speaker notes differ")
    return problems
