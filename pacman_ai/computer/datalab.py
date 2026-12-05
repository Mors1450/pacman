"""Data lab: read a CSV/TSV/JSON file, tell you what's in it (types, gaps, outliers, correlations), group and filter it, and draw charts as
SVG files that open in any browser. Pure standard library, so it works on a fresh Kali install."""
from __future__ import annotations

import csv
import html
import json
import math
import re
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

MAX_ROWS = 200_000
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%b %d, %Y", "%d %b %Y")
PALETTE = ["#3b82f6", "#ef4444", "#10b981", "#f59e0b", "#8b5cf6", "#ec4899", "#14b8a6", "#f97316", "#64748b", "#84cc16"]


class DataError(ValueError):
    pass


def load(path: str, limit: int = MAX_ROWS) -> tuple[list[str], list[dict]]:
    p = Path(path).expanduser()
    if not p.exists():
        raise DataError(f"{p} doesn't exist")
    if p.stat().st_size > 100_000_000:
        raise DataError("file is over 100 MB; give me a smaller extract")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    if p.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), [data])
        rows = [r for r in data if isinstance(r, dict)][:limit]
        cols = list(dict.fromkeys(k for r in rows for k in r))
        return cols, [{c: ("" if r.get(c) is None else r.get(c)) for c in cols} for r in rows]
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if p.suffix.lower() == ".tsv" else csv.excel
    reader = csv.reader(text.splitlines(), dialect)
    rows_raw = [r for r in reader if any(c.strip() for c in r)]
    if len(rows_raw) < 2:
        raise DataError("need a header row and at least one data row")
    head = [h.strip() or f"col{i + 1}" for i, h in enumerate(rows_raw[0])]
    seen: dict[str, int] = {}
    cols = []
    for h in head:                                            # make duplicate headers unique
        seen[h] = seen.get(h, 0) + 1
        cols.append(h if seen[h] == 1 else f"{h}_{seen[h]}")
    rows = [{c: (r[i].strip() if i < len(r) else "") for i, c in enumerate(cols)} for r in rows_raw[1: limit + 1]]
    return cols, rows


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("$", "").replace("%", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _date(v):
    s = str(v).strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    return None


def column_type(vals: list) -> str:
    present = [v for v in vals if str(v).strip() != ""]
    if not present:
        return "empty"
    sample = present[:500]
    if all(str(v).strip().lower() in ("true", "false", "yes", "no", "0", "1") for v in sample) and len({str(v).lower() for v in sample}) <= 2:
        return "boolean"
    if sum(_num(v) is not None for v in sample) >= 0.95 * len(sample):
        return "integer" if all(float(_num(v)).is_integer() for v in sample if _num(v) is not None) else "number"
    if sum(_date(v) is not None for v in sample) >= 0.9 * len(sample):
        return "date"
    return "text"


def pearson(a: list[float], b: list[float]) -> float | None:
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 5:
        return None
    xs, ys = zip(*pairs)
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in pairs) / (sx * sy)


def g(x: float) -> str:
    if abs(x) >= 1000:
        return f"{x:,.0f}" if x == int(x) else f"{x:,.2f}".rstrip("0").rstrip(".")
    return f"{x:.4g}"


def analyze(path: str, max_cols: int = 30) -> str:
    cols, rows = load(path)
    n = len(rows)
    out = [f"{Path(path).name}: {n:,} rows × {len(cols)} columns" + (f"  (only the first {MAX_ROWS:,} rows were read)" if n >= MAX_ROWS else "")]
    notes: list[str] = []
    numeric: dict[str, list] = {}
    for c in cols[:max_cols]:
        raw = [r[c] for r in rows]
        t = column_type(raw)
        miss = sum(1 for v in raw if str(v).strip() == "")
        line = f"\n• {c}  [{t}]" + (f"  missing {miss} ({miss * 100 / n:.0f}%)" if miss else "")
        if miss / n > 0.2:
            notes.append(f"'{c}' is {miss * 100 / n:.0f}% empty")
        if t in ("integer", "number"):
            vals = [_num(v) for v in raw]
            numeric[c] = vals
            v = [x for x in vals if x is not None]
            q1, q2, q3 = statistics.quantiles(v, n=4) if len(v) >= 4 else (min(v), statistics.median(v), max(v))
            iqr = q3 - q1
            outl = [x for x in v if x < q1 - 1.5 * iqr or x > q3 + 1.5 * iqr] if iqr else []
            line += (f"\n    min {g(min(v))}  median {g(q2)}  mean {g(statistics.fmean(v))}  max {g(max(v))}"
                     + (f"  std {g(statistics.stdev(v))}" if len(v) > 1 else "") + f"  sum {g(sum(v))}")
            if outl:
                line += f"\n    {len(outl)} outlier(s) (beyond 1.5×IQR), e.g. {', '.join(g(x) for x in sorted(outl, key=abs, reverse=True)[:3])}"
                if len(outl) / len(v) > 0.05:
                    notes.append(f"'{c}' has many outliers ({len(outl)})")
        elif t == "date":
            ds = sorted(d for d in (_date(v) for v in raw) if d)
            line += f"\n    from {ds[0]:%Y-%m-%d} to {ds[-1]:%Y-%m-%d}  ({(ds[-1] - ds[0]).days} days)"
        elif t in ("text", "boolean"):
            cnt = Counter(v for v in raw if str(v).strip() != "")
            uniq = len(cnt)
            top = ", ".join(f"{k[:24]} ({v})" for k, v in cnt.most_common(5))
            line += f"\n    {uniq} unique; top: {top}"
            if uniq == n and n > 20:
                notes.append(f"'{c}' looks like an ID (all values unique)")
        out.append(line)
    if len(cols) > max_cols:
        out.append(f"\n(… {len(cols) - max_cols} more columns not shown)")
    names = list(numeric)
    pairs = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            r = pearson(numeric[names[i]], numeric[names[j]])
            if r is not None and abs(r) >= 0.5:
                pairs.append((abs(r), r, names[i], names[j]))
    if pairs:
        out.append("\nRelationships (correlation, not proof of cause):")
        for _, r, a, b in sorted(pairs, reverse=True)[:6]:
            out.append(f"  {a} ↔ {b}: r = {r:+.2f} ({'strong' if abs(r) >= .8 else 'moderate'}, {'rise together' if r > 0 else 'one rises as the other falls'})")
    dup = n - len({tuple(r.values()) for r in rows})
    if dup:
        notes.append(f"{dup} duplicate row(s)")
    if notes:
        out.append("\nThings to look at:\n" + "\n".join(f"  - {x}" for x in notes))
    return "\n".join(out)


_OPS = [(">=", lambda a, b: a >= b), ("<=", lambda a, b: a <= b), ("!=", lambda a, b: a != b), ("==", lambda a, b: a == b), (">", lambda a, b: a > b), ("<", lambda a, b: a < b)]


def _cond(cols: list[str], text: str):
    t = text.strip()
    m = re.match(r"^(.+?)\s+(contains|startswith)\s+(.+)$", t, re.I)
    if m:
        col, op, val = m.group(1).strip(), m.group(2).lower(), m.group(3).strip().strip("'\"").lower()
        _chk(col, cols)
        return lambda r: (val in str(r[col]).lower()) if op == "contains" else str(r[col]).lower().startswith(val)
    for sym, fn in _OPS:
        if sym in t:
            col, val = (x.strip() for x in t.split(sym, 1))
            _chk(col, cols)
            val = val.strip("'\"")
            nv = _num(val)

            def test(r, col=col, val=val, nv=nv, fn=fn):
                a = _num(r[col])
                return fn(a, nv) if (nv is not None and a is not None) else (fn(str(r[col]).lower(), val.lower()) if sym in ("==", "!=") else False)
            return test
    raise DataError(f"couldn't read the condition '{text}'. Use: column > 5, column == 'x', column contains word")


def _chk(col: str, cols: list[str]) -> None:
    if col not in cols:
        close = [c for c in cols if c.lower() == col.lower()] or [c for c in cols if col.lower() in c.lower()]
        raise DataError(f"no column '{col}'." + (f" Did you mean '{close[0]}'?" if close else f" Columns: {', '.join(cols)}"))


def filter_rows(path: str, where: str, limit: int = 15) -> str:
    cols, rows = load(path)
    tests = [_cond(cols, p) for p in re.split(r"\s+and\s+", where, flags=re.I)]
    hit = [r for r in rows if all(t(r) for t in tests)]
    head = f"{len(hit):,} of {len(rows):,} rows match: {where}"
    return head + "\n" + "\n".join(" | ".join(str(r[c])[:20] for c in cols[:8]) for r in hit[:limit]) + (f"\n… {len(hit) - limit:,} more" if len(hit) > limit else "")


def group(path: str, by: str, col: str = "", agg: str = "sum", top: int = 15) -> str:
    cols, rows = load(path)
    _chk(by, cols)
    agg = agg.lower()
    if agg not in ("sum", "mean", "avg", "count", "min", "max", "median"):
        raise DataError("agg must be sum, mean, count, min, max or median")
    if agg != "count":
        _chk(col, cols)
    buckets: dict[str, list[float]] = {}
    for r in rows:
        key = str(r[by]).strip() or "(blank)"
        v = 1.0 if agg == "count" else _num(r[col])
        if v is not None:
            buckets.setdefault(key, []).append(v)
    f = {"sum": sum, "mean": statistics.fmean, "avg": statistics.fmean, "count": len, "min": min, "max": max, "median": statistics.median}[agg]
    res = sorted(((k, f(v)) for k, v in buckets.items()), key=lambda x: -x[1])
    label = f"{agg} of {col}" if agg != "count" else "count"
    lines = [f"{label} by {by}  ({len(res)} groups)"] + [f"  {k[:30]:30} {g(v):>14}" for k, v in res[:top]]
    return "\n".join(lines) + (f"\n  … {len(res) - top} more groups" if len(res) > top else "")


# ------------------------------------------------------------------ SVG charts
def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi == lo:
        hi = lo + 1
    span = hi - lo
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, t = [], start
    for _ in range(100):
        ticks.append(round(t, 10))
        if t >= hi - 1e-12:                                   # the last tick must reach the data maximum, or bars poke out of the chart
            break
        t += step
    return ticks


def _esc(s) -> str:
    return html.escape(str(s), quote=True)


def _frame(title: str, w: int, h: int, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="system-ui,Segoe UI,Arial,sans-serif" font-size="12">'
            f'<rect width="{w}" height="{h}" fill="#ffffff"/><text x="{w / 2}" y="24" text-anchor="middle" font-size="16" font-weight="600" fill="#111">{_esc(title)}</text>{body}</svg>')


def _axes(xl, yl, W, H, L, T, R, B, yticks, xlabel, ylabel, yfmt=g):
    ymin, ymax = yticks[0], yticks[-1]
    parts = []
    for t in yticks:
        y = T + (H - T - B) * (1 - (t - ymin) / (ymax - ymin or 1))
        parts.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" stroke="#e5e7eb"/><text x="{L - 6}" y="{y + 4:.1f}" text-anchor="end" fill="#555">{_esc(yfmt(t))}</text>')
    parts.append(f'<line x1="{L}" y1="{T}" x2="{L}" y2="{H - B}" stroke="#999"/><line x1="{L}" y1="{H - B}" x2="{W - R}" y2="{H - B}" stroke="#999"/>')
    if xlabel:
        parts.append(f'<text x="{(L + W - R) / 2}" y="{H - 8}" text-anchor="middle" fill="#333">{_esc(xlabel)}</text>')
    if ylabel:
        parts.append(f'<text transform="translate(14 {(T + H - B) / 2}) rotate(-90)" text-anchor="middle" fill="#333">{_esc(ylabel)}</text>')
    return "".join(parts)


def chart(path: str, kind: str, x: str = "", y: str = "", out: str = "", title: str = "", agg: str = "sum") -> str:
    """kind: bar | line | scatter | hist | pie.  bar/pie: x = category (y = number to add up, or blank to count). line/scatter: x and y numbers/dates. hist: x only."""
    cols, rows = load(path)
    kind = kind.lower()
    if kind not in ("bar", "line", "scatter", "hist", "pie"):
        raise DataError("kind must be bar, line, scatter, hist or pie")
    if not x:
        raise DataError(f"which column for x? Columns: {', '.join(cols)}")
    _chk(x, cols)
    if y:
        _chk(y, cols)
    W, H, L, T, R, B = 760, 440, 70, 44, 24, 70
    body, name = "", title or f"{y + ' by ' if y else ''}{x}"
    if kind in ("bar", "pie"):
        agg_ = agg.lower()
        buckets: dict[str, list[float]] = {}
        for r in rows:
            key = str(r[x]).strip() or "(blank)"
            v = 1.0 if not y else _num(r[y])
            if v is not None:
                buckets.setdefault(key, []).append(v)
        f = {"sum": sum, "mean": statistics.fmean, "avg": statistics.fmean, "count": len, "max": max, "min": min}.get(agg_, sum) if y else len
        data = sorted(((k, f(v)) for k, v in buckets.items()), key=lambda kv: -kv[1])
        if len(data) > 12:
            data = data[:11] + [("(other)", sum(v for _, v in data[11:]))] if kind == "pie" else data[:15]
        if not data:
            raise DataError("no usable values to chart")
        if kind == "bar":
            ticks = _nice_ticks(min(0, min(v for _, v in data)), max(v for _, v in data))
            body += _axes(0, 0, W, H, L, T, R, B, ticks, x, (y if y else "count"))
            bw = (W - L - R) / len(data)
            for i, (k, v) in enumerate(data):
                top = T + (H - T - B) * (1 - (v - ticks[0]) / (ticks[-1] - ticks[0] or 1))
                zero = T + (H - T - B) * (1 - (0 - ticks[0]) / (ticks[-1] - ticks[0] or 1))
                bx = L + i * bw + bw * 0.12
                body += (f'<rect x="{bx:.1f}" y="{min(top, zero):.1f}" width="{bw * 0.76:.1f}" height="{abs(zero - top):.1f}" fill="{PALETTE[0]}"><title>{_esc(k)}: {g(v)}</title></rect>'
                         f'<text x="{bx + bw * 0.38:.1f}" y="{H - B + 14}" text-anchor="end" transform="rotate(-35 {bx + bw * 0.38:.1f} {H - B + 14})" fill="#333">{_esc(k[:16])}</text>')
        else:
            total = sum(v for _, v in data) or 1
            cx, cy, rad, ang = 240, 240, 150, -math.pi / 2
            for i, (k, v) in enumerate(data):
                a2 = ang + 2 * math.pi * v / total
                large = 1 if a2 - ang > math.pi else 0
                if len(data) == 1:
                    body += f'<circle cx="{cx}" cy="{cy}" r="{rad}" fill="{PALETTE[0]}"/>'
                else:
                    body += (f'<path d="M{cx} {cy} L{cx + rad * math.cos(ang):.1f} {cy + rad * math.sin(ang):.1f} A{rad} {rad} 0 {large} 1 {cx + rad * math.cos(a2):.1f} {cy + rad * math.sin(a2):.1f} Z" '
                             f'fill="{PALETTE[i % len(PALETTE)]}" stroke="#fff"><title>{_esc(k)}: {g(v)}</title></path>')
                body += (f'<rect x="460" y="{70 + i * 24}" width="14" height="14" fill="{PALETTE[i % len(PALETTE)]}"/>'
                         f'<text x="482" y="{82 + i * 24}" fill="#222">{_esc(k[:26])}  {v * 100 / total:.1f}%</text>')
                ang = a2
    elif kind == "hist":
        vals = [v for v in (_num(r[x]) for r in rows) if v is not None]
        if len(vals) < 2:
            raise DataError(f"'{x}' has no numbers to plot")
        bins = max(5, min(40, int(math.log2(len(vals)) + 1)))
        lo, hi = min(vals), max(vals)
        width = (hi - lo) / bins or 1
        counts = [0] * bins
        for v in vals:
            counts[min(int((v - lo) / width), bins - 1)] += 1
        ticks = _nice_ticks(0, max(counts))
        body += _axes(0, 0, W, H, L, T, R, B, ticks, x, "count")
        bw = (W - L - R) / bins
        for i, c in enumerate(counts):
            top = T + (H - T - B) * (1 - c / (ticks[-1] or 1))
            body += f'<rect x="{L + i * bw:.1f}" y="{top:.1f}" width="{bw - 1:.1f}" height="{H - B - top:.1f}" fill="{PALETTE[0]}"><title>{g(lo + i * width)}–{g(lo + (i + 1) * width)}: {c}</title></rect>'
        for t in _nice_ticks(lo, hi, 6):
            if lo <= t <= hi:
                xx = L + (t - lo) / ((hi - lo) or 1) * (W - L - R)
                body += f'<text x="{xx:.1f}" y="{H - B + 16}" text-anchor="middle" fill="#555">{g(t)}</text>'
        name = title or f"Distribution of {x}"
    else:                                                     # line / scatter
        if not y:
            raise DataError("line and scatter need both x and y columns")
        pts, xlab = [], {}
        xtype = column_type([r[x] for r in rows])
        for r in rows:
            xv = _date(r[x]).timestamp() if xtype == "date" and _date(r[x]) else _num(r[x])
            yv = _num(r[y])
            if xv is not None and yv is not None:
                pts.append((xv, yv))
        if len(pts) < 2:
            raise DataError("not enough numeric points to plot")
        if kind == "line":
            pts.sort()
        xt, yt = _nice_ticks(min(p[0] for p in pts), max(p[0] for p in pts), 6), _nice_ticks(min(p[1] for p in pts), max(p[1] for p in pts))
        xf = (lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d")) if xtype == "date" else g
        body += _axes(0, 0, W, H, L, T, R, B, yt, x, y)
        sx = lambda v: L + (v - xt[0]) / ((xt[-1] - xt[0]) or 1) * (W - L - R)  # noqa: E731
        sy = lambda v: T + (H - T - B) * (1 - (v - yt[0]) / ((yt[-1] - yt[0]) or 1))  # noqa: E731
        for t in xt:
            body += f'<text x="{sx(t):.1f}" y="{H - B + 16}" text-anchor="middle" fill="#555">{_esc(xf(t))}</text>'
        if len(pts) > 2000:
            step = len(pts) // 2000 + 1
            pts = pts[::step]
        if kind == "line":
            body += f'<polyline fill="none" stroke="{PALETTE[0]}" stroke-width="2" points="{" ".join(f"{sx(a):.1f},{sy(b):.1f}" for a, b in pts)}"/>'
        else:
            body += "".join(f'<circle cx="{sx(a):.1f}" cy="{sy(b):.1f}" r="3.5" fill="{PALETTE[0]}" fill-opacity="0.65"/>' for a, b in pts)
    svg = _frame(name, W, H, body)
    dest = Path(out).expanduser() if out else None
    if dest is None:
        from .. import paths
        dest = paths.sub("charts") / f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:40] or 'chart'}.svg"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(svg, encoding="utf-8")
    return str(dest)
