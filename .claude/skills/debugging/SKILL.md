---
name: debugging
description: Use when something in Pakman is broken: reproduce first, then fix the root cause.
---

1. Reproduce with a failing test or a real run (browser test for UI, unit test for logic). Do not guess.
2. Read the actual error/log. For user bugs, ask for or use the "Copy diagnostics" bundle (`winapp/bugreport.py`).
3. Find the root cause, not the symptom. Check `core/offline.py` rule order when routing steals a phrase.
4. Fix, then re-run the failing test plus `python3 scripts/dev/check.py --full`.
5. Add a regression test. Report what was actually verified and the evidence level.
