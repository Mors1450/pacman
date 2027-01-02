# Connectors and the event engine

Evidence for everything on this page is **Unit**: automated tests with labelled fake HTTP/SMTP servers and fake event sources
(`tests/test_v92_connectors_events.py`). The Windows-only watchers (folders, Downloads, processes, power, network) have real-API
tests that run only on Windows (`WindowsReal`). Nothing here has been checked against the real Google, Microsoft or GitHub services
or on the user's PC yet: it is **unproven on your PC** until you connect an account and it works.

## Connectors (`pacman_ai/ext/connectors/`)

| Connector | What you provide | Default permissions | Write permissions (each use asks, with a preview) |
|---|---|---|---|
| `github` | Fine-grained token in the Vault as `github_token` | `repo.read`, `actions.read` | `issues.write` (new issue, comment) |
| `microsoft` (Outlook calendar, Outlook mail, OneDrive) | Free Entra app registration with public client flows on; `connector.setup microsoft client_id=...`; `connector.connect microsoft` (device code) | `calendar.read`, `mail.read`, `files.read` | `calendar.write`, `mail.write` (drafts, Deleted Items), `mail.send`, `files.write` (upload up to 4 MB, never overwrites) |
| `google` (Calendar, Gmail) | Google Cloud project with the Calendar and Gmail APIs and an OAuth client of type "Desktop app"; client ID via `connector.setup`, client secret in the Vault as `google_client_secret`; `connector.connect google` (browser sign-in to a 127.0.0.1 address, PKCE) | `calendar.read`, `mail.read` | `calendar.write`, `mail.write` (drafts, Trash), `mail.send` |
| `mail` (any IMAP/SMTP provider with app passwords) | `pacman-ai mail setup` (IMAP), `mail.smtp_host` (+ `mail.smtp_port`: 465 = TLS, 587 = STARTTLS) | `mail.read` (read-only IMAP) | `mail.send` |
| `home` (Home Assistant) | `home.url` + Vault `home_assistant_token` | `devices.read`, `devices.control` | `devices.security` (locks, covers, alarms, sirens; every use is HIGH risk) |

Rules shared by all of them:
- **Secrets live only in the Vault.** Config holds only public values (client IDs, tenant, host names). OAuth tokens are one Vault entry per connector and refresh automatically; a revoked token gives "sign-in expired. Run: connector.connect ...".
- **Least privilege.** Read scopes are on by default; write scopes need `connector.grant <id> <scope>`, which itself asks you. OAuth sign-ins request only the scopes granted in Pakman, so after granting a write scope you must sign in again.
- **Pinned hosts, no redirects.** Each connector sends credentials only to its own API hosts over HTTPS.
- **Rate limits and retries.** Each connector has a token bucket. `Retry-After` and GitHub's rate-limit headers are honoured. Only GET/HEAD requests are retried, with exponential backoff and jitter. A send, create or upload is never repeated automatically. ETags make unchanged GitHub/Google reads cheap.
- **Verified writes.** Created issues and events are read back; uploads compare sizes; trash checks the folder or label; Gmail checks for the `SENT` label. SMTP reports "accepted for delivery", which is all SMTP can tell us.
- **Health and history.** `connector.health` makes one real call per connector and reports ok / needs setup / vault locked / sign-in expired / rate limited / unreachable / permission denied. `connector.history` and the `connector_log` table record every action and its outcome, with secrets redacted. The audit log gets one entry per HTTP request (method, host and path only, no query strings).
- **Off switch.** `connector.disable <id>` refuses every call. `connector.disconnect <id>` revokes the access where the provider allows it (Google) and deletes the stored credentials. For GitHub and Microsoft it tells you where to revoke by hand.
- **Emergency Stop** cancels connector requests before they are sent.

Tools: `connector.list/health/setup/connect/disconnect/enable/disable/grant/revoke/history`, `github.repos/issues/prs/ci/watch/issue_create/comment`,
`calendar.find/create/update` (`calendar.today`/`upcoming`/alerts now also include connected Google/Outlook calendars),
`mail.search/send/trash/draft_cloud`, `drive.list/search/upload`, `home.health/scope`.

## Event engine (`pacman_ai/intel/events.py`)

Subscription API for routines, agents and the UI:

```python
sid = app.events.subscribe("download.finished", fn)   # fnmatch patterns: "device.*", "github.ci_*", "*"
app.events.unsubscribe(sid)
app.events.emit("my.event", {"x": 1}, key="dedup-key", persist=False, severity="info")
app.events.recent(20, "file.*"); app.events.status(); app.events.catalog()
```

Each event is a dict `{name, ts, source, key, severity, data}`. `data` is untrusted. Events are delivered on one worker thread, so a broken subscriber never affects the others. Keyed events are deduplicated in memory, and `persist=True` events also across restarts (table `event_seen`).

A watcher starts only when some subscription needs its events, stops when nothing needs it, and stops during Emergency Stop. A crashed watcher retries with backoff and shows the error in `events.status`.

| Source | Events | How |
|---|---|---|
| folders (`events.watch_folder`) | `file.created/modified/deleted/renamed` | `ReadDirectoryChangesW` (CancelIoEx to stop) |
| downloads | `download.finished` | the same, on the real Downloads folder: `.crdownload`/`.part`/`.partial` turns into the final file |
| process | `process.started/stopped` | Toolhelp32 snapshot diff (default every 3 s) |
| device | `device.connected/disconnected` | long-lived PowerShell `Register-CimIndicationEvent` on `Win32_PnPEntity`; device IDs are hashed |
| power | `power.changed`, `battery.low` | `GetSystemPowerStatus` every 30 s |
| network | `network.changed` | `NotifyAddrChange` (kernel notification) + `InternetGetConnectedState` |
| notifications | `notification.arrived` | Windows' notification database (`winapp/notifications.py`), only with `notifications.read` consent, re-read only when the file changes; existing notifications are a baseline, not news |
| github | `github.ci_failed/passed` | Actions runs of `events.github_repos` (`github.watch`), ETag polling, `X-Poll-Interval`, backoff up to 30 min; runs already finished when watching starts are not reported |
| calendar | `calendar.soon` | emitted by the existing calendar alert job |
| schedule | `schedule.fired` | the existing scheduler, job kind `event` |

## Event rules (`pacman_ai/automation/eventrules.py`)

`eventrule.add name=... event=... action=notify|prompt|protocol text=... [match={...}] [deliver=auto|speak|post|silent] [cooldown] [max_per_hour]`

- Rules never run shell commands. `prompt` starts a background request, and every tool it uses still goes through the Guardian. Event data is passed to it as quoted untrusted data.
- Per rule: dedup by (rule, event key), cooldown, hourly cap, pause/resume/remove, and a run history (`eventrule.history`) that also records why it did not run: duplicate, cooling down, rate limit, quiet hours, paused, Emergency Stop.
- Worthiness filter decides **speak / post / silent**. Critical events may speak during quiet hours (`voice.quiet_hours`); other events are only posted. A focus session or being away from the PC means post. High severity, or a rule set to speak, means speak, up to `events.speak_per_hour` (6) times an hour. During quiet hours, prompt and protocol actions wait unless `events.run_in_quiet_hours` is on.

## Known gaps
- No CalDAV (ICS feeds remain read-only), no Google Drive, no mail forwarding/labels/archive, no Outlook/Gmail "send draft" tool (sending goes directly from the preview).
- OneDrive uploads over 4 MB (upload sessions) are not implemented.
- There is no Connectors/Events page in the desktop UI yet: everything is reachable through chat/tools and `app.connectors.status()` / `app.events.status()`.
- Microsoft and Google sign-in, real Graph/Gmail/GitHub responses, and Windows device/network events have never been run against the real services or on the user's PC.
