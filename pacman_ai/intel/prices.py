"""Live prices without any account or key: "what's bitcoin at", "how's tesla stock doing", "price of ethereum in cad".

Crypto: CoinGecko's free public API. Stocks: Yahoo Finance's public chart endpoint. Both are read-only lookups; what you
ask about (a coin or ticker name) is the only thing sent. If a service doesn't answer, Pakman says so instead of guessing."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Pakman/4.2"
COINS = {"bitcoin": "bitcoin", "btc": "bitcoin", "ethereum": "ethereum", "eth": "ethereum", "ether": "ethereum", "solana": "solana",
         "sol": "solana", "dogecoin": "dogecoin", "doge": "dogecoin", "xrp": "ripple", "ripple": "ripple", "cardano": "cardano",
         "ada": "cardano", "litecoin": "litecoin", "ltc": "litecoin", "bnb": "binancecoin", "tether": "tether", "usdt": "tether",
         "shiba": "shiba-inu", "shib": "shiba-inu", "polkadot": "polkadot", "avalanche": "avalanche-2", "chainlink": "chainlink"}
TICKERS = {"apple": "AAPL", "tesla": "TSLA", "microsoft": "MSFT", "nvidia": "NVDA", "amazon": "AMZN", "google": "GOOGL",
           "alphabet": "GOOGL", "meta": "META", "facebook": "META", "netflix": "NFLX", "amd": "AMD", "intel": "INTC",
           "gamestop": "GME", "spotify": "SPOT", "disney": "DIS", "nike": "NKE", "coca cola": "KO", "walmart": "WMT",
           "s&p 500": "^GSPC", "s&p": "^GSPC", "dow": "^DJI", "dow jones": "^DJI", "nasdaq": "^IXIC", "tsx": "^GSPTSE",
           "shopify": "SHOP", "roblox": "RBLX", "uber": "UBER", "palantir": "PLTR", "boeing": "BA"}
CURRENCIES = ("usd", "cad", "eur", "gbp", "aud", "jpy", "inr")


def _get(url: str, opener, timeout: float = 10) -> dict:
    with opener(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=timeout) as r:
        return json.loads(r.read(500_000).decode("utf-8", "replace"))


def money(v: float, cur: str) -> str:
    sym = {"usd": "$", "cad": "C$", "eur": "€", "gbp": "£", "aud": "A$", "jpy": "¥", "inr": "₹"}.get(cur.lower(), "")
    if v >= 100:
        s = f"{v:,.0f}" if v >= 10000 else f"{v:,.2f}"
    elif v >= 1:
        s = f"{v:,.2f}"
    else:
        s = f"{v:.6f}".rstrip("0")
    return f"{sym}{s}" + ("" if sym else f" {cur.upper()}")


def price(what: str, currency: str = "", opener=urllib.request.urlopen) -> str:
    q = re.sub(r"[^a-z0-9&^ .-]", " ", str(what or "").lower()).strip()
    q = re.sub(r"\b(?:the|price|of|stock|stocks|shares?|coin|crypto|currently|right now|today|at|worth|value)\b", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    cur = (currency or "").lower().strip() or "usd"
    m = re.search(r"\b(?:in )?(" + "|".join(CURRENCIES) + r")\b", q)
    if m:
        cur, q = m.group(1), (q[:m.start()] + q[m.end():]).replace(" in ", " ").strip()
    if not q:
        raise ValueError("say which coin or stock")
    coin = COINS.get(q) or COINS.get(q.split()[0])
    if coin:
        try:
            d = _get("https://api.coingecko.com/api/v3/simple/price?" + urllib.parse.urlencode(
                {"ids": coin, "vs_currencies": cur, "include_24hr_change": "true"}), opener)[coin]
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"the crypto price service didn't answer ({type(e).__name__})") from None
        v, ch = float(d[cur]), d.get(f"{cur}_24h_change")
        trend = "" if ch is None else f", {'up' if ch >= 0 else 'down'} {abs(float(ch)):.1f}% in the last 24 hours"
        return f"{coin.replace('-', ' ').title()} is at {money(v, cur)}{trend}."
    sym = TICKERS.get(q) or (q.upper() if re.fullmatch(r"\^?[a-z.]{1,6}", q) else None)
    if not sym:
        raise ValueError(f"I don't know the ticker for {what!r} - say its symbol, like AAPL")
    try:
        d = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1d&interval=1d", opener)
        meta = d["chart"]["result"][0]["meta"]
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"the stock price service didn't answer for {sym} ({type(e).__name__})") from None
    v = float(meta["regularMarketPrice"])
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    cur2 = str(meta.get("currency") or "USD").lower()
    name = str(meta.get("shortName") or meta.get("longName") or sym)
    trend = ""
    if prev:
        ch = (v - float(prev)) / float(prev) * 100
        trend = f", {'up' if ch >= 0 else 'down'} {abs(ch):.1f}% today"
    label = sym if name.upper() == sym.upper() else f"{name} ({sym})"
    return f"{label} is at {money(v, cur2)}{trend}."
