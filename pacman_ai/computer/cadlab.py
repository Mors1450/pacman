"""3D design lab. Describe a part -> Pakman writes OpenSCAD code you can edit, and (for simple shapes) builds a real STL file and an isometric SVG
preview itself, with a filament estimate. Anything more complex is rendered by OpenSCAD when it's installed (winget install --id OpenSCAD.OpenSCAD -e).
Design rules: all sizes in millimetres, every number is range-checked, and model-written OpenSCAD is validated (no include/use/import/surface,
so a model can't make OpenSCAD read arbitrary files)."""
from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path

from .. import paths


class CadError(ValueError):
    pass


# ------------------------------------------------------------------ parameters
def _num(v, name, lo=0.1, hi=1000.0):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise CadError(f"'{name}' must be a number")
    if not lo <= x <= hi:
        raise CadError(f"'{name}' must be between {lo:g} and {hi:g} mm")
    return x


def _int(v, name, lo, hi):
    x = int(_num(v, name, lo, hi))
    return x


def _f(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


def safe_name(name: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip())[:40].strip("_")
    if not n:
        raise CadError("give the design a simple name, like 'phone_stand'")
    return n


# ------------------------------------------------------------------ meshes (triangles of 3 points)
Tri = tuple


def cuboid(x, y, z, w, d, h) -> list:
    p = [(x, y, z), (x + w, y, z), (x + w, y + d, z), (x, y + d, z), (x, y, z + h), (x + w, y, z + h), (x + w, y + d, z + h), (x, y + d, z + h)]
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]       # outward, counter-clockwise
    t = []
    for a, b, c, d_ in quads:
        t += [(p[a], p[b], p[c]), (p[a], p[c], p[d_])]
    return t


def tube(ro, ri, h, seg=64, cx=0.0, cy=0.0, z0=0.0) -> list:
    t = []
    for i in range(seg):
        a0, a1 = 2 * math.pi * i / seg, 2 * math.pi * (i + 1) / seg
        o0, o1 = (cx + ro * math.cos(a0), cy + ro * math.sin(a0)), (cx + ro * math.cos(a1), cy + ro * math.sin(a1))
        t += [((*o0, z0), (*o1, z0), (*o1, z0 + h)), ((*o0, z0), (*o1, z0 + h), (*o0, z0 + h))]
        if ri > 0:
            i0, i1 = (cx + ri * math.cos(a0), cy + ri * math.sin(a0)), (cx + ri * math.cos(a1), cy + ri * math.sin(a1))
            t += [((*i0, z0), (*i1, z0 + h), (*i1, z0)), ((*i0, z0), (*i0, z0 + h), (*i1, z0 + h))]
            t += [((*o0, z0 + h), (*o1, z0 + h), (*i1, z0 + h)), ((*o0, z0 + h), (*i1, z0 + h), (*i0, z0 + h))]
            t += [((*o0, z0), (*i1, z0), (*o1, z0)), ((*o0, z0), (*i0, z0), (*i1, z0))]
        else:
            t += [((cx, cy, z0 + h), (*o0, z0 + h), (*o1, z0 + h)), ((cx, cy, z0), (*o1, z0), (*o0, z0))]
    return t


def sphere(r, seg=32, cx=0.0, cy=0.0, cz=0.0) -> list:
    t = []
    rings = max(4, seg // 2)
    pts = lambda i, j: (cx + r * math.sin(math.pi * i / rings) * math.cos(2 * math.pi * j / seg),  # noqa: E731
                        cy + r * math.sin(math.pi * i / rings) * math.sin(2 * math.pi * j / seg), cz + r * math.cos(math.pi * i / rings))
    for i in range(rings):
        for j in range(seg):
            a, b, c, d = pts(i, j), pts(i + 1, j), pts(i + 1, j + 1), pts(i, j + 1)
            if i == 0:
                t.append((a, b, c))
            elif i == rings - 1:
                t.append((a, b, d))
            else:
                t += [(a, b, c), (a, c, d)]
    return [_orient_out(tr, (cx, cy, cz)) for tr in t]


def _orient_out(tri, centre):
    a, b, c = tri
    n = _normal(tri)
    mid = tuple((a[i] + b[i] + c[i]) / 3 - centre[i] for i in range(3))
    return tri if sum(n[i] * mid[i] for i in range(3)) >= 0 else (a, c, b)


def _area2(poly) -> float:
    return sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))


def _tri_area(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _inside(p, a, b, c) -> bool:
    d1, d2, d3 = _tri_area(p, a, b), _tri_area(p, b, c), _tri_area(p, c, a)
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def triangulate(poly: list) -> list:
    """Ear clipping for a simple polygon (no holes). Returns triangles of indices into poly (counter-clockwise)."""
    idx = list(range(len(poly)))
    if _area2(poly) < 0:
        idx.reverse()
    tris, guard = [], 0
    while len(idx) > 3 and guard < 5000:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if _tri_area(a, b, c) <= 1e-12:
                continue
            if any(_inside(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            raise CadError("the outline crosses itself, so I can't build a solid from it")
    tris.append(tuple(idx))
    return tris


def prism(poly: list, depth: float, swizzle=None) -> list:
    """Extrude a simple 2D outline `depth` along +Z. swizzle maps (x,y,z) -> final coordinates (must be a rotation, determinant +1)."""
    sw = swizzle or (lambda p: p)
    ccw = poly if _area2(poly) > 0 else poly[::-1]
    t = []
    for i0, i1, i2 in triangulate(ccw):
        a, b, c = ccw[i0], ccw[i1], ccw[i2]
        t.append(((*a, depth), (*b, depth), (*c, depth)))
        t.append(((*a, 0.0), (*c, 0.0), (*b, 0.0)))
    n = len(ccw)
    for i in range(n):
        a, b = ccw[i], ccw[(i + 1) % n]
        t += [((*a, 0.0), (*b, 0.0), (*b, depth)), ((*a, 0.0), (*b, depth), (*a, depth))]
    return [tuple(sw(p) for p in tr) for tr in t]


def _normal(tri):
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
    ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
    n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    m = math.sqrt(sum(c * c for c in n)) or 1.0
    return tuple(c / m for c in n)


def signed_volume(tris: list) -> float:
    """Positive when every face points outward (a correctly built solid)."""
    v = 0.0
    for (ax, ay, az), (bx, by, bz), (cx, cy, cz) in tris:
        v += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0
    return v


def volume_mm3(tris: list) -> float:
    return abs(signed_volume(tris))


def bounds(tris: list) -> tuple:
    xs = [p[0] for t in tris for p in t]
    ys = [p[1] for t in tris for p in t]
    zs = [p[2] for t in tris for p in t]
    return (min(xs), max(xs)), (min(ys), max(ys)), (min(zs), max(zs))


def stl_text(name: str, tris: list) -> str:
    out = [f"solid {name}"]
    for t in tris:
        n = _normal(t)
        out.append(f"facet normal {n[0]:.6e} {n[1]:.6e} {n[2]:.6e}\n outer loop")
        out += [f"  vertex {p[0]:.6e} {p[1]:.6e} {p[2]:.6e}" for p in t]
        out.append(" endloop\nendfacet")
    out.append(f"endsolid {name}")
    return "\n".join(out) + "\n"


def _view(tris: list, yaw: float, pitch: float, cx: float, cy: float, size: float) -> tuple[str, tuple]:
    """Polygons for one camera angle, fitted into a (size x size) box centred at (cx, cy)."""
    ya, pa = math.radians(yaw), math.radians(pitch)
    (x0, x1), (y0, y1), (z0, z1) = bounds(tris)
    c = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)

    def proj(p):
        x, y, z = p[0] - c[0], p[1] - c[1], p[2] - c[2]
        xr, yr = x * math.cos(ya) - y * math.sin(ya), x * math.sin(ya) + y * math.cos(ya)
        return xr, z * math.cos(pa) - yr * math.sin(pa), yr * math.cos(pa) + z * math.sin(pa)       # screen x, screen up, nearness

    P = [[proj(p) for p in t] for t in tris]
    allx, ally = [q[0] for t in P for q in t], [q[1] for t in P for q in t]
    span = max(max(allx) - min(allx), max(ally) - min(ally)) or 1.0
    k = size / span
    ox, oy = cx - (max(allx) + min(allx)) / 2 * k, cy + (max(ally) + min(ally)) / 2 * k
    key, fill_l = (0.45, -0.55, 0.70), (-0.6, 0.2, 0.3)
    kn, fn = math.sqrt(sum(v * v for v in key)), math.sqrt(sum(v * v for v in fill_l))
    items = []
    for t, q in zip(tris, P):
        if _tri_area((q[0][0], q[0][1]), (q[1][0], q[1][1]), (q[2][0], q[2][1])) < 0:
            continue                                           # facing away from the camera
        n = _normal(t)
        shade = 0.22 + 0.62 * max(0.0, sum(n[i] * key[i] / kn for i in range(3))) + 0.2 * max(0.0, sum(n[i] * fill_l[i] / fn for i in range(3)))
        shade = min(1.0, shade)
        r, g, b = int(40 + 190 * shade), int(70 + 170 * shade), int(120 + 125 * shade)
        pts = " ".join(f"{ox + v[0] * k:.1f},{oy - v[1] * k:.1f}" for v in q)
        items.append((min(v[2] for v in q) * 0.35 + sum(v[2] for v in q) / 3 * 0.65,
                      f'<polygon points="{pts}" fill="rgb({r},{g},{b})" stroke="rgb({int(r * .55)},{int(g * .55)},{int(b * .6)})" stroke-width="0.7" stroke-linejoin="round"/>'))
    items.sort(key=lambda x: x[0])
    return "".join(i[1] for i in items), ((x1 - x0), (y1 - y0), (z1 - z0))


def preview_svg(tris: list, title: str = "") -> str:
    """Two views of the part (front-right and back-left) so nothing is hidden behind itself."""
    a, dims = _view(tris, 35, 28, 250, 235, 330)
    b, _ = _view(tris, 215, 28, 760, 235, 330)
    d = f"{dims[0]:.1f} × {dims[1]:.1f} × {dims[2]:.1f} mm   (X × Y × Z)"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1010 470" width="1010" height="470" font-family="system-ui,Arial,sans-serif"><rect width="1010" height="470" fill="#f4f6fa"/>'
            f'<text x="505" y="28" text-anchor="middle" font-size="16" font-weight="600" fill="#111">{_x(title)}</text>'
            f'<text x="250" y="60" text-anchor="middle" font-size="12" fill="#777">front-right</text><text x="760" y="60" text-anchor="middle" font-size="12" fill="#777">back-left</text>'
            f'{a}{b}<text x="505" y="452" text-anchor="middle" font-size="13" fill="#444">{_x(d)}</text></svg>')


def _x(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ------------------------------------------------------------------ designs: each returns (openscad_code, mesh_or_None)
def d_box(width=60, depth=40, height=25, wall=2, lid=False):
    w, d, h, t = (_num(width, "width", 5, 500), _num(depth, "depth", 5, 500), _num(height, "height", 3, 500), _num(wall, "wall", 0.4, 20))
    if 2 * t >= min(w, d) or t >= h:
        raise CadError("the walls are too thick for that size")
    lid = str(lid).lower() in ("1", "true", "yes", "on")
    scad = (f"// Open box{' with lid' if lid else ''}: {w:g} x {d:g} x {h:g} mm, wall {t:g} mm\nw={_f(w)}; d={_f(d)}; h={_f(h)}; t={_f(t)};\n"
            "difference(){ cube([w,d,h]); translate([t,t,t]) cube([w-2*t,d-2*t,h]); }\n")
    mesh = (cuboid(0, 0, 0, w, d, t) + cuboid(0, 0, t, w, t, h - t) + cuboid(0, d - t, t, w, t, h - t)
            + cuboid(0, t, t, t, d - 2 * t, h - t) + cuboid(w - t, t, t, t, d - 2 * t, h - t))
    if lid:
        gap, lip = 0.3, min(3.0, h - t)
        scad += ("// Lid (prints flat, lip fits inside the box)\ntranslate([0,d+10,0]) union(){ cube([w,d,t]);\n"
                 f"  translate([t+{_f(gap)},t+{_f(gap)},t]) difference(){{ cube([w-2*t-{_f(2 * gap)},d-2*t-{_f(2 * gap)},{_f(lip)}]);\n"
                 f"    translate([t,t,-0.1]) cube([w-4*t-{_f(2 * gap)},d-4*t-{_f(2 * gap)},{_f(lip + 0.2)}]); }} }}\n")
        oy, ix, iy = d + 10, t + gap, t + gap
        iw, idp, tt = w - 2 * t - 2 * gap, d - 2 * t - 2 * gap, t
        mesh += cuboid(0, oy, 0, w, d, t)
        mesh += (cuboid(ix, oy + iy, t, iw, tt, lip) + cuboid(ix, oy + iy + idp - tt, t, iw, tt, lip)
                 + cuboid(ix, oy + iy + tt, t, tt, idp - 2 * tt, lip) + cuboid(ix + iw - tt, oy + iy + tt, t, tt, idp - 2 * tt, lip))
    return scad, mesh


def d_cylinder(radius=15, height=30, hole_radius=0):
    r, h, hr = _num(radius, "radius", 0.5, 500), _num(height, "height", 0.2, 1000), _num(hole_radius, "hole_radius", 0, 499) if float(hole_radius or 0) else 0.0
    if hr >= r:
        raise CadError("the hole must be smaller than the cylinder")
    scad = (f"// {'Tube' if hr else 'Cylinder'}: radius {r:g}, height {h:g} mm\n$fn=96;\n"
            + (f"difference(){{ cylinder(r={_f(r)}, h={_f(h)}); translate([0,0,-0.1]) cylinder(r={_f(hr)}, h={_f(h + 0.2)}); }}\n" if hr else f"cylinder(r={_f(r)}, h={_f(h)});\n"))
    return scad, tube(r, hr, h, 96)


def d_sphere(radius=20):
    r = _num(radius, "radius", 0.5, 500)
    return f"// Sphere radius {r:g} mm\n$fn=96;\nsphere(r={_f(r)});\n", sphere(r, 48)


def d_cube(width=20, depth=20, height=20):
    w, d, h = _num(width, "width", 0.2, 1000), _num(depth, "depth", 0.2, 1000), _num(height, "height", 0.2, 1000)
    return f"// Block {w:g} x {d:g} x {h:g} mm\ncube([{_f(w)},{_f(d)},{_f(h)}]);\n", cuboid(0, 0, 0, w, d, h)


def d_phone_stand(width=70, depth=80, angle=65, thickness=5, lip=12, length=70):
    W, D, A, T, L, S = (_num(width, "width", 20, 300), _num(depth, "depth", 30, 300), _num(angle, "angle", 30, 85), _num(thickness, "thickness", 2, 20),
                        _num(lip, "lip", 3, 60), _num(length, "length", 30, 250))
    a = math.radians(A)
    sinA, cosA = math.sin(a), math.cos(a)
    yb = D - T * sinA - T * cosA * cosA / sinA
    r1 = (D - S * cosA, T + S * sinA)
    f1 = (r1[0] - T * sinA, r1[1] - T * cosA)
    lip_t = min(4.0, T)
    pts = [(0, 0), (D, 0), (D, T), r1, f1, (yb, T), (lip_t, T), (lip_t, T + L), (0, T + L)]
    if yb <= lip_t + 1 or f1[0] < 0:
        raise CadError("that size doesn't work: make the stand deeper or the support shorter")
    lit = ",".join(f"[{_f(y)},{_f(z)}]" for y, z in pts)
    scad = (f"// Phone/tablet stand: width {W:g}, depth {D:g}, lean angle {A:g} deg\nrotate([90,0,90]) linear_extrude({_f(W)}) polygon([{lit}]);\n")
    return scad, prism([(y, z) for y, z in pts], W, swizzle=lambda p: (p[2], p[0], p[1]))


def d_bracket(length=50, width=20, thickness=4, height=40, hole_diameter=5):
    L, W, T, H, hd = (_num(length, "length", 10, 300), _num(width, "width", 5, 200), _num(thickness, "thickness", 1, 20), _num(height, "height", 10, 300),
                      _num(hole_diameter, "hole_diameter", 1, 30))
    if hd >= W - 2 or hd >= H - T - 2:
        raise CadError("the screw holes are too big for the bracket")
    scad = (f"// L-bracket: base {L:g} mm, upright {H:g} mm, width {W:g}, thickness {T:g}, holes {hd:g} mm\nL={_f(L)}; W={_f(W)}; T={_f(T)}; H={_f(H)}; hd={_f(hd)}; $fn=48;\n"
            "difference(){ union(){ cube([L,W,T]); cube([T,W,H]); }\n"
            "  translate([L*0.7,W/2,-0.1]) cylinder(d=hd,h=T+0.2);\n  translate([L*0.3+T,W/2,-0.1]) cylinder(d=hd,h=T+0.2);\n"
            "  translate([-0.1,W/2,T+(H-T)*0.3]) rotate([0,90,0]) cylinder(d=hd,h=T+0.2);\n  translate([-0.1,W/2,T+(H-T)*0.75]) rotate([0,90,0]) cylinder(d=hd,h=T+0.2); }\n")
    return scad, None


def d_gear(teeth=20, module=2, thickness=6, bore=5):
    n, m, th, bore_d = _int(teeth, "teeth", 6, 120), _num(module, "module", 0.5, 10), _num(thickness, "thickness", 1, 100), _num(bore, "bore", 0, 200)
    pr, outer, root = m * n / 2, m * n / 2 + m, m * n / 2 - 1.25 * m
    if bore_d >= root * 2 - 2:
        raise CadError("the centre hole is too big for this gear")
    base_w, tip_w = math.pi * m * 0.55, math.pi * m * 0.28
    scad = (f"// Spur gear: {n} teeth, module {m:g} (pitch diameter {2 * pr:g} mm), thickness {th:g}, bore {bore_d:g}. Simplified tooth shape.\n"
            f"n={n}; root={_f(root)}; outer={_f(outer)}; bw={_f(base_w)}; tw={_f(tip_w)}; $fn=96;\n"
            f"difference(){{ linear_extrude({_f(th)}) union(){{ circle(r=root);\n  for(i=[0:n-1]) rotate(i*360/n) polygon([[root-0.05,-bw/2],[outer,-tw/2],[outer,tw/2],[root-0.05,bw/2]]); }}\n"
            f"  translate([0,0,-0.1]) cylinder(d={_f(bore_d)}, h={_f(th + 0.2)}); }}\n")
    return scad, None


def d_keychain(text="PACMAN", length=60, width=20, thickness=3, hole_diameter=4):
    t = re.sub(r"[^A-Za-z0-9 ._-]", "", str(text))[:16].strip() or "HI"
    L, W, T, hd = _num(length, "length", 20, 200), _num(width, "width", 10, 80), _num(thickness, "thickness", 1.2, 10), _num(hole_diameter, "hole_diameter", 2, 10)
    if hd >= W - 2:
        raise CadError("the key-ring hole is too big for the tag")
    scad = (f'// Keychain tag with raised text "{t}"\nL={_f(L)}; W={_f(W)}; T={_f(T)}; hd={_f(hd)}; $fn=48;\n'
            "difference(){ hull(){ translate([W/2,W/2,0]) cylinder(d=W,h=T); translate([L-W/2,W/2,0]) cylinder(d=W,h=T); }\n"
            "  translate([W/2,W/2,-0.1]) cylinder(d=hd,h=T+0.2); }\n"
            f'translate([L*0.58,W/2,T]) linear_extrude(1.2) text("{t}", size=W*0.4, halign="center", valign="center");\n')
    return scad, None


def _posts(xy, ro, ri, h, z0):
    mesh = []
    for x, y in xy:
        mesh += tube(ro, ri, h, 32, x, y, z0)
    return mesh


def _case(w, d, h, t, post_xy, post_od, post_h, hole_d, name, extra_note=""):
    """Open case base with screw posts (mesh) and a matching lid (OpenSCAD only). Posts are placed so they touch the
    walls but never overlap them, so the mesh volume is exact."""
    ro, ri = post_od / 2, hole_d / 2
    pts = ",".join(f"[{_f(x)},{_f(y)}]" for x, y in post_xy)
    scad = (f"// {name}: {w:g} x {d:g} x {h:g} mm outside, wall {t:g} mm. {extra_note}\n"
            f"w={_f(w)}; d={_f(d)}; h={_f(h)}; t={_f(t)}; $fn=48;\n"
            f"posts=[{pts}];\n"
            "// base with screw posts\n"
            "difference(){ union(){ difference(){ cube([w,d,h]); translate([t,t,t]) cube([w-2*t,d-2*t,h]); }\n"
            f"    for(p=posts) translate([p[0],p[1],t]) cylinder(d={_f(post_od)}, h={_f(post_h)}); }}\n"
            f"  for(p=posts) translate([p[0],p[1],t+0.01]) cylinder(d={_f(hole_d)}, h={_f(post_h + 1)}); }}\n"
            "// lid (printed flat beside the base): plate with a rim that fits inside the walls\n"
            "translate([0,d+10,0]) difference(){ union(){ cube([w,d,t]);\n"
            "    translate([t+0.3,t+0.3,t]) difference(){ cube([w-2*t-0.6,d-2*t-0.6,2.5]); translate([1.6,1.6,-0.1]) cube([w-2*t-0.6-3.2,d-2*t-0.6-3.2,2.7]); } }\n"
            f"  for(p=posts) translate([p[0],p[1],-0.1]) cylinder(d={_f(hole_d + 0.4)}, h={_f(t + 3)}); }}\n")
    mesh = (cuboid(0, 0, 0, w, d, t) + cuboid(0, 0, t, w, t, h - t) + cuboid(0, d - t, t, w, t, h - t)
            + cuboid(0, t, t, t, d - 2 * t, h - t) + cuboid(w - t, t, t, t, d - 2 * t, h - t)
            + _posts(post_xy, ro, ri, post_h, t))
    return scad, mesh


def d_enclosure(width=80, depth=60, height=30, wall=2.4, screw=3.0, post=7.0, post_height=8.0):
    """Electronics enclosure: base + corner screw posts (STL) and a matching lid with screw holes (OpenSCAD)."""
    w, d, h, t = (_num(width, "width", 25, 300), _num(depth, "depth", 25, 300), _num(height, "height", 10, 200), _num(wall, "wall", 1, 6))
    sd, po, ph = _num(screw, "screw", 1.5, 6), _num(post, "post", 4, 14), _num(post_height, "post_height", 3, 60)
    if po <= sd + 1.2:
        raise CadError("the posts are too thin for that screw size")
    if ph > h - t - 2:
        raise CadError("the posts are taller than the case")
    r = po / 2
    xy = [(t + r, t + r), (w - t - r, t + r), (t + r, d - t - r), (w - t - r, d - t - r)]
    if w - 2 * (t + po) < 2 or d - 2 * (t + po) < 2:
        raise CadError("the case is too small for four corner posts")
    return _case(w, d, h, t, xy, po, ph, sd, "Electronics enclosure", "Screw posts in the four corners; lid screws down onto them.")


def d_pi_case(height=26, wall=2.4, clearance=1.0):
    """Case for a Raspberry Pi 4 / 3B+ (85 x 56 mm board, mounting holes on a 58 x 49 mm pattern). Port cut-outs are NOT included."""
    ht, t, c = _num(height, "height", 18, 80), _num(wall, "wall", 1.5, 5), _num(clearance, "clearance", 0.3, 4)
    bw, bd = 85.0, 56.0
    w, d = bw + 2 * (t + c), bd + 2 * (t + c)
    ox, oy = t + c, t + c
    xy = [(ox + x, oy + y) for x, y in ((3.5, 3.5), (3.5 + 58, 3.5), (3.5, 3.5 + 49), (3.5 + 58, 3.5 + 49))]
    return _case(w, d, ht, t, xy, 6.0, 4.0, 2.5, "Raspberry Pi 4 case", "Posts match the board's M2.5 holes (58 x 49 mm). No port cut-outs yet - cut or file them for your cables.")


def d_hinge(length=40, height=30, thickness=3, pin=3.0, clearance=0.4):
    """Two-leaf barrel hinge that stands upright (pin axis vertical). Print both leaves and the pin; the pin is a separate part."""
    L, H, T, pd, cl = (_num(length, "length", 15, 150), _num(height, "height", 15, 120), _num(thickness, "thickness", 2, 10),
                       _num(pin, "pin", 1.5, 8), _num(clearance, "clearance", 0.2, 0.8))
    R = max(pd / 2 + 2.0, T * 1.2)
    if L < R * 3:
        raise CadError("the leaves are too short for that pin")
    seg = (H - 2 * cl) / 3
    zs = [0.0, seg + cl, 2 * (seg + cl)]
    hole_r = pd / 2 + cl / 2
    scad = (f"// Barrel hinge: leaves {L:g} mm, height {H:g}, thickness {T:g}, pin {pd:g} mm, clearance {cl:g} mm. Print 2 leaves + 1 pin.\n"
            f"L={_f(L)}; H={_f(H)}; T={_f(T)}; R={_f(R)}; pr={_f(pd / 2)}; hr={_f(hole_r)}; cl={_f(cl)}; seg={_f(seg)}; $fn=48;\n"
            "module knuckle(z){ translate([0,0,z]) difference(){ cylinder(r=R,h=seg); translate([0,0,-0.1]) cylinder(r=hr,h=seg+0.2); } }\n"
            "// leaf A (knuckles 1 and 3) and leaf B (knuckle 2) sit side by side for printing\n"
            "union(){ knuckle(0); knuckle(2*(seg+cl)); translate([R-0.01,-T/2,0]) cube([L,T,H]); }\n"
            "translate([0,R*3,0]) mirror([1,0,0]) union(){ knuckle(seg+cl); translate([R-0.01,-T/2,seg+cl]) cube([L,T,seg]); }\n"
            f"translate([0,-R*3,0]) cylinder(r={_f(pd / 2)}, h={_f(H)});\n")
    mesh = []
    # leaf A
    for z in (zs[0], zs[2]):
        mesh += tube(R, hole_r, seg, 48, 0.0, 0.0, z)
    mesh += cuboid(R, -T / 2, 0, L, T, H)
    # leaf B (mirrored beside it)
    mesh += tube(R, hole_r, seg, 48, 0.0, R * 3, zs[1])
    mesh += cuboid(-R - L, R * 3 - T / 2, zs[1], L, T, seg)
    # pin
    mesh += tube(pd / 2, 0.0, H, 32, 0.0, -R * 3, 0.0)
    return scad, mesh


DESIGNS = {
    "box": (d_box, "open box, optionally with a lid: width, depth, height, wall, lid=true"),
    "cylinder": (d_cylinder, "cylinder or tube: radius, height, hole_radius"),
    "sphere": (d_sphere, "ball: radius"),
    "block": (d_cube, "solid block: width, depth, height"),
    "phone_stand": (d_phone_stand, "phone/tablet stand: width, depth, angle, thickness, lip, length"),
    "bracket": (d_bracket, "L-shaped screw bracket: length, width, thickness, height, hole_diameter (needs OpenSCAD for the STL)"),
    "gear": (d_gear, "spur gear: teeth, module, thickness, bore (needs OpenSCAD for the STL)"),
    "enclosure": (d_enclosure, "electronics case with screw posts + lid: width, depth, height, wall, screw, post, post_height"),
    "pi_case": (d_pi_case, "Raspberry Pi 4 case with correct mounting posts: height, wall, clearance (no port cut-outs)"),
    "hinge": (d_hinge, "barrel hinge, 2 leaves + pin: length, height, thickness, pin, clearance"),
    "keychain": (d_keychain, "keychain tag with text: text, length, width, thickness, hole_diameter (needs OpenSCAD for the STL)"),
}

PLA_DENSITY = 1.24            # g/cm3


def estimate(mesh: list) -> str:
    v = volume_mm3(mesh)
    (x0, x1), (y0, y1), (z0, z1) = bounds(mesh)
    solid_g = v / 1000 * PLA_DENSITY
    meters = v / (math.pi * 0.875 ** 2) / 1000
    return (f"size {x1 - x0:.1f} × {y1 - y0:.1f} × {z1 - z0:.1f} mm, solid volume {v / 1000:.2f} cm³\n"
            f"PLA estimate: about {solid_g * 0.35:.0f}–{solid_g * 0.6:.0f} g of filament at typical settings ({solid_g:.0f} g if printed fully solid), roughly {meters * 0.45:.1f}–{meters * 0.7:.1f} m of 1.75 mm filament. "
            "Rough guide only; your slicer gives the real number.")


def design(kind: str, params: dict | None = None, name: str = "") -> str:
    kind = kind.strip().lower().replace(" ", "_")
    if kind not in DESIGNS:
        raise CadError("designs I can make: " + "; ".join(f"{k} ({v[1]})" for k, v in DESIGNS.items()))
    fn = DESIGNS[kind][0]
    clean = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    try:
        scad, mesh = fn(**clean)
    except TypeError as e:
        import inspect
        raise CadError(f"unknown setting for {kind}. Valid: {', '.join(inspect.signature(fn).parameters)}") from e
    nm = safe_name(name or kind)
    folder = paths.sub("cad")
    (folder / f"{nm}.scad").write_text(scad, encoding="utf-8")
    lines = [f"Wrote {folder / (nm + '.scad')} (open it in OpenSCAD to tweak)"]
    if mesh:
        (folder / f"{nm}.stl").write_text(stl_text(nm, mesh), encoding="utf-8")
        (folder / f"{nm}.svg").write_text(preview_svg(mesh, nm.replace("_", " ")), encoding="utf-8")
        lines += [f"Wrote {folder / (nm + '.stl')} (ready for your slicer)", f"Preview: {folder / (nm + '.svg')}", estimate(mesh)]
        if kind in ("enclosure", "pi_case"):
            lines.append("The STL is the base with its screw posts. The matching lid (with screw holes) is in the .scad file: open it in OpenSCAD and export the lid part.")
        if kind == "hinge":
            lines.append("The STL has both leaves and the pin laid out side by side. Print the pin separately and slide it in.")
    else:
        lines.append("This one needs OpenSCAD to make the STL/preview: `winget install --id OpenSCAD.OpenSCAD -e`, then say 'render " + nm + "'.")
    return "\n".join(lines)


# ------------------------------------------------------------------ model-written OpenSCAD
BANNED = re.compile(r"\b(include|use|import|surface)\b|file\s*=", re.I)


def validate_scad(code: str) -> None:
    if len(code) > 100_000:
        raise CadError("that code is too long (100 KB limit)")
    stripped = re.sub(r"//.*|/\*.*?\*/", "", code, flags=re.S)
    stripped = re.sub(r'"(?:[^"\\]|\\.)*"', '""', stripped)               # words inside text("...") are harmless
    if BANNED.search(stripped):
        raise CadError("include/use/import/surface are not allowed (they read files)")
    for m in re.finditer(r"\$fn\s*=\s*(\d+)", code):
        if int(m.group(1)) > 400:
            raise CadError("$fn above 400 would take forever to render")
    if code.count("{") != code.count("}") or code.count("(") != code.count(")"):
        raise CadError("brackets don't match: check the code")


def write_scad(name: str, code: str) -> str:
    validate_scad(code)
    p = paths.sub("cad") / f"{safe_name(name)}.scad"
    p.write_text(code, encoding="utf-8")
    return f"saved {p}"


def render(name: str, fmt: str = "stl", timeout: int = 240) -> str:
    fmt = fmt.lower()
    if fmt not in ("stl", "png", "3mf", "off"):
        raise CadError("format must be stl, png, 3mf or off")
    exe = shutil.which("openscad")
    if not exe:
        raise CadError("OpenSCAD isn't installed: winget install --id OpenSCAD.OpenSCAD -e")
    src = paths.sub("cad") / f"{safe_name(name)}.scad"
    if not src.exists():
        raise CadError(f"no design called '{name}'. Make one first (cad.design) or save code (cad.write)")
    validate_scad(src.read_text(encoding="utf-8"))
    out = src.with_suffix("." + fmt)
    cmd = [exe, "-o", str(out)] + (["--imgsize=900,700", "--autocenter", "--viewall"] if fmt == "png" else []) + [str(src)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CadError("rendering took too long; simplify the design or lower $fn")
    if r.returncode or not out.exists():
        raise CadError("OpenSCAD failed: " + (r.stderr.strip().splitlines() or ["unknown error"])[-1][:200])
    return f"rendered {out} ({out.stat().st_size // 1024} KB)"


def list_designs() -> str:
    folder = paths.sub("cad")
    mine = sorted(p.stem for p in folder.glob("*.scad"))
    return ("Designs I can generate:\n" + "\n".join(f"  {k}: {v[1]}" for k, v in DESIGNS.items())
            + ("\n\nYour saved designs: " + ", ".join(mine) if mine else ""))
