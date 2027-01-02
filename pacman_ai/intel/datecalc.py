"""'How long until Christmas?', 'how many days until March 3', 'what day is July 4 2027' - calendar arithmetic on this PC
(no internet). Holidays with moving dates (Easter, US Thanksgiving, Mother's/Father's Day) are computed for the year."""
from __future__ import annotations

import datetime as dt
import re

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9


def _easter(y: int) -> dt.date:                     # anonymous Gregorian computus
    a, b, c = y % 19, y // 100, y % 100
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month, day = divmod(h + l_ - 7 * m + 114, 31)
    return dt.date(y, month, day + 1)


def _nth_weekday(y: int, month: int, weekday: int, n: int) -> dt.date:
    d = dt.date(y, month, 1)
    d += dt.timedelta(days=(weekday - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


HOLIDAYS = {
    "christmas": lambda y: dt.date(y, 12, 25), "christmas day": lambda y: dt.date(y, 12, 25),
    "christmas eve": lambda y: dt.date(y, 12, 24), "new year": lambda y: dt.date(y, 1, 1), "new years": lambda y: dt.date(y, 1, 1),
    "new year's": lambda y: dt.date(y, 1, 1), "new year's day": lambda y: dt.date(y, 1, 1), "new years day": lambda y: dt.date(y, 1, 1),
    "new year's eve": lambda y: dt.date(y, 12, 31), "new years eve": lambda y: dt.date(y, 12, 31),
    "halloween": lambda y: dt.date(y, 10, 31), "valentine's day": lambda y: dt.date(y, 2, 14), "valentines day": lambda y: dt.date(y, 2, 14),
    "valentines": lambda y: dt.date(y, 2, 14), "st patrick's day": lambda y: dt.date(y, 3, 17), "st patricks day": lambda y: dt.date(y, 3, 17),
    "independence day": lambda y: dt.date(y, 7, 4), "the fourth of july": lambda y: dt.date(y, 7, 4), "fourth of july": lambda y: dt.date(y, 7, 4),
    "4th of july": lambda y: dt.date(y, 7, 4), "easter": _easter, "thanksgiving": lambda y: _nth_weekday(y, 11, 3, 4),
    "mother's day": lambda y: _nth_weekday(y, 5, 6, 2), "mothers day": lambda y: _nth_weekday(y, 5, 6, 2),
    "father's day": lambda y: _nth_weekday(y, 6, 6, 3), "fathers day": lambda y: _nth_weekday(y, 6, 6, 3),
    "labor day": lambda y: _nth_weekday(y, 9, 0, 1), "boxing day": lambda y: dt.date(y, 12, 26),
}


def parse_day(text: str, today: dt.date) -> tuple[dt.date, str]:
    """(date, how it was read). The next occurrence for a date without a year."""
    t = re.sub(r"\s+", " ", str(text or "").strip().lower().strip("?.! ")).removeprefix("the ")
    t = re.sub(r"^(?:next|this) ", "", t)
    if t in ("tomorrow",):
        return today + dt.timedelta(days=1), "tomorrow"
    if t in ("today", "tonight"):
        return today, "today"
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    wd = t.removesuffix("s") if t.removesuffix("s") in days else t[:3] if t[:3] in [d[:3] for d in days] and len(t) <= 4 else t
    for i, d in enumerate(days):
        if wd in (d, d[:3]):
            ahead = (i - today.weekday()) % 7 or 7                  # 'friday' on a Friday means next Friday
            return today + dt.timedelta(days=ahead), d.title()
    if t in HOLIDAYS:
        d = HOLIDAYS[t](today.year)
        if d < today:
            d = HOLIDAYS[t](today.year + 1)
        return d, " ".join(w if w in ("of", "the", "day's") else (w[0].upper() + w[1:]) for w in t.split())
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), "that date"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)            # US style month/day
    if m:
        y = int(m.group(3)) if m.group(3) else None
        y = y + 2000 if y is not None and y < 100 else y
        return _with_year(int(m.group(1)), int(m.group(2)), y, today), "that date (month/day)"
    m = re.fullmatch(r"([a-z]+)\.? (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?", t) or None
    if m and m.group(1) in MONTHS:
        return _with_year(MONTHS[m.group(1)], int(m.group(2)), int(m.group(3)) if m.group(3) else None, today), "that date"
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)? (?:of )?([a-z]+)\.?(?:,? (\d{4}))?", t)
    if m and m.group(2) in MONTHS:
        return _with_year(MONTHS[m.group(2)], int(m.group(1)), int(m.group(3)) if m.group(3) else None, today), "that date"
    raise ValueError(f"I can't read '{text}' as a date - try 'March 3', '3/15/2027' or a holiday like Christmas")


def _with_year(month: int, day: int, year: int | None, today: dt.date) -> dt.date:
    if year is not None:
        return dt.date(year, month, day)
    d = dt.date(today.year, month, day)
    return d if d >= today else dt.date(today.year + 1, month, day)


def until(text: str, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    d, how = parse_day(text, today)
    n = (d - today).days
    when = d.strftime("%A, %B %d, %Y").replace(" 0", " ")
    if how.startswith("that date"):
        how = d.strftime("%B %d").replace(" 0", " ")
    if n == 0:
        return f"{how} is today ({when})."
    if n < 0:
        return f"{how} was {-n} day{'s' if n != -1 else ''} ago ({when})."
    weeks, days = divmod(n, 7)
    extra = f" - that's {weeks} week{'s' if weeks != 1 else ''}" + (f" and {days} day{'s' if days != 1 else ''}" if days else "") if n >= 14 else ""
    return f"{n} day{'s' if n != 1 else ''} until {how} ({when}){extra}."


def weekday_of(text: str, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    d, _how = parse_day(text, today)
    return f"{d.strftime('%B %d, %Y').replace(' 0', ' ')} is a {d.strftime('%A')}."
