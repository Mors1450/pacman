"""Static check: finds names a function uses that are never defined anywhere it can see (the bug class `NameError: name 'v' is not defined`).
No third-party linter needed. Used by test_quality.py."""
import builtins
import symtable
from pathlib import Path


def undefined_names(path: Path) -> list[tuple[str, str, int]]:
    src = path.read_text(encoding="utf-8")
    top = symtable.symtable(src, str(path), "exec")
    module_names = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    known = module_names | set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__path__", "__builtins__", "__class__"}
    found = []

    def walk(tab, scope):
        for sym in tab.get_symbols():
            n = sym.get_name()
            if tab.get_type() != "module" and sym.is_global() and not sym.is_local() and not sym.is_parameter() and sym.is_referenced() and n not in known:
                found.append((scope, n, tab.get_lineno()))
        for child in tab.get_children():
            walk(child, f"{scope}.{child.get_name()}" if scope else child.get_name())

    walk(top, "")
    return found
