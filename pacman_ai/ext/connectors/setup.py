"""Builds Pakman's connectors and registers their tools. Kept out of tools.py so the shared catalog only needs one line."""
from __future__ import annotations

import time

from ...util import short
from .base import ConnectorError, ConnectorManager

MAIL_ORDER = ("google", "microsoft", "mail")
CAL_ORDER = ("google", "microsoft")


def build(app, transport=None, sleep=time.sleep) -> ConnectorManager:
    from .github import GitHub
    from .google import Google
    from .home import Home
    from .mailsmtp import MailSMTP
    from .microsoft import Microsoft
    m = ConnectorManager(app.cfg, app.vault, app.db, app.audit, transport=transport, sleep=sleep,
                         cancelled=lambda: app.guardian.estopped, bus=app.bus)
    m.home = getattr(app, "home", None)
    for cls in (GitHub, Microsoft, Google, MailSMTP, Home):
        m.add(cls)
    return m


# ---------------------------------------------------------------------- helpers shared by the tools

def _ready(m: ConnectorManager, cid: str, scope: str) -> bool:
    c = m.connectors.get(cid)
    try:
        return bool(c and m.enabled(cid) and c.configured() and scope in m.granted(cid))
    except Exception:  # noqa: BLE001
        return False


def pick(m: ConnectorManager, order, scope: str, account: str = ""):
    account = (account or "").strip().lower()
    if account:
        c = m.get({"gmail": "google", "outlook": "microsoft", "imap": "mail", "smtp": "mail"}.get(account, account))
        m.require(c.id, scope)
        if not c.configured():
            raise ConnectorError(f"{c.title} isn't set up. {c.setup_help}", "needs_setup")
        return c
    for cid in order:
        if _ready(m, cid, scope):
            return m.connectors[cid]
    names = ", ".join(m.connectors[c].title for c in order if c in m.connectors)
    raise ConnectorError(f"no connected account can do that ('{scope}'). Set up one of: {names} (connector.list shows how), "
                         f"and grant the permission with connector.grant <account> {scope}", "needs_setup")


def calendar_events(m: ConnectorManager, lo: float, hi: float) -> list[dict]:
    out = []
    for cid in CAL_ORDER:
        if _ready(m, cid, "calendar.read"):
            out += m.run(cid, "calendar.read", f"{int((hi - lo) / 3600)} h window", lambda c=m.connectors[cid]: c.events(lo, hi))
    return out


def _when(text: str) -> float:
    from ...automation.timeparse import parse_when
    p = parse_when(str(text or ""))
    if not p or not p.spec.startswith("at:"):
        raise ValueError("give one specific time, like 'tomorrow at 3pm' or 'friday at 10:30'")
    return float(p.spec[3:])


def _fmt_mail(rows: list[dict], account: str) -> list[str]:
    return [f"[{account}:{short(r.get('id', ''), 60)}] {'' if r.get('read') else '* '}{short(r.get('name') or r.get('from', ''), 30)}: "
            f"{r.get('subject')} - {short(r.get('preview', ''), 90)}" for r in rows]


def register(app, T) -> None:  # noqa: C901 - flat list of tools, like tools.py
    m: ConnectorManager = app.connectors

    def wrap(fn):
        def run(*a, **k):
            try:
                return fn(*a, **k)
            except ConnectorError as e:
                raise RuntimeError(str(e)) from None
        return run

    # ---- framework
    def _list():
        rows = m.status()
        return "\n".join(f"{r['id']:<10} {r['state']:<12} {r['title']}  read: {', '.join(r['can_read']) or '-'}  change: {', '.join(r['can_change']) or '-'}"
                         + (f"\n           setup: {r['setup']}" if not r["configured"] else "") for r in rows)

    T("connector.list", "Online services Pakman can connect to (GitHub, Microsoft 365/Outlook, Google, email, Home Assistant): state, permissions, how to set up",
      {}, _list, 0)
    T("connector.health", "Check that connected services really work right now (one real request each)", {"id?": "connector id (default all)"},
      wrap(lambda id="": "\n".join(f"{h['id']}: {h['state']} - {h['detail']}" for h in m.health(id))), 1)
    T("connector.setup", "Save the PUBLIC app/client ID a connector needs (Microsoft: client_id + optional tenant; Google: client_id). "
      "Secrets go in the vault, never here", {"id": "microsoft | google", "client_id": "the app's client ID", "tenant?": "Microsoft tenant (default common)"},
      wrap(lambda id, client_id, tenant="": m.get(id).setup(client_id=client_id, **({"tenant": tenant} if id.strip().lower() == "microsoft" else {}))), 2)
    T("connector.connect", "Sign in to Microsoft or Google (opens the provider's own sign-in page; Pakman never sees your password)",
      {"id": "microsoft | google"},
      wrap(lambda id: m.get(id).connect(open_url=app._open_page, notify=lambda t, msg: app.notifier.send(t, msg, "normal"))
           if hasattr(m.get(id), "connect") else f"{m.get(id).title} doesn't use a sign-in: {m.get(id).setup_help}"),
      lambda a: (2, f"sign in to {a.get('id', '?')} and store the tokens in the vault"))
    T("connector.disconnect", "Disconnect a service: revoke where the provider allows it and delete its stored credentials from the vault",
      {"id": "connector id"}, wrap(lambda id: m.disconnect(id)), lambda a: (2, f"delete the stored credentials for {a.get('id', '?')}"))
    T("connector.enable", "Turn a connector back on", {"id": "connector id"}, wrap(lambda id: m.set_enabled(id, True)), 1)
    T("connector.disable", "Turn a connector off: every call to it is refused until you enable it", {"id": "connector id"},
      wrap(lambda id: m.set_enabled(id, False)), 1)

    def grant_risk(a):
        try:
            s = m.get(a.get("id", "")).scope(a.get("scope", ""))
        except ConnectorError:
            return 1, "unknown connector/scope"
        return (3, f"let {a.get('id')} {s.description}") if s.write else (1, f"let {a.get('id')} {s.description}")

    T("connector.grant", "Give a connector one more permission (scope). Write permissions ask you first, and every write still asks again",
      {"id": "connector id", "scope": "scope name from connector.list"}, wrap(lambda id, scope: m.grant(id, scope)), grant_risk)
    T("connector.revoke", "Take a permission (scope) away from a connector, effective immediately", {"id": "connector id", "scope": "scope name"},
      wrap(lambda id, scope: m.revoke(id, scope)), 1)
    T("connector.history", "What connectors did recently (action, target, ok/failed)", {"id?": "connector id"},
      lambda id="": "\n".join(f"{time.strftime('%m-%d %H:%M', time.localtime(r['ts']))} {r['connector']:<9} {r['action']:<16} "
                              f"{'ok ' if r['ok'] else 'FAIL'} {r['target']} {r['detail']}" for r in m.history(id, 30)) or "no connector activity yet", 0)

    # ---- GitHub
    gh = m.connectors["github"]
    T("github.repos", "Your GitHub repositories (most recently pushed first)", {"n?": "how many"},
      wrap(lambda n=20: "\n".join(f"{r['repo']}{' (private)' if r['private'] else ''}  open issues: {r['issues']}  pushed {r['pushed']}"
                                  for r in m.run("github", "repos", "", lambda: gh.repos(int(n)))) or "no repositories visible to the token"), 1, untrusted=True)
    T("github.issues", "Issues in a GitHub repo", {"repo": "owner/name", "state?": "open | closed | all"},
      wrap(lambda repo, state="open": "\n".join(f"#{i['number']} {'[PR] ' if i['pr'] else ''}{i['title']} ({i['user']})"
                                                for i in m.run("github", "issues", repo, lambda: gh.issues(repo, state))) or "no issues"), 1, untrusted=True)
    T("github.prs", "Pull requests in a GitHub repo", {"repo": "owner/name", "state?": "open | closed | all"},
      wrap(lambda repo, state="open": "\n".join(f"#{p['number']} {'[draft] ' if p['draft'] else ''}{p['title']} ({p['user']}, {p['branch']})"
                                                for p in m.run("github", "prs", repo, lambda: gh.pulls(repo, state))) or "no pull requests"), 1, untrusted=True)
    T("github.ci", "GitHub Actions (CI) status of a repo: latest runs and whether they passed", {"repo": "owner/name", "branch?": "branch"},
      wrap(lambda repo, branch="": "\n".join(f"{r['name']}: {r['conclusion'] or r['status']} on {r['branch']} ({r['sha']}) {r['url']}"
                                             for r in m.run("github", "ci", repo, lambda: gh.runs(repo, 8, branch)[0])) or "no workflow runs"), 1, untrusted=True)
    T("github.issue_create", "Open a new GitHub issue (asks you first, shows the exact title and text)",
      {"repo": "owner/name", "title": "issue title", "body?": "issue text"},
      wrap(lambda repo, title, body="": m.run("github", "issue_create", f"{repo}: {title}", lambda: gh.create_issue(repo, title, body))),
      lambda a: (3, f"OPEN A GITHUB ISSUE in {a.get('repo', '?')}: '{short(a.get('title', ''), 80)}' - {short(a.get('body', ''), 200)}"))
    T("github.comment", "Comment on a GitHub issue or pull request (asks you first, shows the exact text)",
      {"repo": "owner/name", "number": "issue/PR number", "body": "comment text"},
      wrap(lambda repo, number, body: m.run("github", "comment", f"{repo}#{number}", lambda: gh.comment(repo, int(number), body))),
      lambda a: (3, f"POST A GITHUB COMMENT on {a.get('repo', '?')}#{a.get('number', '?')}: {short(a.get('body', ''), 240)}"))

    def _watch(repo, off=""):
        from .github import check_repo
        r = check_repo(repo)
        lst = [x for x in (app.cfg.get("events.github_repos", []) or []) if x != r]
        if not str(off).strip().lower() in ("1", "true", "yes", "on"):
            lst.append(r)
        app.cfg.set("events.github_repos", lst[:10])
        return (f"Watching {r}'s CI. Add a rule to be told, e.g. eventrule.add event=github.ci_failed action=notify text='{{repo}}: {{name}} failed'"
                if r in lst else f"Stopped watching {r}.")
    T("github.watch", "Watch (or stop watching) a repo's GitHub Actions for failed/passed builds (events github.ci_failed / github.ci_passed)",
      {"repo": "owner/name", "off?": "true to stop"}, wrap(_watch), 1)

    # ---- calendar writes (reads merge into calendar.today / calendar.upcoming)
    def _cal_find(query="", days=14):
        now = time.time()
        rows = []
        for cid in CAL_ORDER:
            if _ready(m, cid, "calendar.read"):
                for e in m.connectors[cid].events(now - 86400, now + float(days) * 86400):
                    if not query or query.lower() in e["summary"].lower():
                        rows.append((e["start"], f"[{cid}:{e['id']}] {time.strftime('%a %b %d %I:%M %p', time.localtime(e['start']))}  {e['summary']}"
                                                 + (f" ({e['attendees']} attendees)" if e.get("attendees") else "")))
        if not rows and not any(_ready(m, c, "calendar.read") for c in CAL_ORDER):
            raise ConnectorError("no Google or Microsoft calendar is connected (ICS calendars are read-only)", "needs_setup")
        return "\n".join(r for _, r in sorted(rows)[:40]) or "no matching events"
    T("calendar.find", "Find events (with their ids) in your connected Google/Outlook calendars", {"query?": "words in the title", "days?": "how far ahead"},
      wrap(_cal_find), 1, untrusted=True)

    def _create_risk(a):
        att = str(a.get("attendees", "")).strip()
        inv = f" and EMAIL INVITATIONS to {att}" if att else ""
        return 3, f"CREATE CALENDAR EVENT '{short(a.get('title', ''), 80)}' at {a.get('when', '?')} ({a.get('minutes', 60)} min){inv}"

    def _create(title, when, minutes=60, location="", attendees="", account=""):
        c = pick(m, CAL_ORDER, "calendar.write", account)
        s = _when(when)
        return m.run(c.id, "calendar.create", title, lambda: c.create_event(title, s, s + max(5, float(minutes)) * 60, location, attendees))
    T("calendar.create", "Add an event to your Google/Outlook calendar (asks you first; says so if invitations will be emailed)",
      {"title": "event title", "when": "e.g. 'tomorrow at 3pm'", "minutes?": "length (default 60)", "location?": "place", "attendees?": "emails to invite",
       "account?": "google | microsoft"}, wrap(_create), _create_risk)

    def _update(account, id, title="", when="", minutes="", location=""):
        c = pick(m, CAL_ORDER, "calendar.write", account)
        f = {"title": title, "location": location}
        if when:
            f["start"] = _when(when)
            f["end"] = f["start"] + float(minutes or 60) * 60
        return m.run(c.id, "calendar.update", id, lambda: c.update_event(id, f))
    T("calendar.update", "Change an event found with calendar.find (asks you first; attendees are notified of time changes)",
      {"account": "google | microsoft", "id": "event id from calendar.find", "title?": "new title", "when?": "new time", "minutes?": "new length",
       "location?": "new place"}, wrap(_update),
      lambda a: (3, f"CHANGE CALENDAR EVENT {short(a.get('id', ''), 30)} in {a.get('account', '?')}: "
                    + ", ".join(f"{k}={short(a[k], 60)}" for k in ("title", "when", "minutes", "location") if a.get(k)) + " (attendees may be notified)"))

    # ---- mail across accounts
    listed: dict[str, dict] = {}

    def _search(query="", account="", n=10, unread=""):
        unread_b = str(unread).strip().lower() in ("1", "true", "yes", "on") or not query
        targets = [pick(m, MAIL_ORDER, "mail.read", account)] if account else [m.connectors[c] for c in MAIL_ORDER if _ready(m, c, "mail.read")]
        if not targets:
            raise ConnectorError("no mail account is connected. connector.list shows how to set one up", "needs_setup")
        lines = []
        for c in targets:
            rows = m.run(c.id, "mail.search", short(query, 60), lambda c=c: c.mail_search(query, int(n), unread_b))
            for r in rows:
                listed[f"{c.id}:{r.get('id')}"] = r
            lines += [f"{c.title}:"] + (_fmt_mail(rows, c.id) or ["  nothing found"])
        while len(listed) > 300:
            listed.pop(next(iter(listed)))
        return "\n".join(lines)
    T("mail.search", "Search or list email in your connected accounts (Gmail, Outlook, IMAP). Read-only",
      {"query?": "words / sender (empty = unread inbox)", "account?": "google | microsoft | mail", "n?": "how many", "unread?": "true = unread only"},
      wrap(_search), 1, untrusted=True)

    def _send_risk(a):
        try:
            acct = pick(m, MAIL_ORDER, "mail.send", a.get("account", "")).title
        except ConnectorError:
            acct = a.get("account") or "your mail account"
        return 3, (f"SEND EMAIL from {acct} to {a.get('to', '?')} - subject '{short(a.get('subject', ''), 100)}' - "
                   f"text: \"{short(a.get('body', ''), 400)}\"")
    T("mail.send", "Send an email from a connected account. ALWAYS asks you first and shows the recipients and the exact text",
      {"to": "recipient address(es), comma separated", "subject": "subject", "body": "the text", "account?": "google | microsoft | mail"},
      wrap(lambda to, subject, body, account="": (lambda c: m.run(c.id, "mail.send", to, lambda: c.send(to, subject, body)))(pick(m, MAIL_ORDER, "mail.send", account))),
      _send_risk)

    def _trash_risk(a):
        k = f"{a.get('account', '')}:{a.get('id', '')}"
        r = listed.get(k)
        what = f"'{short(r.get('subject'), 80)}' from {short(r.get('from'), 50)}" if r else f"message {short(a.get('id', ''), 40)} (not in the last search)"
        return 3, f"MOVE EMAIL TO TRASH in {a.get('account', '?')}: {what}"

    def _trash(account, id):
        c = pick(m, ("google", "microsoft"), "mail.write", account)
        return m.run(c.id, "mail.trash", id, lambda: c.trash(id))
    T("mail.trash", "Move one email (from mail.search) to Trash / Deleted Items, where it can be recovered. Asks you first",
      {"account": "google | microsoft", "id": "message id from mail.search"}, wrap(_trash), _trash_risk)

    def _cdraft(to, subject, body, account=""):
        c = pick(m, ("google", "microsoft"), "mail.write", account)
        did = m.run(c.id, "mail.draft_save", to, lambda: c.create_draft(to, subject, body))
        return f"Saved as a draft in {c.title} (not sent). Draft id: {short(did, 40)}"
    T("mail.draft_cloud", "Save an email as a DRAFT in your Gmail/Outlook drafts folder (not sent)",
      {"to": "recipient(s)", "subject": "subject", "body": "text", "account?": "google | microsoft"}, wrap(_cdraft), 1)

    # ---- OneDrive
    ms = m.connectors["microsoft"]
    T("drive.list", "List a OneDrive folder", {"path?": "folder path (default the top)"},
      wrap(lambda path="": "\n".join(f"{'[folder] ' if i['folder'] else ''}{i['name']}" + ("" if i["folder"] else f"  {i['size']} bytes")
                                     for i in m.run("microsoft", "drive.list", path or "/", lambda: ms.drive_list(path))) or "empty folder"), 1, untrusted=True)
    T("drive.search", "Search your OneDrive files by name/content", {"query": "what to look for"},
      wrap(lambda query: "\n".join(f"{i['where']}/{i['name']}" for i in m.run("microsoft", "drive.search", query, lambda: ms.drive_search(query)))
           or "nothing found"), 1, untrusted=True)
    T("drive.upload", "Upload a file (up to 4 MB) to OneDrive. Never overwrites; asks you first",
      {"path": "local file", "remote?": "OneDrive path (default: same name at the top)"},
      wrap(lambda path, remote="": m.run("microsoft", "drive.upload", path, lambda: ms.drive_upload(path, remote))),
      lambda a: (3, f"UPLOAD {short(a.get('path', ''), 100)} to your OneDrive as {a.get('remote') or '(same name)'}"))

    # ---- Home Assistant connector bits
    home = m.connectors["home"]
    T("home.health", "Check the Home Assistant connection (URL, token, version)", {}, wrap(lambda: m.health("home")[0]["detail"]), 0)
    T("home.scope", "Limit which smart-home devices Pakman may control: allow patterns (e.g. light.*) and block patterns",
      {"allow?": "comma-separated entity patterns, or 'all'", "block?": "comma-separated patterns, or 'none'"},
      wrap(lambda allow="", block="": home.set_scope(allow, block)), 2)

    ctl = app.registry.get("home.control")                       # the existing tool: add the connector permission check + history
    if ctl is not None and not getattr(ctl.fn, "_scoped", False):
        inner = ctl.fn

        def scoped(device, action, data=""):
            try:
                scope_for_home(m, device)
            except ConnectorError as e:
                m.record("home", action, device, False, str(e))
                raise RuntimeError(str(e)) from None
            return m.run("home", short(str(action), 40), device, lambda: inner(device, action, data))
        scoped._scoped = True
        ctl.fn = scoped


def scope_for_home(m: ConnectorManager, device: str) -> None:
    """Called before home.control: the connector must be enabled and hold the right scope."""
    from ..homeassistant import SENSITIVE_DOMAINS
    import re
    if "home" not in m.connectors:
        return
    if not m.enabled("home"):
        raise ConnectorError("the smart-home connector is disabled (connector.enable home)", "denied")
    d = re.match(r"^([a-z_]+)\.", (device or "").strip().lower())
    m.require("home", "devices.control")
    if d and d.group(1) in SENSITIVE_DOMAINS and not (m.cfg.get("home.allow_sensitive", False) or "devices.security" in m.granted("home")):
        raise ConnectorError("locks, garage doors and alarms need the devices.security permission (connector.grant home devices.security)", "denied")


__all__ = ["build", "register", "pick", "calendar_events", "scope_for_home"]
