"""Did the screen change? A tiny PNG decoder (standard library only) that reduces a screenshot to a coarse brightness grid.

Comparing two grids tells the screen agent whether its last click or key press actually did anything, while ignoring a blinking
cursor or a ticking clock (small local differences). Handles 8-bit grayscale/RGB/RGBA, non-interlaced PNGs (what scrot, maim, grim
and gnome-screenshot produce). Anything else returns None and callers fall back to comparing file bytes."""
from __future__ import annotations

import hashlib
import struct
import zlib

GRID = 24


def _chunks(data: bytes):
    pos = 8
    while pos + 8 <= len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        yield typ, data[pos + 8:pos + 8 + n]
        pos += 12 + n


def signature(path: str, grid: int = GRID) -> list[int] | None:
    try:
        data = open(path, "rb").read()
    except OSError:
        return None
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w = h = depth = ctype = interlace = None
    idat = b""
    for typ, body in _chunks(data):
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat += body
        elif typ == b"IEND":
            break
    if not w or depth != 8 or interlace or ctype not in (0, 2, 6) or not idat or w * h > 40_000_000:
        return None
    bpp = {0: 1, 2: 3, 6: 4}[ctype]
    try:
        raw = zlib.decompress(idat)
    except zlib.error:
        return None
    stride = w * bpp
    if len(raw) < (stride + 1) * h:
        return None
    # sample only the rows we need (one per grid band centre) but unfiltering needs the previous row, so walk all rows cheaply
    rows_needed = {min(h - 1, int((r + 0.5) * h / grid)) for r in range(grid)}
    prev = bytearray(stride)
    sampled: dict[int, bytearray] = {}
    pos = 0
    for y in range(h):
        f = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        prev = line
        if y in rows_needed:
            sampled[y] = line
    out = []
    for gr in range(grid):
        y = min(h - 1, int((gr + 0.5) * h / grid))
        line = sampled[y]
        for gc in range(grid):
            x0, x1 = int(gc * w / grid), max(int(gc * w / grid) + 1, int((gc + 1) * w / grid))
            total = n = 0
            for x in range(x0, min(x1, w), max(1, (x1 - x0) // 4)):
                px = line[x * bpp:(x + 1) * bpp]
                total += px[0] if bpp == 1 else (px[0] * 3 + px[1] * 6 + px[2]) // 10
                n += 1
            out.append(total // max(n, 1))
    return out


def changed(a: str, b: str, mean_thresh: float = 1.2, cell_thresh: int = 28, min_cells: int = 2) -> bool:
    """True if the screen visibly changed. Ignores a lone blinking cursor/clock: needs `min_cells` cells to differ strongly,
    or a noticeable average change."""
    sa, sb = signature(a), signature(b)
    if sa is None or sb is None or len(sa) != len(sb):
        return _file_hash(a) != _file_hash(b)
    diffs = [abs(x - y) for x, y in zip(sa, sb)]
    return sum(diffs) / len(diffs) > mean_thresh or sum(1 for d in diffs if d > cell_thresh) >= min_cells


def _file_hash(path: str) -> str:
    try:
        return hashlib.sha1(open(path, "rb").read()).hexdigest()
    except OSError:
        return ""
