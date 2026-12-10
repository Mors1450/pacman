#!/usr/bin/env python3
"""Task-benchmark regression gate (offline: rules + instant path, no AI, nothing executed).

  py scripts/dev/taskbench.py            run in a throw-away PACMAN_HOME, compare every case with the committed baseline,
                                          exit 1 if any case that passed in the baseline now fails
  py scripts/dev/taskbench.py --update   rewrite the baseline (do this only when a change is an intended improvement)
  py scripts/dev/taskbench.py --json     print the full result as JSON

The baseline lives in tests/data/taskbench_offline_baseline.json and is also enforced by tests/test_v92_taskbench.py.
Scores are synthetic (developer-written requests) and measure routing only - never present them as end-to-end proof."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "tests" / "data" / "taskbench_offline_baseline.json"


def run() -> dict:
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    import posix_harness  # noqa: E402 - test support only (developer container); does nothing on Windows
    posix_harness.install()
    os.environ["PACMAN_HOME"] = tempfile.mkdtemp(prefix="pm-taskbench-")
    from pacman_ai.app import PacMan
    from pacman_ai.core import taskbench as tb
    app = PacMan()
    try:
        return tb.run_offline(app, store=False)
    finally:
        try:
            app.stop_services()
        except Exception:  # noqa: BLE001
            pass


def baseline_of(res: dict) -> dict:
    s = res["summary"]
    return {"caseset": s["caseset"], "passed": s["passed"], "total": s["total"], "label": s["label"],
            "cases": {r["id"]: bool(r["ok"]) for r in res["rows"]}}


def compare(base: dict, res: dict) -> dict:
    now = {r["id"]: bool(r["ok"]) for r in res["rows"]}
    common = set(base["cases"]) & set(now)
    return {"regressions": sorted(c for c in common if base["cases"][c] and not now[c]),
            "improvements": sorted(c for c in common if not base["cases"][c] and now[c]),
            "new_cases": sorted(set(now) - set(base["cases"])), "removed_cases": sorted(set(base["cases"]) - set(now))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = run()
    from pacman_ai.core import taskbench as tb
    if a.json:
        print(json.dumps({"summary": res["summary"], "rows": res["rows"]}, indent=1, default=str))
    else:
        print(tb.render(res, misses=80))
    if a.update or not BASELINE.exists():
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(baseline_of(res), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"\nbaseline written: {BASELINE}")
        return 0
    d = compare(json.loads(BASELINE.read_text(encoding="utf-8")), res)
    print(f"\nvs baseline: regressions {len(d['regressions'])}, improvements {len(d['improvements'])}, new cases {len(d['new_cases'])}")
    for c in d["regressions"]:
        print("  REGRESSION", c)
    return 1 if d["regressions"] else 0


if __name__ == "__main__":
    sys.exit(main())
