# Acceptance tests: a feature is done only when the real workflow passes

Evidence: **Browser** = real Chromium vs real local server; **Unit** = automated here, no real devices; **CI-Windows** = real Windows runner; **User PC** = only the user's hardware can prove it.

| Feature | Acceptance workflow | Test | Evidence today |
|---|---|---|---|
| Provider routing | configure local Ollama, OpenAI-compatible local/cloud, Anthropic, and offline; enumerate models and health; verify paid calls require explicit opt-in | `test_v87_providers.py` | **Unit: pass**; direct OpenAI/Gemini adapters, hardware-aware model catalog and real credentials remain unproven |
| Chat send/receive | type, Enter, answer from a real tool shows, input clears, follow-up works, no duplicate sends | `test_v85_chat_browser.py` | **Browser: pass** |
| Chat history | reload page and restart server: history is back; damaged file is not fatal; delete/clear persist | `test_v85_chat.py`, browser test | Browser + Unit: pass |
| Chat reliability | failed send returns your text; Stop drops the late reply and cuts the model call; double-submit ignored | `test_v85_chat.py`, browser test | Unit + Browser: pass |
| Streaming | the answer appears while the model is still generating | `core/streaming.py` (`Stream.partial`), `test_stream_words.py`, `test_v76_stream_crm.py`, `test_v85_chat.py` | Unit + Browser (CI-Windows run 51930154027): words show in ~150 ms bursts before the sentence ends; speech per sentence |
| Tool routing | the exam phrases in `core/exam.py` (168 at 2026-12-18) reach the intended tool | `core/exam.py` (+ `test_every_exam_request_is_understood_without_ai`) | Unit: all cases (count = `len(exam.CASES)`) |
| Model picks tools | real model chooses the right tool for the same 68 | `exam.run(brain=True)` needs Ollama | **Unproven** (CI has only a tiny CPU model) |
| YouTube | open browser, search, play a relevant result | `service.go` unit test only | **Not proven end-to-end** (needs real browser on Windows) |
| Voice hears you | speak, correct transcript | `Find my microphone`, `Copy diagnostics` | **User PC** |
| Speech + interruption | TTS stops immediately on interruption, queue dropped | unit tests of the queue logic | Unit only; **User PC** |
| Installer | install, launch, self-test, upgrade, uninstall | `.github/workflows` e2e | **CI-Windows: pass** (previous build) |
| Security alerts | installer / engine / games do not raise high alerts; WindowsUpdater masquerade does | `tests/test_v84*` | Unit: pass |
| GPU use by the model | Ollama reports % on GPU | Health check "AI on graphics card" | **User PC** |
| Memory persists | fact survives restart | `test_core`, memory tests | Unit: pass |
| Coding agent | write code, run tests, fix until green, rollback | `code.build` unit tests with a fake model | Unit only; real-model quality **unproven** |
| Displays | list monitors; CDS_TEST of the current mode; change resolution/refresh/orientation/primary with auto-revert unless kept | `tests/test_v92_devices.py` (RealWindowsDisplays + fakes) | Unit: pass; CI-Windows: enumerate + CDS_TEST pass (fee1e15); real change **User PC** |
| Default audio device | list endpoints; set default via IPolicyConfig (undocumented) and read back | `test_v92_devices.py` (RealWindowsAudio: set-to-current round trip; skips without an endpoint) | Unit: pass; CI-Windows: skipped (the runner has no playback device); switching real speakers **User PC** |
| Bluetooth | paired devices, connected state, battery where exposed (read-only; per-device connect not offered) | `test_v92_devices.py` | Unit: pass; CI-Windows: read passes (fee1e15); real devices/battery **User PC** |
| Printers / scanners | list, default round trip, jobs, pause/resume/cancel one job; WIA scanner list/scan | `test_v92_devices.py` | Unit: pass; CI-Windows: list + default-printer round trip pass (fee1e15); real jobs and scanning **User PC** |
| Cameras | list, privacy switches, which app uses the camera; never turns a camera on | `test_v92_devices.py` | Unit: pass; CI-Windows: read passes (fee1e15); real camera **User PC** |
| Storage | drives, Recycle Bin, largest files, duplicates, cleanup proposal; recycle exact approved paths | `test_v92_devices.py` (RealWindowsStorage recycles a throw-away file) | Unit: pass; CI-Windows: drives, Recycle Bin and a real recycle pass (fee1e15) |

Device control manual checks (user's PC): say "list my monitors" (compare with Settings > Display); "set the resolution to <a lower mode>" then do nothing for 20 s (it must come back), then again and say "keep the display settings"; "make display 2 the main display" with two monitors; "move spotify to display 2"; "save this layout as test", move windows, "restore my test layout"; "switch audio to <headphones>" then check Settings > Sound and "play a test tone"; "list bluetooth devices" with headphones connected (battery shown only if Windows shows it); "show the print queue" with a paused printer and "cancel print job N"; "is my camera blocked" with the camera privacy switch off and on; "find duplicate files in my pictures"; recycle one throw-away file and restore it from the Recycle Bin.
