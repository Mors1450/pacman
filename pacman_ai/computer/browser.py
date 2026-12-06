"""Browser control: open pages in your real browser, read pages as clean text, search the web."""
from __future__ import annotations

import os
import shutil
import subprocess
import webbrowser

from . import web
from .apps import _gui_env


def open_url(url: str) -> str:
    web.check_url(url, allow_private=True)         # opening localhost in your own browser is fine
    if os.name == "nt":
        os.startfile(url)                           # noqa: S606 - the default browser
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, env=_gui_env())
    elif not webbrowser.open(url):
        raise RuntimeError("no browser could be launched (is a desktop session running?)")
    return f"opened {url} in your browser"


def read_page(url: str, max_chars: int = 8000) -> str:
    final, status, _, raw = web.fetch(url)
    title, text, meta = web.html_to_text(raw)
    head = f"{title or final}\n{final} (HTTP {status})"
    if meta.get("author"):
        head += f"\nauthor: {meta['author']}"
    if meta.get("article:published_time"):
        head += f"\npublished: {meta['article:published_time']}"
    body = text if len(text) <= max_chars else text[:max_chars] + f"\n...[{len(text) - max_chars} more chars]"
    return f"{head}\n\n{body}"


def web_search(query: str, cfg, vault=None, n: int = 8) -> str:
    results = web.search(query, cfg, vault, n)
    if not results:
        why = "; ".join(web.last_search_report) or "no engine answered"
        return f"No web results for '{query}' - every search engine failed or returned nothing ({why}). Don't repeat this search; tell the user."
    return "\n\n".join(f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}" for i, r in enumerate(results, 1))
