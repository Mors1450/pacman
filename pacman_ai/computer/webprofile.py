"""Read web pages with YOUR logged-in session (school portals, dashboards...) without Pakman ever seeing your password.

`pacman-ai login school https://your.school.site` opens a real browser window with a private Pakman profile; you sign in
yourself and press Enter. The cookies stay in %APPDATA%\\PacMan\\profiles\\<name> (private to your Windows account). Afterwards Pakman can read
pages from that profile in the background. Needs:  pip install --user playwright && playwright install chromium
"""
from __future__ import annotations

import re

from .. import paths
from . import web


def profile_dir(name: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name or ""):
        raise ValueError("profile name must be letters, digits, - or _")
    d = paths.sub("profiles") / name
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    return d


def _playwright():
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright
    except ImportError:
        raise RuntimeError("playwright isn't installed: pip install --user --break-system-packages playwright && playwright install chromium")


def has_profile(name: str) -> bool:
    d = paths.sub("profiles") / name
    return d.is_dir() and any(d.iterdir())


def login(url: str, profile: str = "school", wait=input, allow_private: bool = False) -> str:
    web.check_url(url, allow_private=allow_private)
    sp = _playwright()
    with sp() as p:
        ctx = p.chromium.launch_persistent_context(str(profile_dir(profile)), headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url)
        wait("  Sign in in the browser window, then press Enter here to save the session... ")
        ctx.close()
    return f"session saved in profile '{profile}'"


def read(url: str, profile: str = "school", max_chars: int = 8000, allow_private: bool = False, timeout: int = 25) -> str:
    web.check_url(url, allow_private=allow_private)
    if not has_profile(profile):
        raise RuntimeError(f"no saved login for '{profile}'. Run:  pacman-ai login {profile} {url}")
    sp = _playwright()
    with sp() as p:
        ctx = p.chromium.launch_persistent_context(str(profile_dir(profile)), headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(url, timeout=timeout * 1000, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            title, text = page.title(), page.inner_text("body")
            final = page.url
        finally:
            ctx.close()
    if re.search(r"/(login|signin|sign-in|sso|auth)\b", final, re.I) and not re.search(r"/(login|signin|sign-in|sso|auth)\b", url, re.I):
        return f"The page redirected to a login screen ({final}) - your saved session may have expired. Run: pacman-ai login {profile} {url}"
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return f"# {title}\n{text[:max_chars]}" + ("\n...[truncated]" if len(text) > max_chars else "")
