"""Receipt reading (blueprint 499): text from a receipt picture (Windows OCR, or Tesseract when installed), then the merchant,
date and total found by rules, with an expense category guessed from the merchant name.

OCR can misread, so everything here is a PROPOSAL. Nothing goes into the ledger until the user confirms the amount
(`money.add` with what they approved); the reply shows how sure the total is and the line it came from.
"""
from __future__ import annotations

import re

TOTAL_WORDS = re.compile(r"\b(grand\s*total|total\s*(?:due|amount|paid)?|amount\s*(?:due|paid)|balance\s*due|to\s*pay)\b", re.I)
SKIP_WORDS = re.compile(r"\b(sub\s*-?\s*total|tax|vat|gst|hst|tip|change|cash|tendered|discount|savings|points)\b", re.I)
AMOUNT = re.compile(r"(?<![\d.])(?:[$£€]\s?)?(\d{1,5}(?:[.,]\d{3})*\s?[.,]\s?\d{2})(?!\d)")   # OCR often adds a space: "7. 00"
DATES = (re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"), re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b"))


def _num(s: str) -> float:
    s = s.replace(" ", "")
    if re.search(r",\d{2}$", s) and "." not in s[-3:]:
        s = s.replace(".", "").replace(",", ".")              # 1.234,56 (European) -> 1234.56
    return float(s.replace(",", ""))


def parse(text: str) -> dict:
    """{merchant, date (YYYY-MM-DD or ''), total (float or None), total_line, confidence: high|medium|low}. Pure."""
    # OCR reads a zero as the letter O next to digits ("7.0O", "1O.50"): put the digit back before looking for amounts
    text = re.sub(r"(?<=\d)[Oo]|[Oo](?=\d)", "0", text or "")
    if len(text.splitlines()) <= 2 and len(AMOUNT.findall(text)) > 1:
        # Windows OCR can return the whole receipt as ONE line (measured on CI-Windows run 51613363542): a line ends after each amount
        text = re.sub(r"(\d\s?[.,]\s?\d{2})(?!\d)\s+", r"\1\n", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    merchant = next((ln for ln in lines[:4] if re.search(r"[A-Za-z]{3,}", ln) and not AMOUNT.search(ln)), "")
    if not merchant and lines:                                # the name in front of the first date/amount on the first line
        m = re.match(r"([A-Za-z][A-Za-z '&.-]{2,40}?)(?=\s+\d|$)", lines[0])
        merchant = m.group(1).strip() if m else ""
    total, total_line, conf = None, "", "low"
    for ln in reversed(lines):                                # the total is near the bottom; the LAST labelled total wins
        if TOTAL_WORDS.search(ln) and not SKIP_WORDS.search(ln):
            amts = AMOUNT.findall(ln)
            if amts:
                total, total_line, conf = _num(amts[-1]), ln, "high"
                break
    if total is None:
        amounts = [(_num(a), ln) for ln in lines if not SKIP_WORDS.search(ln) for a in AMOUNT.findall(ln)]
        if amounts:
            total, total_line = max(amounts)                  # no label: the largest amount, said to be a guess
            conf = "low"
    date = ""
    for ln in lines:
        m = DATES[0].search(ln)
        if m:
            y, mo, d = (int(x) for x in m.groups())
            date = f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else ""
        else:
            m = DATES[1].search(ln)
            if m:
                a, b, y = (int(x) for x in m.groups())
                y = y + 2000 if y < 100 else y
                mo, d = (a, b) if a <= 12 else (b, a)          # US month/day unless the first number can't be a month
                date = f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= mo <= 12 and 1 <= d <= 31 else ""
        if date:
            break
    return {"merchant": merchant[:60], "date": date, "total": total, "total_line": total_line[:80], "confidence": conf}


def read(path: str, ocr=None) -> str:
    from .money import categorize
    if ocr is None:
        from .vision import ocr
    r = parse(ocr(str(path)))
    if r["total"] is None:
        return "I couldn't find an amount on that receipt (the picture may be blurry or cut off). Nothing was recorded."
    cat = categorize(r["merchant"]) if r["merchant"] else ""
    sure = {"high": "from the line '" + r["total_line"] + "'",
            "low": "a GUESS: no line said 'total', so this is the largest amount (" + r["total_line"] + ")"}[r["confidence"]]
    out = [f"Receipt: {r['merchant'] or '(no shop name found)'}" + (f", {r['date']}" if r["date"] else ", no date found"),
           f"Total: {r['total']:.2f} - {sure}"]
    if cat:
        out.append(f"Category: {cat}")
    out.append(f"Nothing was recorded yet. If that's right, say 'add expense {r['total']:.2f} for {r['merchant'] or 'receipt'}'.")
    return "\n".join(out)
