"""Math lab: a SAFE calculator (never uses eval), exact equation solving (linear, quadratic, cubic, systems), numeric root finding,
calculus helpers, unit conversion and statistics. Pure standard library; sympy is used only for symbolic calculus if you install it.
Everything is deterministic, so homework answers can be double-checked instead of trusted blindly."""
from __future__ import annotations

import ast
import cmath
import math
import re
import statistics
from fractions import Fraction

MAX_EXP = 10_000
CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf, "phi": (1 + 5 ** 0.5) / 2}


class MathError(ValueError):
    pass


def _check_pow(a, b):
    try:
        if isinstance(b, (int, Fraction)) and abs(b) > MAX_EXP:
            raise MathError("exponent too large")
        if isinstance(a, int) and isinstance(b, int) and b > 0 and a != 0 and abs(a) > 1 and b * math.log2(abs(a)) > 20000:
            raise MathError("that number would be astronomically large")
    except OverflowError:
        raise MathError("number too large")


def _f_log(x, base=math.e):
    return math.log(x) if base == math.e else math.log(x, base)


FUNCS = {
    "sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan, "atan2": math.atan2, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "sind": lambda x: math.sin(math.radians(x)), "cosd": lambda x: math.cos(math.radians(x)), "tand": lambda x: math.tan(math.radians(x)),
    "asind": lambda x: math.degrees(math.asin(x)), "acosd": lambda x: math.degrees(math.acos(x)), "atand": lambda x: math.degrees(math.atan(x)),
    "ln": math.log, "log": _f_log, "log10": math.log10, "log2": math.log2, "exp": math.exp, "abs": abs, "round": round,
    "floor": math.floor, "ceil": math.ceil, "deg": math.degrees, "rad": math.radians, "hypot": math.hypot,
    "factorial": lambda n: _fact(n), "gcd": math.gcd, "lcm": math.lcm, "comb": lambda n, k: _comb(n, k), "perm": lambda n, k: _perm(n, k),
    "min": min, "max": max,
}


def _fact(n):
    if int(n) != n or n < 0 or n > 1000:
        raise MathError("factorial needs a whole number from 0 to 1000")
    return math.factorial(int(n))


def _comb(n, k):
    if n > 10000:
        raise MathError("too large")
    return math.comb(int(n), int(k))


def _perm(n, k):
    if n > 10000:
        raise MathError("too large")
    return math.perm(int(n), int(k))


_SPOKEN = ((r"\bsquare root of\s+(\d+(?:\.\d+)?)", r"sqrt(\1)"), (r"\bcube root of\s+(\d+(?:\.\d+)?)", r"(\1)**(1/3)"),
           (r"\b(?:to the power of|raised to(?: the power of)?)\b", "**"), (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
           (r"\b(?:times|multiplied by)\b", "*"), (r"\bdivided by\b", "/"), (r"\bplus\b", "+"), (r"\bminus\b", "-"),
           (r"\s*\b(?:as a decimal|in decimal|as decimal)\b", ""))


def spoken(expr: str) -> str:
    """'12 times 7' -> '12 * 7', 'square root of 144' -> 'sqrt(144)', '3/4 as a decimal' -> '3/4'. Words only - the safe
    evaluator below still decides what is allowed. Pure."""
    s = str(expr)
    for pat, rep in _SPOKEN:
        s = re.sub(pat, rep, s, flags=re.I)
    return s.strip()


def _prep(expr: str) -> str:
    s = spoken(expr).replace("×", "*").replace("÷", "/").replace("−", "-").replace("√", "sqrt").replace("π", "pi").replace("^", "**")
    s = re.sub(r"(\d+(?:\.\d+)?)\s*percent\b", r"\1%", s, flags=re.I)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*", r"(\1/100)*", s, flags=re.I)         # "20% of 50"
    s = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)\s*%", r"(\1/100)", s)
    s = re.sub(r"(\d)\s*(?=(?:pi|e\b|tau|\())", r"\1*", s)                          # 2pi, 3(4+5)
    s = re.sub(r"\)\s*(?=[\w(])", r")*", s)                                         # (a)(b), (a)x
    s = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?=[a-zA-Z](?![\w(]))", r"\1*", s)     # 2x -> 2*x (single-letter variables)
    return s


def _eval(node, env: dict, exact: bool):
    ev = lambda n: _eval(n, env, exact)  # noqa: E731
    if isinstance(node, ast.Expression):
        return ev(node.body)
    if isinstance(node, ast.Constant):
        v = node.value
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise MathError("only numbers are allowed")
        if exact and isinstance(v, float):
            return Fraction(str(v))
        return v
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if not exact and node.id in CONSTS:
            return CONSTS[node.id]
        raise MathError(f"unknown name '{node.id}'")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = ev(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp):
        a, b = ev(node.left), ev(node.right)
        op = node.op
        try:
            if isinstance(op, ast.Add):
                return a + b
            if isinstance(op, ast.Sub):
                return a - b
            if isinstance(op, ast.Mult):
                return a * b
            if isinstance(op, ast.Div):
                if b == 0:
                    raise MathError("division by zero")
                return Fraction(a) / Fraction(b) if exact else a / b
            if isinstance(op, ast.FloorDiv):
                if b == 0:
                    raise MathError("division by zero")
                return a // b
            if isinstance(op, ast.Mod):
                if b == 0:
                    raise MathError("division by zero")
                return a % b
            if isinstance(op, ast.Pow):
                if exact and not (isinstance(b, Fraction) and b.denominator == 1) and not isinstance(b, int):
                    raise MathError("non-integer power")
                if exact:
                    b = int(b)
                _check_pow(a, b)
                if isinstance(a, (int, float, Fraction)) and a == 0 and b < 0:
                    raise MathError("division by zero")
                return a ** b
        except OverflowError:
            raise MathError("number too large")
        raise MathError("operator not allowed")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        name = node.func.id
        if exact:
            if name != "abs":
                raise MathError("not polynomial")
        if name not in FUNCS:
            raise MathError(f"unknown function '{name}'")
        args = [ev(a) for a in node.args]
        try:
            return FUNCS[name](*args)
        except (ValueError, ZeroDivisionError, OverflowError) as e:
            raise MathError(f"{name}() can't do that: {e}")
    raise MathError("that isn't a plain math expression")


def evaluate(expr: str, env: dict | None = None, exact: bool = False):
    if len(expr) > 400:
        raise MathError("expression too long")
    try:
        tree = ast.parse(_prep(expr), mode="eval")
    except SyntaxError:
        raise MathError(f"couldn't understand '{expr}'")
    return _eval(tree, env or {}, exact)


def fmt(v) -> str:
    if isinstance(v, Fraction):
        return str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator} (= {float(v):.10g})"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        s = str(v)
        return s if len(s) <= 60 else f"{v:.12e}"
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.12g}"
    if isinstance(v, complex):
        re_, im = (0.0 if abs(v.real) < 1e-9 else v.real), (0.0 if abs(v.imag) < 1e-9 else v.imag)
        if im == 0:
            return fmt(re_)
        mag = "" if abs(abs(im) - 1) < 1e-9 else fmt(abs(im))
        if re_ == 0:
            return f"{'-' if im < 0 else ''}{mag}i"
        return f"{fmt(re_)} {'+' if im > 0 else '-'} {mag}i"
    return str(v)


def calc(expr: str) -> str:
    """Safe calculator: + - * / ** % // parentheses, constants pi e tau, functions sqrt sin cos tan (radians; sind/cosd in degrees), ln log log10 exp
    factorial comb perm gcd lcm ... and '20% of 50'."""
    return f"{expr.strip()} = {fmt(evaluate(expr))}"


# ------------------------------------------------------------------ equations
def _vars_in(text: str) -> list[str]:
    names = set(re.findall(r"(?<![\w.])([a-zA-Z_]\w*)(?!\w*\()", _prep(text)))
    return sorted(n for n in names if n not in CONSTS)


def _sides(eq: str) -> str:
    if "=" not in eq:
        return eq
    l, _, r = eq.partition("=")
    if "=" in r:
        raise MathError("one '=' per equation")
    return f"({l})-({r})"


def _poly_coeffs(f: str, var: str, max_deg: int = 3):
    """Exact polynomial coefficients [a0, a1, ...] of f in `var` (sampling with exact fractions), or None if f isn't a polynomial of degree <= max_deg."""
    pts = [Fraction(i) for i in range(0, max_deg + 1)]
    ys = [evaluate(f, {var: p}, exact=True) for p in pts]
    n = len(pts)
    # Lagrange -> coefficients via solving Vandermonde with fractions
    A = [[p ** j for j in range(n)] + [y] for p, y in zip(pts, ys)]
    for c in range(n):
        piv = next(r for r in range(c, n) if A[r][c] != 0)
        A[c], A[piv] = A[piv], A[c]
        A[c] = [x / A[c][c] for x in A[c]]
        for r in range(n):
            if r != c and A[r][c] != 0:
                A[r] = [x - A[r][c] * y for x, y in zip(A[r], A[c])]
    co = [A[i][n] for i in range(n)]
    for t in (Fraction(-2), Fraction(5), Fraction(1, 2), Fraction(-7, 3)):             # verify it really is that polynomial
        if evaluate(f, {var: t}, exact=True) != sum(c * t ** i for i, c in enumerate(co)):
            return None
    return co


def _nice_root(q: Fraction) -> str:
    return fmt(q).split(" (")[0]


def _simplify_sqrt(n: int) -> tuple[int, int]:
    """n = k^2 * r  ->  (k, r) with r square-free."""
    k, r, p = 1, n, 2
    while p * p <= r:
        while r % (p * p) == 0:
            r //= p * p
            k *= p
        p += 1
    return k, r


def _exact_quad_text(a: Fraction, b: Fraction, d: Fraction) -> str:
    if d.denominator != 1 or a.denominator != 1 or b.denominator != 1:
        return f"(−{_nice_root(b)} ± √{_nice_root(d)}) / {_nice_root(2 * a)}"
    k, r = _simplify_sqrt(int(d))
    A, B = int(2 * a), int(b)
    g = math.gcd(math.gcd(abs(B), k), abs(A)) or 1
    A, B, k = A // g, B // g, k // g
    rad = f"{k}√{r}" if k != 1 else f"√{r}"
    top = (f"−{B} ± {rad}" if B > 0 else f"{-B} ± {rad}" if B < 0 else f"±{rad}")
    return f"x = ({top}) / {A}" if (B or A != 1) and A != 1 else (f"x = {top}" if A == 1 else f"x = {top} / {A}")


def _quad(a: Fraction, b: Fraction, c: Fraction) -> list[str]:
    d = b * b - 4 * a * c
    if d == 0:
        return [_nice_root(-b / (2 * a))]
    if d > 0:
        n, dd = d.numerator, d.denominator
        rn, rd = math.isqrt(n), math.isqrt(dd)
        if rn * rn == n and rd * rd == dd:
            s = Fraction(rn, rd)
            lo, hi = sorted([(-b + s) / (2 * a), (-b - s) / (2 * a)])
            return [_nice_root(lo), _nice_root(hi)]
        r1, r2 = sorted([(-float(b) + math.sqrt(float(d))) / (2 * float(a)), (-float(b) - math.sqrt(float(d))) / (2 * float(a))])
        return [f"{r1:.10g}", f"{r2:.10g}", f"(exact: {_exact_quad_text(a, b, d)})"]
    z1 = (-complex(b) + cmath.sqrt(complex(d))) / (2 * complex(a))
    z2 = (-complex(b) - cmath.sqrt(complex(d))) / (2 * complex(a))
    return [fmt(complex(round(z1.real, 10), round(z1.imag, 10))), fmt(complex(round(z2.real, 10), round(z2.imag, 10))), "(no real solutions)"]


def _cubic_roots(co: list[Fraction]) -> list[str]:
    a0, a1, a2, a3 = co
    # rational root theorem first
    from itertools import product
    den = a3.denominator * a2.denominator * a1.denominator * a0.denominator
    ints = [int(c * den) for c in (a0, a1, a2, a3)]
    out: list[Fraction] = []
    if ints[0] == 0:
        out.append(Fraction(0))
    else:
        def divs(n):
            n = abs(n)
            return [d for d in range(1, int(n ** 0.5) + 1) if n % d == 0 for d in (d, n // d)] if n < 10 ** 9 else []
        for p, q in product(set(divs(ints[0])), set(divs(ints[3]))):
            for s in (1, -1):
                r = Fraction(s * p, q)
                if sum(c * r ** i for i, c in enumerate(co)) == 0 and r not in out:
                    out.append(r)
    if out:
        r = out[0]
        # synthetic division -> quadratic
        b2 = co[3]
        b1 = co[2] + r * b2
        b0 = co[1] + r * b1
        rest = _quad(b2, b1, b0)
        return [_nice_root(r)] + [x for x in rest if x not in (_nice_root(r),)]
    cs = [complex(c) for c in co]
    roots = [complex(0.4, 0.9) ** k for k in range(3)]
    for _ in range(200):
        new = []
        for i, z in enumerate(roots):
            den_ = cs[3]
            for j, w in enumerate(roots):
                if i != j:
                    den_ *= (z - w)
            new.append(z - (cs[0] + cs[1] * z + cs[2] * z * z + cs[3] * z ** 3) / den_)
        roots = new
    roots.sort(key=lambda z: (abs(z.imag) > 1e-9, z.real))
    return [fmt(complex(round(z.real, 10), round(z.imag, 10))) for z in roots]


def _numeric_roots(f: str, var: str, lo: float = -100.0, hi: float = 100.0) -> list[float]:
    def g(x):
        try:
            return float(evaluate(f, {var: x}))
        except (MathError, OverflowError, ValueError):
            return float("nan")
    roots, n = [], 4000
    xs = [lo + (hi - lo) * i / n for i in range(n + 1)]
    ys = [g(x) for x in xs]
    for i in range(n):
        a, b, fa, fb = xs[i], xs[i + 1], ys[i], ys[i + 1]
        if math.isnan(fa) or math.isnan(fb):
            continue
        if fa == 0:
            roots.append(a)
        elif fa * fb < 0:
            for _ in range(80):
                m = (a + b) / 2
                fm = g(m)
                if math.isnan(fm):
                    break
                if fa * fm <= 0:
                    b = m
                else:
                    a, fa = m, fm
            r = (a + b) / 2
            if abs(g(r)) < 1e-6 * max(1, abs(r)):
                roots.append(r)
    out = []
    for r in roots:
        if not any(abs(r - o) < 1e-6 for o in out):
            out.append(r)
    return out[:8]


def solve(equation: str, var: str = "") -> str:
    """Solve ONE equation for one variable. Exact for linear/quadratic/cubic polynomials; numeric search for anything else (reports that)."""
    f = _sides(equation)
    names = _vars_in(equation)
    if var:
        v = var
    elif len(names) == 1:
        v = names[0]
    elif not names:
        raise MathError("there's no unknown to solve for")
    else:
        raise MathError(f"which variable? I see: {', '.join(names)}")
    co = None
    try:
        co = _poly_coeffs(f, v)
    except MathError:
        co = None
    if co is not None:
        while len(co) > 1 and co[-1] == 0:
            co.pop()
        deg = len(co) - 1
        if deg == 0:
            return "True for every value (identity)." if co[0] == 0 else "No solution (the equation is never true)."
        if deg == 1:
            return f"{v} = {_nice_root(-co[0] / co[1])}"
        if deg == 2:
            r = _quad(co[2], co[1], co[0])
            return f"{v} = " + ", ".join(r[:2]) + ("\n" + r[2] if len(r) > 2 else "")
        r = _cubic_roots(co)
        return f"{v} = " + ", ".join(r)
    roots = _numeric_roots(f, v)
    if not roots:
        return f"No solution found for {v} between -100 and 100 (numeric search)."
    return f"{v} ≈ " + ", ".join(f"{r:.10g}" for r in roots) + "   (numeric search between -100 and 100; not exact)"


def solve_system(equations: str) -> str:
    """Linear system, e.g. '2x + y = 5; x - y = 1'. Exact (fractions) via Gaussian elimination."""
    eqs = [e.strip() for e in re.split(r";|\n|\band\b", equations) if e.strip()]
    if not 2 <= len(eqs) <= 8:
        raise MathError("give 2 to 8 equations separated by ';'")
    names = sorted({n for e in eqs for n in _vars_in(e)})
    if len(names) != len(eqs):
        raise MathError(f"{len(eqs)} equations but {len(names)} unknowns ({', '.join(names)}); I need the same number")
    fs = [_sides(e) for e in eqs]
    zero = {n: Fraction(0) for n in names}
    rows = []
    for f in fs:
        c0 = evaluate(f, zero, exact=True)
        row = []
        for n in names:
            env = dict(zero)
            env[n] = Fraction(1)
            row.append(evaluate(f, env, exact=True) - c0)
        probe = {n: Fraction(i + 3, 2) for i, n in enumerate(names)}
        if c0 + sum(c * probe[n] for c, n in zip(row, names)) != evaluate(f, probe, exact=True):
            raise MathError("that system isn't linear")
        rows.append(row + [-c0])
    n = len(names)
    for c in range(n):
        piv = next((r for r in range(c, n) if rows[r][c] != 0), None)
        if piv is None:
            raise MathError("no unique solution (the equations are dependent or contradictory)")
        rows[c], rows[piv] = rows[piv], rows[c]
        rows[c] = [x / rows[c][c] for x in rows[c]]
        for r in range(n):
            if r != c and rows[r][c] != 0:
                rows[r] = [x - rows[r][c] * y for x, y in zip(rows[r], rows[c])]
    return "\n".join(f"{names[i]} = {fmt(rows[i][n])}" for i in range(n))


# ------------------------------------------------------------------ calculus
def _poly_derivative(expr: str, var: str = "x") -> str | None:
    """Exact derivative of a polynomial like 3x^3 + 2x - 5 (no sympy needed); None if it isn't one. Pure."""
    s = str(expr).replace(" ", "").replace("**", "^").lower()
    if not s or not re.fullmatch(rf"[+-]?[0-9.{var}^*+-]+", s):
        return None
    out: dict[int, float] = {}
    for tok in re.findall(r"[+-]?[^+-]+", s):
        m = re.fullmatch(rf"([+-]?)(\d+(?:\.\d+)?)?\*?({var}(?:\^(\d+))?)?", tok)
        if not m or not (m.group(2) or m.group(3)):
            return None
        c = float(m.group(2) or 1) * (-1 if m.group(1) == "-" else 1)
        n = (int(m.group(4) or 1)) if m.group(3) else 0
        if n:
            out[n - 1] = out.get(n - 1, 0.0) + c * n
    parts = []
    for p in sorted(out, reverse=True):
        c = out[p]
        if c == 0:
            continue
        mag = fmt(abs(c))
        body = (mag if p == 0 else ("" if mag == "1" else mag) + var + (f"^{p}" if p > 1 else ""))
        parts.append(("-" if c < 0 else "+") + body)
    if not parts:
        return "0"
    first = parts[0]
    return (first[1:] if first[0] == "+" else first) + "".join(f" {q[0]} {q[1:]}" for q in parts[1:])


def derive(expr: str, at: str = "", var: str = "x") -> str:
    try:
        import sympy
        x = sympy.Symbol(var)
        d = sympy.diff(sympy.sympify(expr), x)
        out = f"d/d{var} [{expr}] = {d}"
        if at != "":
            out += f"\nat {var}={at}: {sympy.N(d.subs(x, sympy.sympify(at)))}"
        return out
    except ImportError:
        pass
    poly = _poly_derivative(expr, var)
    if poly is not None and at == "":
        return f"d/d{var} [{expr}] = {poly}"
    if at == "":
        return (f"I can work out exact derivatives of polynomials (like 3x^3 + 2x - 5). For '{expr}', give me a point "
                f"(e.g. 'the derivative of {expr} at x=2') and I'll calculate it numerically.")
    x0 = float(evaluate(at))
    h = 1e-5 * max(1.0, abs(x0))
    f = lambda t: float(evaluate(expr, {var: t}))  # noqa: E731
    d = (-f(x0 + 2 * h) + 8 * f(x0 + h) - 8 * f(x0 - h) + f(x0 - 2 * h)) / (12 * h)
    return f"d/d{var} [{expr}] at {var}={fmt(x0)} ≈ {d:.8g}   (numeric)"


def integrate(expr: str, a: str, b: str, var: str = "x") -> str:
    lo, hi = float(evaluate(a)), float(evaluate(b))
    n = 2000
    f = lambda t: float(evaluate(expr, {var: t}))  # noqa: E731
    h = (hi - lo) / n
    s = f(lo) + f(hi) + sum((4 if i % 2 else 2) * f(lo + i * h) for i in range(1, n))
    return f"∫ from {fmt(lo)} to {fmt(hi)} of [{expr}] d{var} ≈ {s * h / 3:.10g}   (numeric, Simpson's rule)"


# ------------------------------------------------------------------ units
UNITS = {
    "length": ("m", {"mm": 1e-3, "cm": 1e-2, "m": 1, "km": 1e3, "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "mi": 1609.344, "nmi": 1852}),
    "mass": ("kg", {"mg": 1e-6, "g": 1e-3, "kg": 1, "t": 1000, "oz": 0.028349523125, "lb": 0.45359237, "st": 6.35029318}),
    "volume": ("l", {"ml": 1e-3, "l": 1, "tsp": 0.00492892159375, "tbsp": 0.01478676478125, "floz": 0.0295735295625, "cup": 0.2365882365, "pt": 0.473176473, "qt": 0.946352946, "gal": 3.785411784, "m3": 1000}),
    "time": ("s", {"ms": 1e-3, "s": 1, "min": 60, "h": 3600, "day": 86400, "week": 604800, "year": 31536000}),
    "speed": ("m/s", {"m/s": 1, "km/h": 1 / 3.6, "mph": 0.44704, "knot": 0.514444, "ft/s": 0.3048}),
    "area": ("m2", {"mm2": 1e-6, "cm2": 1e-4, "m2": 1, "ha": 1e4, "km2": 1e6, "in2": 6.4516e-4, "ft2": 0.09290304, "acre": 4046.8564224, "mi2": 2589988.110336}),
    "data": ("b", {"bit": 1 / 8, "b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4}),
    "energy": ("j", {"j": 1, "kj": 1e3, "cal": 4.184, "kcal": 4184, "wh": 3600, "kwh": 3.6e6, "btu": 1055.05585262}),
    "pressure": ("pa", {"pa": 1, "kpa": 1e3, "bar": 1e5, "psi": 6894.757293168, "atm": 101325, "mmhg": 133.322387415}),
    "power": ("w", {"w": 1, "kw": 1e3, "hp": 745.69987158227}),
    "angle": ("rad", {"rad": 1, "deg": math.pi / 180, "grad": math.pi / 200, "turn": math.tau}),
}
ALIAS = {"meter": "m", "meters": "m", "metre": "m", "metres": "m", "millimeter": "mm", "millimeters": "mm", "centimeter": "cm", "centimeters": "cm", "kilometer": "km", "kilometers": "km",
         "inch": "in", "inches": "in", '"': "in", "foot": "ft", "feet": "ft", "yard": "yd", "yards": "yd", "mile": "mi", "miles": "mi", "gram": "g", "grams": "g", "kilogram": "kg",
         "kilograms": "kg", "kilo": "kg", "kilos": "kg", "milligram": "mg", "pound": "lb", "pounds": "lb", "lbs": "lb", "ounce": "oz", "ounces": "oz", "stone": "st", "tonne": "t",
         "liter": "l", "liters": "l", "litre": "l", "litres": "l", "milliliter": "ml", "milliliters": "ml", "teaspoon": "tsp", "teaspoons": "tsp", "tablespoon": "tbsp", "tablespoons": "tbsp",
         "cups": "cup", "pint": "pt", "pints": "pt", "quart": "qt", "quarts": "qt", "gallon": "gal", "gallons": "gal", "second": "s", "seconds": "s", "sec": "s", "minute": "min", "minutes": "min",
         "hour": "h", "hours": "h", "hr": "h", "days": "day", "weeks": "week", "years": "year", "kph": "km/h", "kmh": "km/h", "knots": "knot", "mps": "m/s", "acres": "acre", "hectare": "ha",
         "hectares": "ha", "byte": "b", "bytes": "b", "kilobyte": "kb", "kilobytes": "kb", "megabyte": "mb", "megabytes": "mb", "gigabyte": "gb", "gigabytes": "gb", "terabyte": "tb",
         "terabytes": "tb", "bits": "bit", "joule": "j", "joules": "j", "calorie": "cal", "calories": "cal", "kilocalorie": "kcal", "kilocalories": "kcal", "pascal": "pa", "watt": "w",
         "watts": "w", "kilowatt": "kw", "horsepower": "hp", "degree": "deg", "degrees": "deg", "radian": "rad", "radians": "rad", "fahrenheit": "f", "celsius": "c", "kelvin": "k",
         "°f": "f", "°c": "c", "degf": "f", "degc": "c", "sqft": "ft2", "sqm": "m2", "m²": "m2", "ft²": "ft2", "cm²": "cm2", "km²": "km2", "m³": "m3"}
TEMPS = {"c", "f", "k"}


def _unit(u: str) -> str:
    k = u.strip().lower().rstrip(".")
    return ALIAS.get(k, k)


def convert(value, frm: str, to: str) -> str:
    v = float(evaluate(str(value)))
    a, b = _unit(frm), _unit(to)
    if a in TEMPS and b in TEMPS:
        c = {"c": v, "f": (v - 32) * 5 / 9, "k": v - 273.15}[a]
        r = {"c": c, "f": c * 9 / 5 + 32, "k": c + 273.15}[b]
        return f"{fmt(v)} °{a.upper() if a != 'k' else ''}{'K' if a == 'k' else ''} = {r:.6g} °{b.upper() if b != 'k' else ''}{'K' if b == 'k' else ''}".replace("°K", "K")
    for name, (_, table) in UNITS.items():
        if a in table and b in table:
            r = v * table[a] / table[b]
            return f"{fmt(v)} {a} = {r:.10g} {b}"
    known = sorted({u for _, t in UNITS.values() for u in t} | TEMPS)
    for name, (_, table) in UNITS.items():
        if a in table or b in table:
            raise MathError(f"can't convert {a} to {b}: they measure different things")
    raise MathError(f"I don't know '{frm}' or '{to}'. Known units: {', '.join(known)}. (Currencies need live rates, which I don't have offline.)")


_CONV = re.compile(r"^\s*(-?[\d.]+(?:e-?\d+)?)\s*([^\s\d][^\s]*(?:\s[a-zA-Z]+)?)\s+(?:to|in|into|as)\s+(\S+)\s*$", re.I)


def convert_text(text: str) -> str:
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)                      # 1,000 -> 1000
    m = _CONV.match(t)
    if not m:
        raise MathError("say it like: 10 miles to km")
    return convert(m.group(1), m.group(2), m.group(3))


# ------------------------------------------------------------------ statistics
def _nums(text) -> list[float]:
    if isinstance(text, (list, tuple)):
        return [float(x) for x in text]
    vals = [float(evaluate(t)) for t in re.split(r"[,;\s]+", str(text).strip()) if t]
    if not vals:
        raise MathError("give me some numbers, e.g. 4, 8, 15, 16, 23, 42")
    return vals


def stats(numbers) -> str:
    v = _nums(numbers)
    n = len(v)
    out = [f"count {n}", f"sum {fmt(sum(v))}", f"mean {fmt(statistics.fmean(v))}", f"median {fmt(statistics.median(v))}"]
    try:
        out.append(f"mode {fmt(statistics.mode(v))}")
    except statistics.StatisticsError:
        pass
    out += [f"min {fmt(min(v))}", f"max {fmt(max(v))}", f"range {fmt(max(v) - min(v))}"]
    if n >= 2:
        out += [f"std dev (sample) {fmt(statistics.stdev(v))}", f"std dev (population) {fmt(statistics.pstdev(v))}", f"variance (sample) {fmt(statistics.variance(v))}"]
    if n >= 4:
        q = statistics.quantiles(v, n=4)
        out.append(f"quartiles {fmt(q[0])} / {fmt(q[1])} / {fmt(q[2])}")
    return "\n".join(out)


def regression(xs, ys) -> str:
    x, y = _nums(xs), _nums(ys)
    if len(x) != len(y) or len(x) < 3:
        raise MathError("need the same count of x and y values, at least 3")
    mx, my = statistics.fmean(x), statistics.fmean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    if sxx == 0:
        raise MathError("all x values are the same")
    slope = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx
    icpt = my - slope * mx
    ss_tot = sum((b - my) ** 2 for b in y)
    ss_res = sum((b - (slope * a + icpt)) ** 2 for a, b in zip(x, y))
    r2 = 1 - ss_res / ss_tot if ss_tot else 1.0
    return f"y = {slope:.6g}·x {'+' if icpt >= 0 else '-'} {abs(icpt):.6g}\nR² = {r2:.4f}  ({'strong' if r2 > .8 else 'moderate' if r2 > .5 else 'weak'} linear fit)\nn = {len(x)}"
