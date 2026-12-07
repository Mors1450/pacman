"""Create documents: .docx (Word), .html, .md/.txt and .csv. Light markdown: '# Title', '## Heading', '- bullet', '**bold**'.
Existing files are backed up first by the caller. No external libraries needed."""
from __future__ import annotations

import html
import re
import zipfile
from pathlib import Path


def _esc(s: str) -> str:
    return html.escape(s, quote=False)


def _runs(text: str, size: int | None = None, bold_all: bool = False) -> str:
    out = []
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if not part:
            continue
        b = bold_all or i % 2 == 1
        rpr = ("<w:b/>" if b else "") + (f'<w:sz w:val="{size}"/>' if size else "")
        out.append(f'<w:r>{"<w:rPr>" + rpr + "</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{_esc(part)}</w:t></w:r>')
    return "".join(out) or "<w:r><w:t></w:t></w:r>"


def docx_xml(title: str, content: str) -> str:
    paras = []
    if title:
        paras.append(f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{_runs(title, 40, True)}</w:p>')
    for line in content.replace("\r", "").split("\n"):
        if line.startswith("### "):
            paras.append(f"<w:p>{_runs(line[4:], 24, True)}</w:p>")
        elif line.startswith("## "):
            paras.append(f"<w:p>{_runs(line[3:], 28, True)}</w:p>")
        elif line.startswith("# "):
            paras.append(f"<w:p>{_runs(line[2:], 34, True)}</w:p>")
        elif re.match(r"^\s*[-*]\s+", line):
            paras.append(f'<w:p><w:pPr><w:ind w:left="540" w:hanging="270"/></w:pPr>{_runs("• " + re.sub(r"^\s*[-*]\s+", "", line))}</w:p>')
        else:
            paras.append(f"<w:p>{_runs(line)}</w:p>")
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + "".join(paras) +
            '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>')


def create(path: str, content: str, title: str = "") -> str:
    p = Path(path).expanduser()
    ext = p.suffix.lower()
    if ext not in (".docx", ".html", ".htm", ".md", ".txt", ".csv", ".tsv"):
        raise ValueError("supported types: .docx .html .md .txt .csv (for PDF: create .docx/.html and print or export it)")
    p.parent.mkdir(parents=True, exist_ok=True)
    if ext == ".docx":
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr("word/document.xml", docx_xml(title, content))
    elif ext in (".html", ".htm"):
        body = "\n".join(f"<h1>{_esc(l[2:])}</h1>" if l.startswith("# ") else f"<h2>{_esc(l[3:])}</h2>" if l.startswith("## ")
                         else f"<li>{_esc(l[2:])}</li>" if l.startswith("- ") else f"<p>{_esc(l)}</p>" if l.strip() else "" for l in content.split("\n"))
        p.write_text(f"<!doctype html><meta charset='utf-8'><title>{_esc(title or p.stem)}</title>"
                     "<style>body{font-family:Georgia,serif;max-width:46em;margin:2em auto;line-height:1.5}</style>"
                     f"{'<h1>' + _esc(title) + '</h1>' if title else ''}{body}", encoding="utf-8")
    elif ext in (".md", ".txt", ".csv", ".tsv"):
        p.write_text((f"# {title}\n\n" if title and ext == ".md" else "") + content, encoding="utf-8")
    else:
        raise ValueError("supported types: .docx .html .md .txt .csv (for PDF: create .docx/.html and print or export it)")
    return f"created {p} ({p.stat().st_size} bytes)"
