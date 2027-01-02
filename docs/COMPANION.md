# Phone companion: design, threat model and limits

Two ways for your phone to reach Pakman. Both are **off by default**, and both use the same paired-device list, the same remote policy and the same approval rules.

| Transport | Where | Status |
|---|---|---|
| Wi-Fi companion page (HTTPS on your home network) | `ext/companion/server.py`, `winapp/ui/phone.{html,js,css}` | Unit (real TLS socket on 127.0.0.1, phone simulated in Python). **Unproven on the user's PC**: a real phone browser on real Wi-Fi, Windows Firewall prompt, WebCrypto on the phone. |
| Telegram bot (existing, hardened) | `ext/phone.py` | Unit, with a fake Telegram server. **Unproven on the user's PC** with a real bot. |

## Turning it on (Wi-Fi companion)
1. Pakman > Phone > **Wi-Fi companion** > *Turn on*. Pakman listens only on this PC's private LAN address (port 8766 by default). It refuses `0.0.0.0` and public addresses, and it drops connections from non-private addresses before the TLS handshake. Windows Firewall may ask whether to allow Pakman on private networks. Allow private only.
2. *Get pairing code*. The PC shows the page address, the certificate's SHA-256 fingerprint, an 8-character code that is valid for 5 minutes and works once, and a QR code of `https://<pc>:<port>/#pair=<code>&fp=<first 16 hex of the fingerprint>`. The code rides in the URL fragment, which browsers never send to a server; the phone page reads it once and removes it from the address bar.
3. On the phone, scan the QR code (or open the address and type the code). Accept the certificate warning **only if** the fingerprint the browser shows matches the one on the PC; the page shows the expected start of the fingerprint. If the server answers pairing with a different certificate fingerprint than the QR code named, the page refuses to keep the pairing.
4. The phone stores its device id and a 256-bit device secret in the page's local storage. The PC keeps only a salted SHA-256 of the secret, plus a 6-digit **check code** (20 bits of HMAC-SHA256(secret, "pakman-device-check")). The phone computes the same code from its secret and shows it; the PC lists it next to the device. Matching codes mean the device in the list is the phone in your hand; a device you don't recognise, or a code that doesn't match, should be revoked.

## Protocol
- `POST /api/pair {code, name}` gives `{device, secret}`. The code is single use, and 5 wrong codes lock pairing for 15 minutes.
- `POST /api/session {device, secret}` gives `{session, key, server_time}`. The session key lives in memory only and lasts 12 hours. A restart, revocation or Emergency Stop panic drops sessions.
- Every other request carries `X-PM-Session`, `X-PM-Ts`, `X-PM-Nonce` and `X-PM-Sig = HMAC-SHA256(key, METHOD\nPATH?QUERY\nTS\nNONCE\nSHA256(body))`. The server checks the MAC first, then the ±60 s clock-skew window, then rejects a reused nonce (replay). Nonces are remembered for twice the window.
- Failures are counted per address: 8 lock that address for 15 minutes, and 40 overall cause a short global lock. There is a per-device rate limit (120/min) and a request limit (6 asks/min, one at a time).
- Strict CSP (`default-src 'none'; script-src 'self'; ...`), `X-Frame-Options: DENY`, `nosniff` and `no-store` are set. The Host header must equal the bound address (stops DNS rebinding). POST must be `application/json` (forces a CORS preflight, which is never granted). Bodies are capped at 16 KB. The page uses `textContent` only.

## What a remote device may do
- See status, recent tasks, its own requests and notifications (estop/alerts/reminders/notify events, redacted).
- Send a text request. It runs through the **normal** orchestrator and Guardian with `source="phone"`, and `ext/companion/policy.py` applies on top in `ToolRegistry.call`:
  - **Never runs remotely, even with approval:** `terminal.run`, `sandbox.*`, `admin.*` (UAC), `vault.*`, `git.*`, `dev.*`, self-modification (`self.*`, `evolve.*`, `selftrain.*`, plugins/skillpacks/integrations), and anything that would store work to run later under the PC's identity (`schedule.*`, `trigger.*`, `bg.*`, `overnight.*`, `protocol.*`, `mission.*`, `plan.*`, `autopilot.*`). Read-only status tools in those families (`mission.status`, `plan.status`, `schedule.list`, ...) stay allowed.
  - **Fresh approval on the phone for this exact action:** risk ≥ 2, plus privacy reads (screen, camera, clipboard, mail, history...) and desktop/external actions (apps, input, windows, files, browser, messages, calls, shop, smart home, power/lock). Remembered "always allow" grants, `allow` policies and the autonomy level are ignored for remote requests.
  - **Risk 3** is refused remotely unless `phone.allow_high` is set at the PC. Even then it needs a per-action approval. **Risk 4** is denied for everyone.
- Approve or deny. Each approval is bound to a random request id, the device it was shown to, a SHA-256 digest of tool + arguments, and an expiry (120 s by default). A wrong digest, another device, expiry or a second answer is refused. Unanswered approvals become DENY. "Remember" is never offered remotely. The phone can also answer approvals waiting at the PC, except admin/shell/secret ones and HIGH unless allowed.
- Emergency Stop: sets the Guardian e-stop, cancels running requests, denies every waiting approval (local and remote) and kills tracked processes. **Resuming is only possible at the PC.**
- Unpair itself; **Panic** = Emergency Stop + revoke every phone (Wi-Fi and Telegram).
- Every remote request, approval, tool call, denial, pairing, auth failure and revocation is in the hash-chained audit log with the device id (`lan-...` or `tg-<chat>`).

## Telegram bot hardening
- The allow-list is `phone.chat_ids`. Each paired chat is also a `tg-<chat>` device on the Phone page, revocable there. Strangers are silently ignored, and so are group chats.
- Approvals show **Allow / Deny inline buttons**. `callback_data` = `ap:<request id>:<first 16 hex of the action digest>:y|n`. A press is accepted only from the paired private chat, from the same user, for a still-waiting request with a matching digest. Typing `YES <code>` still works. A wrong code denies that request, and a bare "yes" never approves.
- `/stop`, `/unpair`, `/panic`, `/status`. While Emergency Stop is on, new requests are refused.

## Threat model
| Threat | Mitigation | Residual risk |
|---|---|---|
| Someone on the same Wi-Fi tries to use the page | Pairing code (40 bits, 5 tries, 5 min, one use) shown only on the PC; HMAC on every request; per-address lockout | A person who can see your PC screen during pairing |
| Network sniffing / replay | TLS 1.2+; HMAC with timestamp + nonce; nonce cache; skew window | None known for passive attackers |
| Active man-in-the-middle on the LAN at first visit | Self-signed cert + fingerprint shown on the PC; the browser remembers the accepted cert and warns if it changes | **A browser page cannot pin a certificate itself.** If you click through a warning without comparing the fingerprint, an attacker who is actively intercepting at that moment could relay the pairing. The QR code (stdlib encoder in `pacman_ai/util_qr.py`) carries the fingerprint so the page can show what to compare, but the page's own check of the fingerprint the server reports is not proof against an active relay, which can rewrite it. The device check code shows whether the phone that paired is yours. |
| Stolen/lost phone | Instant revoke on the PC; panic from any phone; sessions dropped; secret verifier deleted | The thief can act until you revoke. They still can't run shell/admin/secret actions, and HIGH actions are off by default. |
| Malicious web page in the phone's browser (XSS/CSRF) | Strict CSP, no inline script, `textContent` only; JSON-only POST, so no simple-request CSRF; signed requests need the in-memory key | The device secret is in localStorage, so it is readable by script on that origin. That is acceptable only because CSP allows no third-party script. |
| DNS rebinding from a site you visit on the PC | Host header must equal `ip:port` | |
| Prompt injection through a remote request | Same Guardian/taint rules as local, plus the remote deny list and fresh approvals | The model can still be fooled into *proposing* an action. You see it and must approve it. |
| Remote laundering (schedule a job that later runs as the PC) | Scheduling/trigger/background/mission tools are denied remotely | |
| Exposure to the internet | Binds a private address only and drops non-private peers | If you port-forward it yourself, the auth still holds, but don't. |
| Telegram account takeover | Only paired chats; per-action approvals; revocation from the PC | Telegram chats aren't end-to-end encrypted. Don't send secrets. |

## Not done / honest gaps
- No passkeys/MFA. The pairing code plus PC-side approval is the second factor.
- No push to the phone page: it polls every 3 s while open, and every 15 s while hidden. Telegram is the push channel.
- Device secrets are in a JSON file in `%APPDATA%\PacMan` (salted hashes only, not DPAPI-wrapped). The cert private key is stored unencrypted in the same per-user folder.
- No Windows CI test yet starts the companion and reaches it from another machine. Firewall behaviour is unproven.
