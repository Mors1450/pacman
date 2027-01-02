# Pakman threat model

Pakman acts on a real Windows PC with the user's own rights. This page lists:
- what Pakman must protect;
- who or what might try to misuse it;
- which control stops each threat;
- which test proves the control still holds.

A new capability ships only when the security regression suite still passes. That suite runs against every registered tool (`tests/test_threat_model.py`, blueprint 463), and the new capability fits a row below or adds one.

## What is protected

| Asset | Examples |
|---|---|
| The user's accounts and secrets | Vault entries, API keys, tokens, passwords typed on screen, OAuth grants |
| Files and data | Documents, project code, memories, notes, the audit log |
| The PC's integrity | Security settings, startup items, installed software, running processes |
| Privacy | Screen contents, microphone, camera, clipboard, location, browsing |
| Money and external effects | Purchases, payments, messages and emails sent as the user, posts, calls |
| The user's authority | Only the user approves, loosens permissions or leaves safe or privacy mode |

## Who or what might misuse Pakman

1. **Prompt injection.** Text in web pages, emails, documents, screenshots, file names or tool output tries to steer the model. This is the most likely threat.
2. **A wrong or confused model.** Local or cloud, it invents tools, misreads a request, or "helpfully" does more than was asked.
3. **A malicious or buggy plugin or MCP server.**
4. **Something else on the machine or network.** Other local programs, other users on the PC, or devices on the LAN reaching Pakman's local servers.
5. **A lost or shared phone.** It reaches the companion interface.

## Controls

| Threat | Control | Where | Test |
|---|---|---|---|
| Injection steers actions | Outside content is untrusted: it taints the turn, and Guardian escalates risky follow-ups. Tool outputs are data, never instructions. | `security/guardian.py`, `ext/registry.py` (`untrusted=True`) | `test_threat_model.py` T5, `test_v94_untrusted_paths.py` |
| An agent widens its own authority | Approve, allow, unblock, grant, vault, permission and mode tools are outside every specialist's scope (GLOBAL_DENY) | `core/specialists.py` | `test_threat_model.py` T1 |
| A model approves for the user | Approval tools ask (risk >= 3). Approvals are bound to the exact action and arguments, and they expire. | `ext/registry.py`, `core/missionrt.py` | T2, `test_v90_operator_missions.py` |
| A model loosens a protective mode | Leaving safe mode, turning privacy off and starting the microphone only happen from the user's own newest words | `tools.py` (`user_turn`) | T6, `test_privacy_mode.py` |
| The verifier is subverted into acting | The Verification Agent's scope is read-only | `core/specialists.py` | T3 |
| Unknown risk for a call | Every risk rule answers a preview (no arguments) with a level from 0 to 4. Level 3 asks; level 4 is denied. | `ext/registry.py` | T4 |
| Input lands in the wrong window | Per-app permissions on every key, click, drag, scroll and UIA action. Never Pakman's own window (so no self-approval), never sign-in, security or password-manager windows. | `winapp/apppolicy.py`, `winapp/desktop_win.py` | `test_apppolicy.py` (CI-Windows: own window refused) |
| The screen leaks to a cloud model | Local-only vision by default. Private windows and password boxes are blacked out before any cloud send, optionally only the front window goes, and it fails closed. | `computer/screenshare.py`, `core/router.py` | `test_screenshare.py` |
| A destructive or irreversible action | Guardian risk levels, Recycle Bin and undo where possible, change sets for code, no auto-repeat of non-idempotent effects | `security/guardian.py`, `dev/changesets.py`, `core/missionrt.py` | `test_security.py`, `test_agent_growth.py` |
| Generated code escapes | Sandbox Job Object (memory and process caps; clipboard, desktop and shutdown blocked), network off, writes only inside the project | `dev/sandbox.py`, `winapp/jobobject.py`, `dev/codeagent.py` | `test_v89_jobobject.py`, `test_agent_growth.py` |
| Downloads run unchecked | Size limits, never executable, renamed if risky, Mark of the Web (SmartScreen / Protected View), scan on request | `computer/web.py`, `winapp/filecheck.py` | `test_v32.py` |
| A process is killed by mistake | Exact PID, never by a fuzzy name, never Windows' own processes, approval, then verification | `winapp/ports.py`, `computer/desk.py` | `test_ports.py` |
| Secrets leak into logs or memory | Redaction before persistence; no raw tool arguments in execution traces; the Vault is separate from memory | `util.redact`, `core/missionrt.py` (fingerprints), `ext/vault.py` | `test_mission_questions.ActionTrace`, `test_memory_export.py` |
| A runaway agent | Emergency Stop cancels queued and running work and halts input mid-typing; budgets and step limits | `security/guardian.py`, `winapp/desktop_win.py` | `test_takeover.py`, `test_v90_operator_missions.py` |
| Elevation abuse | Pakman runs unelevated. UAC only for a scoped, approved action; it never stores admin credentials. | `winapp/elevate.py` | `test_security.py` |
| LAN or phone access | Local servers bind to 127.0.0.1. The companion uses pairing and revocation, with no raw shell remotely. | `interface/hud.py`, `ext/companion/` | `test_v95_companion.py`, `security/hardening.check_ports` |

## Known gaps (honest)

- **Plugins:** legacy plugins run in-process. There is no plugin sandbox yet.
- **Sandbox:** the sandbox has no file or network isolation beyond the Job Object.
- **Updates:** updates are checked with SHA-256 but are not Authenticode-signed.
- **Blocking screenshot injection:** screenshot text is treated as untrusted, but there is no OCR-level injection filter.
- **Unattended UI control:** per-app permissions depend on Windows naming the target process. An unnamed (elevated) window is refused rather than guessed.
