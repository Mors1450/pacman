"""Code analyzer: static analysis of Python (AST-based - complexity, bugs, security smells), plus syntax checks
for shell and JavaScript. No code is executed."""
from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
from pathlib import Path
from ..paths import expand as _expand

SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", "build", "dist", ".tox", ".mypy_cache"}
SECRET_NAME = re.compile(r"(password|passwd|secret|token|api_?key|private_?key)", re.I)
SEV = {"high": 0, "medium": 1, "low": 2, "info": 3}


def _complexity(fn: ast.AST) -> int:
    n = 1
    for node in ast.walk(fn):
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.Assert)):
            n += 1
        elif isinstance(node, ast.BoolOp):
            n += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            n += 1 + len(node.ifs)
        elif hasattr(ast, "match_case") and isinstance(node, ast.match_case):
            n += 1
    return n


def _call_name(node: ast.Call) -> str:
    f = node.func
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if isinstance(f, ast.Name):
        parts.append(f.id)
    return ".".join(reversed(parts))


def analyze_python(source: str, filename: str = "<string>") -> dict:
    try:
        tree = ast.parse(source, filename)
    except SyntaxError as e:
        return {"file": filename, "syntax_error": f"line {e.lineno}: {e.msg}", "issues": [
            {"line": e.lineno or 0, "sev": "high", "msg": f"syntax error: {e.msg}"}], "functions": [], "lines": source.count("\n") + 1}
    issues, funcs = [], []

    def add(node, sev, msg):
        issues.append({"line": getattr(node, "lineno", 0), "sev": sev, "msg": msg})

    imported: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imported[(a.asname or a.name).split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name != "*":
                    imported[a.asname or a.name] = node.lineno
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            length = (node.end_lineno or node.lineno) - node.lineno + 1
            cx = _complexity(node)
            funcs.append({"name": node.name, "line": node.lineno, "length": length, "complexity": cx})
            if length > 80:
                add(node, "low", f"function '{node.name}' is {length} lines long - consider splitting it")
            if cx > 12:
                add(node, "medium", f"function '{node.name}' has high cyclomatic complexity ({cx})")
            for d in node.args.defaults + [x for x in node.args.kw_defaults if x]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    add(node, "medium", f"mutable default argument in '{node.name}' (shared between calls)")
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                add(node, "medium", "bare 'except:' also swallows KeyboardInterrupt/SystemExit")
            elif len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                add(node, "low", "exception silently ignored (except ...: pass)")
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            if name in ("eval", "exec"):
                add(node, "high", f"{name}() executes arbitrary code")
            elif name == "os.system":
                add(node, "high", "os.system() runs through a shell - prefer subprocess with an argument list")
            elif name.startswith("subprocess.") and isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True:
                add(node, "high", "subprocess with shell=True - command-injection risk if any part is user-controlled")
            elif name in ("pickle.load", "pickle.loads", "marshal.loads"):
                add(node, "high", f"{name}() on untrusted data can execute code")
            elif name == "yaml.load" and "Loader" not in kw:
                add(node, "high", "yaml.load without Loader - use yaml.safe_load")
            elif re.match(r"requests\.(get|post|put|delete|head|patch|request)$", name) and "timeout" not in kw:
                add(node, "low", f"{name}() without a timeout can hang forever")
            elif name in ("hashlib.md5", "hashlib.sha1"):
                add(node, "low", f"{name} is weak for security purposes")
            elif name == "tempfile.mktemp":
                add(node, "medium", "tempfile.mktemp is race-prone - use mkstemp/NamedTemporaryFile")
        elif isinstance(node, ast.Assign):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and len(node.value.value) >= 8:
                for t in node.targets:
                    tn = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else "")
                    if tn and SECRET_NAME.search(tn):
                        add(node, "high", f"possible hard-coded secret in '{tn}'")
        elif isinstance(node, ast.Compare):
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(comp, ast.Constant) and isinstance(comp.value, (int, str)) \
                        and not isinstance(comp.value, bool):
                    add(node, "low", "comparing with 'is' to a literal - use ==")

    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    used |= {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    exported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets) \
                and isinstance(n.value, (ast.List, ast.Tuple)):
            exported = {e.value for e in n.value.elts if isinstance(e, ast.Constant)}
    if not filename.endswith("__init__.py"):
        for name, line in imported.items():
            if name not in used and name not in exported and name != "annotations":
                issues.append({"line": line, "sev": "low", "msg": f"unused import '{name}'"})
    todos = len(re.findall(r"#\s*(TODO|FIXME|XXX|HACK)", source))
    if todos:
        issues.append({"line": 0, "sev": "info", "msg": f"{todos} TODO/FIXME comment(s)"})
    issues.sort(key=lambda i: (SEV[i["sev"]], i["line"]))
    return {"file": filename, "lines": source.count("\n") + 1, "functions": funcs, "issues": issues,
            "classes": sum(isinstance(n, ast.ClassDef) for n in ast.walk(tree))}


def _syntax_check(path: Path) -> list[dict]:
    suffix, out = path.suffix.lower(), []
    try:
        if suffix in (".sh", ".bash") and shutil.which("bash"):
            r = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, timeout=15)
            if r.returncode:
                out.append({"line": 0, "sev": "high", "msg": f"bash syntax error: {r.stderr.strip()[:200]}"})
            if shutil.which("shellcheck"):
                r = subprocess.run(["shellcheck", "-f", "gcc", str(path)], capture_output=True, text=True, timeout=30)
                for line in r.stdout.splitlines()[:15]:
                    m = re.match(r".*?:(\d+):\d+: (\w+): (.*)", line)
                    if m:
                        out.append({"line": int(m.group(1)), "sev": "medium" if m.group(2) == "error" else "low", "msg": "shellcheck: " + m.group(3)})
        elif suffix in (".js", ".mjs", ".cjs") and shutil.which("node"):
            r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=15)
            if r.returncode:
                out.append({"line": 0, "sev": "high", "msg": f"JavaScript syntax error: {r.stderr.strip()[:200]}"})
    except (OSError, subprocess.TimeoutExpired):
        pass
    return out


def analyze_path(path: str, max_files: int = 400) -> str:
    root = Path(_expand(path)).resolve()
    if not root.exists():
        raise FileNotFoundError(str(root))
    files = [root] if root.is_file() else []
    if root.is_dir():
        for dp, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP]
            files += [Path(dp) / n for n in names if n.endswith((".py", ".sh", ".bash", ".js", ".mjs"))]
            if len(files) >= max_files:
                break
    all_issues, total_lines, nfuncs, worst = [], 0, 0, []
    for f in files:
        try:
            src = f.read_text(errors="replace", encoding="utf-8")
        except OSError:
            continue
        if f.suffix == ".py":
            r = analyze_python(src, str(f))
            total_lines += r["lines"]
            nfuncs += len(r["functions"])
            worst += [(fn["complexity"], f"{f.name}:{fn['name']}") for fn in r["functions"]]
            all_issues += [{**i, "file": str(f)} for i in r["issues"]]
        else:
            total_lines += src.count("\n") + 1
            all_issues += [{**i, "file": str(f)} for i in _syntax_check(f)]
    all_issues.sort(key=lambda i: (SEV[i["sev"]], i["file"], i["line"]))
    counts = {s: sum(1 for i in all_issues if i["sev"] == s) for s in SEV}
    lines = [f"Analyzed {len(files)} file(s), {total_lines} lines, {nfuncs} Python functions",
             "Findings: " + ", ".join(f"{counts[s]} {s}" for s in SEV)]
    if worst:
        lines.append("Most complex: " + ", ".join(f"{n} ({c})" for c, n in sorted(worst, reverse=True)[:3]))
    lines.append("")
    for i in all_issues[:40]:
        rel = os.path.relpath(i["file"], root if root.is_dir() else root.parent)
        lines.append(f"[{i['sev'].upper():6}] {rel}:{i['line']}  {i['msg']}")
    if len(all_issues) > 40:
        lines.append(f"...and {len(all_issues) - 40} more")
    if not all_issues:
        lines.append("No issues found.")
    return "\n".join(lines)
