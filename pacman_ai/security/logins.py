"""Saved website logins (Pakman's password manager), kept INSIDE the encrypted Vault (ext/vault.py: scrypt + Fernet, your
master password): one vault entry per login, named 'login:<site>|<username>', whose value is the password. Nothing about a
login is written anywhere else, and the password is never returned to the AI model, a chat, the log or the phone.

How passwords get in: typed on the Vault page, or made by Pakman ('make a strong password for github.com') - never typed in
chat, because chat text goes to the AI model. How they get used: web.login types a saved password ONLY after checking the
address bar of the browser in front shows that same site (a look-alike phishing page gets nothing). Copying one puts it on
the clipboard and clears it 30 seconds later."""
from __future__ import annotations

import re
import secrets
import string
import threading
import time
import urllib.parse

PREFIX = "login:"


def site_of(text: str) -> str:
    """'https://www.GitHub.com/login' -> 'github.com'. Raises on anything that isn't a site name."""
    t = str(text or "").strip().lower()
    if not t:
        raise ValueError("say which website")
    host = urllib.parse.urlparse(t if "://" in t else "https://" + t).hostname or ""
    host = re.sub(r"^www\d?\.", "", host.rstrip("."))
    if not re.fullmatch(r"(?=.{1,253}$)[a-z0-9-]+(?:\.[a-z0-9-]+)+", host):
        raise ValueError(f"'{text}' isn't a website name like github.com")
    return host


def _name(site: str, username: str) -> str:
    u = str(username or "").strip()
    if not u or "|" in u or len(u) > 200:
        raise ValueError("give the username or email for that site (no '|')")
    return f"{PREFIX}{site_of(site)}|{u}"


def matches(saved_site: str, host: str) -> bool:
    """True if a page on `host` is that saved site: the same domain or one of its subdomains (accounts.google.com counts
    for google.com; google.com.evil.example does not)."""
    h = re.sub(r"^www\d?\.", "", str(host or "").lower().rstrip("."))
    return h == saved_site or h.endswith("." + saved_site)


def listing(vault) -> list[dict]:
    if vault.locked:
        return []
    out = []
    for n in vault.names():
        if n.startswith(PREFIX) and "|" in n:
            site, user = n[len(PREFIX):].split("|", 1)
            entry = (vault._data or {}).get(n) or {}
            out.append({"site": site, "username": user, "updated": entry.get("updated")})
    return sorted(out, key=lambda x: (x["site"], x["username"].lower()))


def for_host(vault, host: str) -> list[dict]:
    return [x for x in listing(vault) if matches(x["site"], host)]


def save(vault, site: str, username: str, password: str) -> str:
    if vault.locked:
        raise ValueError("unlock the Vault first (Vault page)")
    if not password:
        raise ValueError("the password is empty")
    name = _name(site, username)
    existed = vault.get(name) is not None
    vault.set(name, password)
    weak = strength(password)
    return (f"{'Updated' if existed else 'Saved'} the login for {username} on {site_of(site)} in your encrypted Vault."
            + (f" Note: {weak}" if weak else ""))


def delete(vault, site: str, username: str) -> bool:
    return vault.delete(_name(site, username))


def password_for(vault, site: str, username: str) -> str | None:
    """Only for typing into a checked page or copying for you - never for a reply."""
    return vault.get(_name(site, username))


def import_csv(vault, text: str) -> dict:
    """Import logins from a browser's password export (Edge/Chrome/Brave/Firefox CSV: name,url,username,password; Firefox
    uses 'url,username,password,...'). Existing logins are kept unless the password differs, then updated. Returns counts
    only - never a password. Rows without a website, username or password are skipped."""
    import csv
    import io
    if vault.locked:
        raise ValueError("unlock the Vault first (Vault page)")
    if len(text or "") > 5_000_000:
        raise ValueError("that file is too big to be a password export")
    rows = list(csv.DictReader(io.StringIO((text or "").lstrip("\ufeff"))))
    if not rows or not {"url", "username", "password"} <= {str(k).strip().lower() for k in rows[0].keys() if k}:
        raise ValueError("that isn't a browser password export (it needs url, username and password columns)")
    added = updated = same = skipped = 0
    batch: dict[str, str] = {}
    for r in rows:
        r = {str(k).strip().lower(): (v or "") for k, v in r.items() if k}
        try:
            site, user, pw = site_of(r.get("url", "")), r.get("username", "").strip(), r.get("password", "")
            name = _name(site, user)
        except ValueError:
            skipped += 1
            continue
        if not pw:
            skipped += 1
            continue
        old = batch.get(name, vault.get(name))
        if old == pw:
            same += 1
            continue
        if name not in batch:
            added, updated = (added + 1, updated) if old is None else (added, updated + 1)
        batch[name] = pw
    if batch:
        (vault.set_many(batch) if hasattr(vault, "set_many") else [vault.set(k, v) for k, v in batch.items()])
    return {"added": added, "updated": updated, "unchanged": same, "skipped": skipped}


def generate(length: int = 20) -> str:
    """A strong random password: letters, digits and symbols, at least one of each (secrets module)."""
    length = max(12, min(int(length), 64))
    symbols = "!@#$%^&*-_=+?"
    alphabet = string.ascii_letters + string.digits + symbols
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw)
                and any(c in symbols for c in pw)):
            return pw


def strength(pw: str) -> str:
    """'' when fine, else a plain warning (never the password)."""
    if len(pw) < 10:
        return "that password is short (under 10 characters); 'make a strong password for <site>' can replace it."
    kinds = sum(bool(re.search(p, pw)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if kinds < 3 and len(pw) < 16:
        return "that password only uses one or two kinds of character; a longer or more varied one is safer."
    return ""


_clear_timer: threading.Timer | None = None


def copy_for_a_moment(text: str, seconds: float = 30.0, clip_set=None, clip_get=None) -> None:
    """Put a password on the clipboard and wipe it after `seconds` - only if it's still the clipboard's content then."""
    global _clear_timer
    from ..computer import clipboard
    if clip_set is None:
        from ..winapp import desktop_win

        def put(t):                                                  # Windows: kept out of Win+V history and cloud sync
            if not t:
                return desktop_win.clipboard_clear()
            try:
                return desktop_win.clipboard_set_private(t)
            except RuntimeError:
                desktop_win.clipboard_clear()
                raise
    else:
        put = clip_set
    get = clip_get or clipboard.get
    put(text)
    if _clear_timer is not None:
        _clear_timer.cancel()

    def wipe():
        try:
            if get() == text:
                put("")
        except Exception:  # noqa: BLE001
            pass
    _clear_timer = threading.Timer(seconds, wipe)
    _clear_timer.daemon = True
    _clear_timer.start()


def address_bar_host(hwnd: int, elements=None) -> str:
    """The site in the address bar of a browser window (Edge/Chrome/Brave/Opera/Vivaldi/Firefox), read through UI
    Automation - '' when it can't be read. Used to refuse typing a password into any other site."""
    from ..winapp import uia
    try:
        els = (elements or uia.elements)(hwnd, 400).get("elements", [])
    except Exception:  # noqa: BLE001
        return ""
    for e in els:
        if _is_address_bar(e):
            v = str(e.get("value") or "").strip()
            if v:
                try:
                    return site_of(v if "://" in v else "https://" + v)
                except ValueError:
                    return ""
    return ""


def _is_address_bar(e: dict) -> bool:
    name = str(e.get("name") or "").lower()
    return e.get("type") in ("Edit", "ComboBox") and ("address" in name or "search or enter" in name or "url" in name)


def page_fields(hwnd: int, elements=None) -> list[dict] | None:
    """The window's controls through UI Automation (each with focused/password flags; password VALUES are never read),
    or None when they can't be read."""
    from ..winapp import uia
    try:
        return (elements or uia.elements)(hwnd, 400).get("elements", [])
    except Exception:  # noqa: BLE001
        return None


def _focused(els):
    return next((e for e in els or [] if e.get("focused")), None)


def fill(hwnd: int, site: str, username: str, password: str, submit: bool = True, *, type_text=None, press_key=None,
         is_browser=None, foreground=None, read_host=None, read_fields=None, wait_seconds: float = 10.0) -> tuple[bool, str]:
    """Type a saved login into the browser window `hwnd`, only if: it is in front and is a browser; its address bar shows
    `site`; the cursor is in a page field (not the address bar); and the password goes into a focused PASSWORD box on that
    same site (checked again just before). Handles one-page forms (username, Tab, password) and two-step sign-ins
    (username, Enter, wait for the password page). Returns (typed, message); the message never contains the password."""
    from ..computer import apps
    from ..core.observe import foreground_hwnd
    type_text, press_key = type_text or apps.type_text, press_key or apps.press_key
    is_browser, foreground = is_browser or apps.foreground_is_browser, foreground or foreground_hwnd
    read_host, read_fields = read_host or address_bar_host, read_fields or page_fields
    ok, proc = is_browser()
    if not ok:                                             # never type a password into whatever happens to be in front
        return False, (f"The window in front is {proc}, not a web browser, so I didn't type anything. "
                       "Click the page's username box and ask me again.")
    end, shown = time.time() + wait_seconds, ""
    while True:
        shown = read_host(hwnd)
        if (shown and matches(site, shown)) or time.time() >= end:
            break
        time.sleep(0.5)
    if not shown:
        return False, (f"I couldn't read the browser's address bar, so I can't confirm the page is really {site} - I didn't "
                       "type anything. Sign in yourself this time, or use Edge/Chrome and ask again.")
    if not matches(site, shown):
        return False, (f"The page in front is {shown}, not {site}, so I didn't type your password. "
                       "If you expected that, check the link: look-alike sites steal passwords.")
    els = read_fields(hwnd)
    f = _focused(els)
    if f is None or _is_address_bar(f) or f.get("password") or f.get("type") not in ("Edit", "ComboBox"):
        return False, (f"The page is {shown}, but the cursor isn't in its username box, so I didn't type anything. "
                       "Click the username box and ask me again.")
    one_page = any(e.get("password") for e in els)
    type_text(username)
    press_key("Tab" if one_page else "Return")             # two-step sign-in: send the username, wait for the password page
    end, f = time.time() + (2 if one_page else wait_seconds), None
    while True:
        f = _focused(read_fields(hwnd))
        if (f and f.get("password")) or time.time() >= end:
            break
        time.sleep(0.5)
    if not f or not f.get("password"):
        return False, (f"I typed the username on {shown}, but no password box got the cursor after it, so I didn't type the "
                       "password. Click the password box and ask me again.")
    ok, proc = is_browser()
    if not ok or foreground() != hwnd:
        return False, f"The window in front changed to {proc} after the username, so I didn't type the password."
    again = read_host(hwnd)
    if not again or not matches(site, again):
        return False, f"The page changed to {again or 'something I could not read'} after the username, so I didn't type the password."
    type_text(password)
    if submit:
        press_key("Return")
    return True, (f"Typed the login for {username} on {site} (checked: the address bar showed {again}, and the password went "
                  "into a password box)" + (" and pressed Enter" if submit else "") + ". The password was not shown anywhere.")
