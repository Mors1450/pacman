---
name: testing
description: Use to decide and run the right tests and to prove a feature works.
---

Levels: unit (`tests/`), browser (`tests/test_v85_chat_browser.py`, real Chromium + real server), CI-Windows (real runner), user-PC (diagnostics).
Quality gate: `python3 scripts/dev/check.py` (fast) and `--full`.
Screenshot: write a Playwright script that routes `/app`, `/app.js`, `/app.css` from `pacman_ai/winapp/ui/`, stubs `/api/app/state`, saves a PNG, then LOOK at it.
Tests must not depend on the real clock/date, network, or POSIX behaviour. Acceptance list: docs/ACCEPTANCE.md.
