"""QR codes with the standard library only (blueprint 472; also 'make a QR code for my Wi-Fi').

Byte mode, versions 1-10 (up to 271 bytes at level L / 213 at M), error correction L/M/Q/H, all eight masks scored with the
standard penalty rules. Follows ISO/IEC 18004 (layout as in Project Nayuki's reference implementation). Output: a module
matrix, a PNG (zlib) or SVG.
"""
from __future__ import annotations

import struct
import zlib

# (ec codewords per block, [(blocks, data codewords per block), ...]) for versions 1-10
_BLOCKS = {
    1: {"L": (7, [(1, 19)]), "M": (10, [(1, 16)]), "Q": (13, [(1, 13)]), "H": (17, [(1, 9)])},
    2: {"L": (10, [(1, 34)]), "M": (16, [(1, 28)]), "Q": (22, [(1, 22)]), "H": (28, [(1, 16)])},
    3: {"L": (15, [(1, 55)]), "M": (26, [(1, 44)]), "Q": (18, [(2, 17)]), "H": (22, [(2, 13)])},
    4: {"L": (20, [(1, 80)]), "M": (18, [(2, 32)]), "Q": (26, [(2, 24)]), "H": (16, [(4, 9)])},
    5: {"L": (26, [(1, 108)]), "M": (24, [(2, 43)]), "Q": (18, [(2, 15), (2, 16)]), "H": (22, [(2, 11), (2, 12)])},
    6: {"L": (18, [(2, 68)]), "M": (16, [(4, 27)]), "Q": (24, [(4, 19)]), "H": (28, [(4, 15)])},
    7: {"L": (20, [(2, 78)]), "M": (18, [(4, 31)]), "Q": (18, [(2, 14), (4, 15)]), "H": (26, [(4, 13), (1, 14)])},
    8: {"L": (24, [(2, 97)]), "M": (22, [(2, 38), (2, 39)]), "Q": (22, [(4, 18), (2, 19)]), "H": (26, [(4, 14), (2, 15)])},
    9: {"L": (30, [(2, 116)]), "M": (22, [(3, 36), (2, 37)]), "Q": (20, [(4, 16), (4, 17)]), "H": (24, [(4, 12), (4, 13)])},
    10: {"L": (18, [(2, 68), (2, 69)]), "M": (26, [(4, 43), (1, 44)]), "Q": (24, [(6, 19), (2, 20)]), "H": (28, [(6, 15), (2, 16)])},
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46],
          10: [6, 28, 50]}
_ECL_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}
_REMAINDER = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}

# GF(256) with x^8 + x^4 + x^3 + x^2 + 1
_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n: int) -> list[int]:
    g = [1]
    for i in range(n):
        nxt = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            nxt[j] ^= c
            nxt[j + 1] ^= _gmul(c, _EXP[i])
        g = nxt
    return g


def _rs_remainder(data: list[int], n: int) -> list[int]:
    gen = _rs_generator(n)
    rem = [0] * n
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        for i in range(n):
            rem[i] ^= _gmul(gen[i + 1], factor)
    return rem


class QRError(ValueError):
    pass


def _capacity(version: int, ecl: str) -> int:
    _ec, groups = _BLOCKS[version][ecl]
    return sum(b * d for b, d in groups)


def _codewords(data: bytes, version: int, ecl: str) -> list[int]:
    count_bits = 8 if version < 10 else 16
    bits: list[int] = []

    def put(v: int, n: int):
        bits.extend((v >> (n - 1 - k)) & 1 for k in range(n))
    put(0b0100, 4)
    put(len(data), count_bits)
    for b in data:
        put(b, 8)
    cap = _capacity(version, ecl) * 8
    put(0, min(4, cap - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    out = [int("".join(map(str, bits[k:k + 8])), 2) for k in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(out) < cap // 8:
        out.append(pad[(len(out) - len(bits) // 8) % 2])
    ec_n, groups = _BLOCKS[version][ecl]
    blocks, pos = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(out[pos:pos + size])
            pos += size
    ecs = [_rs_remainder(b, ec_n) for b in blocks]
    result = []
    for k in range(max(len(b) for b in blocks)):
        result += [b[k] for b in blocks if k < len(b)]
    for k in range(ec_n):
        result += [e[k] for e in ecs]
    return result


def _mask_bit(m: int, y: int, x: int) -> bool:
    return [(x + y) % 2 == 0, y % 2 == 0, x % 3 == 0, (x + y) % 3 == 0, (x // 3 + y // 2) % 2 == 0,
            x * y % 2 + x * y % 3 == 0, (x * y % 2 + x * y % 3) % 2 == 0, ((x + y) % 2 + x * y % 3) % 2 == 0][m]


class _Grid:
    def __init__(self, version: int):
        self.v, self.n = version, version * 4 + 17
        self.m = [[False] * self.n for _ in range(self.n)]
        self.f = [[False] * self.n for _ in range(self.n)]

    def set(self, x: int, y: int, dark: bool, func: bool = True) -> None:
        self.m[y][x] = bool(dark)
        if func:
            self.f[y][x] = True

    def functions(self) -> None:
        n = self.n
        for i in range(n):
            self.set(6, i, i % 2 == 0)
            self.set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self.set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _ALIGN[self.v]
        for i, a in enumerate(pos):
            for j, b in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set(a + dx, b + dy, max(abs(dx), abs(dy)) != 1)
        self.format_bits("M", 0)                       # reserve the areas; real bits are written after masking
        if self.v >= 7:
            rem = self.v
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.v << 12 | rem
            for i in range(18):
                bit = (bits >> i) & 1
                a, b = n - 11 + i % 3, i // 3
                self.set(a, b, bit)
                self.set(b, a, bit)

    def format_bits(self, ecl: str, mask: int) -> None:
        data = _ECL_BITS[ecl] << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1  # noqa: E731
        n = self.n
        for i in range(6):
            self.set(8, i, bit(i))
        self.set(8, 7, bit(6))
        self.set(8, 8, bit(7))
        self.set(7, 8, bit(8))
        for i in range(9, 15):
            self.set(14 - i, 8, bit(i))
        for i in range(8):
            self.set(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set(8, n - 15 + i, bit(i))
        self.set(8, n - 8, True)                       # the dark module

    def place(self, cw: list[int]) -> None:
        n, i, total = self.n, 0, len(cw) * 8
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = n - 1 - vert if upward else vert
                    if not self.f[y][x]:
                        if i < total:
                            self.m[y][x] = bool((cw[i >> 3] >> (7 - (i & 7))) & 1)
                        i += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        for y in range(self.n):
            for x in range(self.n):
                if not self.f[y][x] and _mask_bit(mask, y, x):
                    self.m[y][x] = not self.m[y][x]

    def penalty(self) -> int:
        n, m, score = self.n, self.m, 0
        lines = [m[y] for y in range(n)] + [[m[y][x] for y in range(n)] for x in range(n)]
        pat1 = [True, False, True, True, True, False, True, False, False, False, False]
        pat2 = pat1[::-1]
        for line in lines:
            run, prev = 0, None
            for v in line:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + run - 5
                    run, prev = 1, v
            if run >= 5:
                score += 3 + run - 5
            for k in range(n - 10):
                seg = line[k:k + 11]
                if seg == pat1 or seg == pat2:
                    score += 40
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(sum(r) for r in m)
        score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
        return score


def matrix(text: str | bytes, ecl: str = "M", min_version: int = 1) -> list[list[bool]]:
    data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
    ecl = ecl.upper()
    if ecl not in _ECL_BITS:
        raise QRError("error correction must be L, M, Q or H")
    for version in range(max(1, min_version), 11):
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + len(data) * 8 <= _capacity(version, ecl) * 8:
            break
    else:
        raise QRError(f"too long for a QR code here ({len(data)} bytes; at most {_capacity(10, ecl) - 2} at level {ecl})")
    cw = _codewords(data, version, ecl)
    best, best_score = None, None
    for mask in range(8):
        g = _Grid(version)
        g.functions()
        g.place(cw)
        g.apply_mask(mask)
        g.format_bits(ecl, mask)
        s = g.penalty()
        if best_score is None or s < best_score:
            best, best_score = g, s
    return best.m


def png(mat: list[list[bool]], scale: int = 8, border: int = 4) -> bytes:
    n = len(mat)
    size = (n + 2 * border) * scale
    rows = []
    for y in range(size):
        my = y // scale - border
        line = bytearray([0])                          # filter: none
        for x in range(size):
            mx = x // scale - border
            dark = 0 <= mx < n and 0 <= my < n and mat[my][mx]
            line.append(0 if dark else 255)
        rows.append(bytes(line))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    head = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)       # 8-bit greyscale
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")


def svg(mat: list[list[bool]], border: int = 4) -> str:
    n = len(mat) + 2 * border
    path = "".join(f"M{x + border},{y + border}h1v1h-1z" for y, row in enumerate(mat) for x, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#fff"/><path d="{path}" fill="#000"/></svg>')


def rows(mat: list[list[bool]]) -> list[str]:
    return ["".join("1" if v else "0" for v in r) for r in mat]


def wifi_payload(ssid: str, password: str = "", security: str = "WPA", hidden: bool = False) -> str:
    """The standard Wi-Fi QR text phones understand: WIFI:T:WPA;S:<ssid>;P:<password>;; (special characters escaped)."""
    esc = lambda s: "".join("\\" + c if c in '\\;,:"' else c for c in str(s))  # noqa: E731
    sec = {"wpa": "WPA", "wpa2": "WPA", "wpa3": "WPA", "wep": "WEP", "open": "nopass", "none": "nopass", "nopass": "nopass"}.get(
        str(security or "WPA").lower(), "WPA")
    if not ssid:
        raise QRError("which Wi-Fi network (name)?")
    return f"WIFI:T:{sec};S:{esc(ssid)};" + (f"P:{esc(password)};" if sec != "nopass" else "") + ("H:true;" if hidden else "") + ";"
