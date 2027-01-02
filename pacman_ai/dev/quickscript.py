"""'Write me a cinematic turtle animation in Python, in Notepad': ONE runnable script, written by the model, checked, saved
and opened - not a project with a test suite (that is code.build).

Measured on the owner's PC (2027-01-01): the request fell through to the general brain, which answered nothing ("My AI brain
didn't answer that"). Here the steps are fixed and each one is checked:
  1. the model writes the file (one fenced code block; prose around it is dropped),
  2. Python code is compiled (syntax only - it is NOT run); a syntax error gets one repair round with the exact error,
  3. it is saved as a new file in Documents\\Pakman code (never overwriting),
  4. it is opened in the editor you named (Notepad by default) and the window is looked for.
Running it is a separate step you ask for ("run it"), because it is code a model wrote."""
from __future__ import annotations

import re
import time
from pathlib import Path

SYSTEM = ("You write ONE complete, runnable program file for the user's request. Reply with the code only, in a single fenced "
          "code block. No explanations before or after. It must run as-is with the standard library unless the request names a "
          "library. For turtle graphics: set up the screen, animate with screen.tracer(0) and screen.update() in a timed loop "
          "(ontimer), and end with turtle.done() so the window stays open. Never read, write or delete the user's files, never "
          "use the network, and never run shell commands.")

LANGS = {"python": ".py", "javascript": ".js", "html": ".html", "powershell": ".ps1", "batch": ".bat", "c#": ".cs", "java": ".java",
         "c++": ".cpp", "c": ".c", "css": ".css", "text": ".txt"}


def language_of(request: str) -> str:
    t = (request or "").lower()
    for name in ("powershell", "javascript", "html", "java", "c#", "c++", "css", "python"):
        if re.search(r"(?<![\w+#])" + re.escape(name) + r"(?![\w+#])", t):
            return name
    if re.search(r"\b(turtle|pygame|tkinter|pip)\b", t):
        return "python"
    return "python"


def extract_code(reply: str) -> str:
    """The code inside the first fenced block; the whole reply when there is no fence (some small models skip it)."""
    m = re.search(r"```[ \t]*[\w+#.-]*[ \t]*\r?\n(.*?)```", reply or "", re.S)
    if m:
        return m.group(1).strip("\n") + "\n"
    m = re.search(r"```[ \t]*[\w+#.-]*[ \t]*\r?\n(.*)$", reply or "", re.S)          # cut off before the closing fence
    if m:
        return m.group(1).strip("\n") + "\n"
    return (reply or "").strip() + "\n"


def syntax_error(code: str, lang: str) -> str:
    if lang != "python":
        return ""
    try:
        compile(code, "<pakman script>", "exec")
        return ""
    except SyntaxError as e:
        return f"line {e.lineno}: {e.msg}"


def slug(request: str, lang: str) -> str:
    t = re.sub(r"\b(?:can you|could you|please|write|make|create|code|build|generate|give|me|a|an|the|some|for|in|into|with|"
               r"using|notepad|python|javascript|html|code|script|program|file|something|cool|nice|really)\b", " ", (request or "").lower())
    words = re.findall(r"[a-z0-9]+", t)[:4]
    return "_".join(words) or "script"


def unique(folder: Path, stem: str, ext: str) -> Path:
    p = folder / f"{stem}{ext}"
    n = 2
    while p.exists():
        p = folder / f"{stem}_{n}{ext}"
        n += 1
    return p


def write_script(router, request: str, editor: str = "notepad", folder: str | Path | None = None, opener=None, windows=None,
                 wait: float = 10.0) -> str:
    from .. import paths
    lang = language_of(request)
    ext = LANGS.get(lang, ".txt")
    messages = [{"role": "user", "content": f"Request: {request}\nLanguage: {lang}"}]
    comp = router.complete(messages, SYSTEM, hint="hard", max_tokens=2500, temperature=0.3)
    if getattr(comp, "backend", "") == "offline" or not (comp.text or "").strip():
        raise RuntimeError("no AI model answered, so there's no code to write. Check the AI model page (is Ollama running?)")
    code = extract_code(comp.text)
    err = syntax_error(code, lang)
    repaired = False
    if err:                                            # one repair round, with the exact error
        messages += [{"role": "assistant", "content": comp.text},
                     {"role": "user", "content": f"That code has a syntax error ({err}). Reply with the whole corrected file only."}]
        comp2 = router.complete(messages, SYSTEM, hint="hard", max_tokens=2500, temperature=0.2)
        code2 = extract_code(comp2.text or "")
        err2 = syntax_error(code2, lang)
        if err2:
            raise RuntimeError(f"the model's code still has a syntax error after one fix ({err2}), so I didn't save it")
        code, repaired = code2, True
    if len(code.strip()) < 20:
        raise RuntimeError("the model's reply had no real code in it")
    base = Path(folder) if folder else paths.user_path("~/Documents") / "Pakman code"
    base.mkdir(parents=True, exist_ok=True)
    path = unique(base, slug(request, lang), ext)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(code, encoding="utf-8", newline="\n")
    tmp.replace(path)
    if path.read_text(encoding="utf-8") != code:
        raise RuntimeError(f"{path} didn't read back as written")
    lines = code.count("\n")
    checked = " It compiles (not run yet)." if lang == "python" else ""
    fixed = " I fixed one syntax error the model made." if repaired else ""
    if not editor:
        return f"Wrote {path.name} ({lines} lines) in {base}.{checked}{fixed}"
    from ..computer import desk
    (opener or desk.open_with)(str(path), editor)
    if windows is not None or wait > 0:
        from ..computer.fileops import _wait_window
        shown = _wait_window([path.name, path.stem], wait, windows)
    else:
        shown = ""
    where = f"and opened it in {editor.title()} ('{shown}')" if shown else f"and asked {editor.title()} to open it (I didn't see its window yet)"
    run = " Say 'run it' to play it." if lang == "python" else ""
    return f"Wrote {path.name} ({lines} lines) in {base} {where}.{checked}{fixed}{run}"


def last_script(folder: str | Path | None = None) -> Path | None:
    from .. import paths
    base = Path(folder) if folder else paths.user_path("~/Documents") / "Pakman code"
    if not base.is_dir():
        return None
    files = [p for p in base.iterdir() if p.is_file() and p.suffix == ".py"]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def run_script(path: str | Path | None = None, folder: str | Path | None = None, popen=None) -> str:
    """Start the newest (or the named) script in its own window, with the Python that runs Pakman's own scripts. Started, not
    waited for: a turtle window stays open until you close it."""
    import shutil
    import subprocess
    p = Path(path) if path else last_script(folder)
    if p is None or not p.is_file():
        raise FileNotFoundError("there's no script to run yet - ask me to write one first")
    py = shutil.which("pyw") or shutil.which("pythonw") or shutil.which("py") or shutil.which("python")
    if not py:
        raise RuntimeError("Python isn't installed on this PC (I couldn't find py or python). Install it from python.org, then say 'run it' again")
    proc = (popen or subprocess.Popen)([py, str(p)], cwd=str(p.parent))
    time.sleep(0.8)
    code = proc.poll() if hasattr(proc, "poll") else None
    if code not in (None, 0):
        raise RuntimeError(f"{p.name} stopped straight away (exit code {code}). Open it and look at the error, or ask me to fix it")
    return f"Started {p.name} with {Path(py).name}. Its window should be open now; close it to stop."
