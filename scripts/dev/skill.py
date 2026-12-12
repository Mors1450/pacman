#!/usr/bin/env python3
"""Skill developer kit: check a skill folder before you share or install it. Nothing is installed.

    py scripts/dev/skill.py new <folder> [instructions|workflow|code]   create a starter skill to edit
    py scripts/dev/skill.py validate <folder|.zip|SKILL.md>            manifest, permissions, files, content hash
    py scripts/dev/skill.py test <folder>                              run the manifest's test cases
                                                                       (workflows as plans; code in the Windows sandbox)
Exit code 0 = valid / all tests passed."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pacman_ai.skillhub import manifest as M, runner, sources  # noqa: E402

STARTERS = {
    "instructions": {"name": "my-skill", "version": "0.1.0", "description": "Explain what this guidance helps with", "kind": "instructions",
                     "examples": ["an example request"], "instructions": "Write the guidance for the assistant here."},
    "workflow": {"name": "my-workflow", "version": "0.1.0", "description": "Set the volume to a chosen level", "kind": "workflow",
                 "examples": ["set my volume for the evening"], "permissions": ["system.volume"],
                 "params": {"level": {"type": "integer", "default": 30, "minimum": 0, "maximum": 100}},
                 "steps": [{"tool": "system.volume", "args": {"action": "set", "level": "{{level}}"}}],
                 "tests": [{"name": "plans one step", "params": {"level": 10}, "expect_tools": ["system.volume"]}]},
    "code": {"name": "my-code-skill", "version": "0.1.0", "description": "Reverse the given text", "kind": "code",
             "examples": ["reverse this text"], "permissions": ["code.execute"],
             "params": {"text": {"type": "string", "required": True}}, "entry": {"language": "python", "file": "main.py"},
             "tests": [{"name": "reverses", "params": {"text": "abc"}, "expect_contains": ["cba"]}]},
}
MAIN_PY = 'import json, sys\nparams = json.load(open(sys.argv[1], encoding="utf-8"))\nprint(params["text"][::-1])\n'


def staged(src):
    tmp = Path(tempfile.mkdtemp(prefix="pmskill")) / "s"
    prov = sources.stage(src, tmp)
    return tmp, prov


def main(argv):
    if len(argv) < 2 or argv[0] not in ("new", "validate", "test"):
        print(__doc__)
        return 2
    cmd, target = argv[0], argv[1]
    if cmd == "new":
        kind = argv[2] if len(argv) > 2 else "workflow"
        d = Path(target)
        if d.exists():
            print(f"{d} already exists")
            return 1
        d.mkdir(parents=True)
        (d / "skill.json").write_text(json.dumps(STARTERS[kind], indent=2), encoding="utf-8")
        if kind == "code":
            (d / "main.py").write_text(MAIN_PY, encoding="utf-8")
        print(f"created a {kind} skill in {d}; edit skill.json, then: py scripts/dev/skill.py validate {d}")
        return 0
    tmp, prov = staged(target)
    try:
        man, notes = M.load(tmp)
        errors, warnings = M.validate(man, tmp)
        print(f"{man.get('name')} {man.get('version')} ({man.get('kind')})  sha256 {M.content_hash(tmp)}")
        for w in notes + warnings:
            print("  warning:", w)
        for e in errors:
            print("  ERROR:", e)
        if errors:
            return 1
        if cmd == "validate":
            print("valid")
            return 0
        sandbox = None
        if man["kind"] == "code":
            from pacman_ai.dev.sandbox import Sandbox
            sandbox = Sandbox()
        res = runner.run_tests(man, tmp, sandbox)
        for r in res:
            print(f"  {'PASS' if r['ok'] else 'FAIL'} {r['name']}: {r['detail']}")
        print(f"{sum(r['ok'] for r in res)}/{len(res)} passed" if res else "no test cases in the manifest")
        return 0 if all(r["ok"] for r in res) else 1
    finally:
        shutil.rmtree(tmp.parent, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
