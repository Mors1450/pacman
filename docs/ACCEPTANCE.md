# Acceptance tests: a feature is done only when the real workflow passes

Evidence: **Browser** = real Chromium vs real local server; **Unit** = automated here, no real devices; **CI-Windows** = real Windows runner; **User PC** = only the user's hardware can prove it.

| Feature | Acceptance workflow | Test | Evidence today |
|---|---|---|---|
| Provider routing | configure local Ollama, OpenAI-compatible local/cloud, Anthropic, and offline; enumerate models and health; verify paid calls require explicit opt-in | `test_v87_providers.py` | **Unit: pass**; direct OpenAI/Gemini adapters, hardware-aware model catalog and real credentials remain unproven |
| Chat send/receive | type, Enter, answer from a real tool shows, input clears, follow-up works, no duplicate sends | `test_v85_chat_browser.py` | **Browser: pass** |
| Chat history | reload page and restart server: history is back; damaged file is not fatal; delete/clear persist | `test_v85_chat.py`, browser test | Browser + Unit: pass |
| Chat reliability | failed send returns your text; Stop drops the late reply and cuts the model call; double-submit ignored | `test_v85_chat.py`, browser test | Unit + Browser: pass |
| Streaming tokens | answer appears word by word | none yet | **Not implemented** |
| Tool routing | 68 spoken commands reach the intended tool | `core/exam.py` (+ `test_every_exam_request_is_understood_without_ai`) | Unit: 68/68 |
| Model picks tools | real model chooses the right tool for the same 68 | `exam.run(brain=True)` needs Ollama | **Unproven** (CI has only a tiny CPU model) |
| YouTube | open browser, search, play a relevant result | `service.go` unit test only | **Not proven end-to-end** (needs real browser on Windows) |
| Voice hears you | speak, correct transcript | `Find my microphone`, `Copy diagnostics` | **User PC** |
| Speech + interruption | TTS stops immediately on interruption, queue dropped | unit tests of the queue logic | Unit only; **User PC** |
| Installer | install, launch, self-test, upgrade, uninstall | `.github/workflows` e2e | **CI-Windows: pass** (previous build) |
| Security alerts | installer / engine / games do not raise high alerts; WindowsUpdater masquerade does | `tests/test_v84*` | Unit: pass |
| GPU use by the model | Ollama reports % on GPU | Health check "AI on graphics card" | **User PC** |
| Memory persists | fact survives restart | `test_core`, memory tests | Unit: pass |
| Coding agent | write code, run tests, fix until green, rollback | `code.build` unit tests with a fake model | Unit only; real-model quality **unproven** |
