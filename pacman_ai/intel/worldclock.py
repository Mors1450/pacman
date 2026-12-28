"""World clock: "what time is it in Tokyo?" - from the tz database (zoneinfo; Windows gets it from the bundled tzdata
package), so daylight-saving changes are right. No network. Places are a fixed list of cities and single-zone countries,
plus any IANA name ('Europe/Lisbon'); a country with several zones (USA, Canada, Australia, Brazil, Russia...) asks
which city instead of guessing."""
from __future__ import annotations

import datetime as _dt
import re

CITIES = {
    "london": "Europe/London", "uk": "Europe/London", "england": "Europe/London", "britain": "Europe/London",
    "scotland": "Europe/London", "wales": "Europe/London", "united kingdom": "Europe/London", "manchester": "Europe/London",
    "dublin": "Europe/Dublin", "ireland": "Europe/Dublin", "lisbon": "Europe/Lisbon", "portugal": "Europe/Lisbon",
    "paris": "Europe/Paris", "france": "Europe/Paris", "berlin": "Europe/Berlin", "germany": "Europe/Berlin",
    "munich": "Europe/Berlin", "madrid": "Europe/Madrid", "spain": "Europe/Madrid", "barcelona": "Europe/Madrid",
    "rome": "Europe/Rome", "italy": "Europe/Rome", "milan": "Europe/Rome", "amsterdam": "Europe/Amsterdam",
    "netherlands": "Europe/Amsterdam", "brussels": "Europe/Brussels", "belgium": "Europe/Brussels",
    "zurich": "Europe/Zurich", "geneva": "Europe/Zurich", "switzerland": "Europe/Zurich", "vienna": "Europe/Vienna",
    "austria": "Europe/Vienna", "prague": "Europe/Prague", "warsaw": "Europe/Warsaw", "poland": "Europe/Warsaw",
    "stockholm": "Europe/Stockholm", "sweden": "Europe/Stockholm", "oslo": "Europe/Oslo", "norway": "Europe/Oslo",
    "copenhagen": "Europe/Copenhagen", "denmark": "Europe/Copenhagen", "helsinki": "Europe/Helsinki",
    "finland": "Europe/Helsinki", "athens": "Europe/Athens", "greece": "Europe/Athens", "istanbul": "Europe/Istanbul",
    "turkey": "Europe/Istanbul", "kyiv": "Europe/Kyiv", "kiev": "Europe/Kyiv", "ukraine": "Europe/Kyiv",
    "moscow": "Europe/Moscow", "bucharest": "Europe/Bucharest", "romania": "Europe/Bucharest",
    "budapest": "Europe/Budapest", "hungary": "Europe/Budapest", "reykjavik": "Atlantic/Reykjavik", "iceland": "Atlantic/Reykjavik",
    "new york": "America/New_York", "nyc": "America/New_York", "boston": "America/New_York", "miami": "America/New_York",
    "atlanta": "America/New_York", "washington dc": "America/New_York", "washington d.c.": "America/New_York",
    "philadelphia": "America/New_York", "toronto": "America/Toronto", "montreal": "America/Toronto", "ottawa": "America/Toronto",
    "chicago": "America/Chicago", "houston": "America/Chicago", "dallas": "America/Chicago", "austin": "America/Chicago",
    "new orleans": "America/Chicago", "mexico city": "America/Mexico_City", "denver": "America/Denver",
    "phoenix": "America/Phoenix", "salt lake city": "America/Denver", "los angeles": "America/Los_Angeles", "la": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles", "seattle": "America/Los_Angeles", "las vegas": "America/Los_Angeles",
    "vancouver": "America/Vancouver", "anchorage": "America/Anchorage", "honolulu": "Pacific/Honolulu", "hawaii": "Pacific/Honolulu",
    "sao paulo": "America/Sao_Paulo", "são paulo": "America/Sao_Paulo", "rio": "America/Sao_Paulo", "rio de janeiro": "America/Sao_Paulo",
    "buenos aires": "America/Argentina/Buenos_Aires", "argentina": "America/Argentina/Buenos_Aires", "santiago": "America/Santiago",
    "chile": "America/Santiago", "lima": "America/Lima", "peru": "America/Lima", "bogota": "America/Bogota", "colombia": "America/Bogota",
    "caracas": "America/Caracas", "havana": "America/Havana", "jamaica": "America/Jamaica",
    "tokyo": "Asia/Tokyo", "japan": "Asia/Tokyo", "osaka": "Asia/Tokyo", "seoul": "Asia/Seoul", "korea": "Asia/Seoul",
    "south korea": "Asia/Seoul", "beijing": "Asia/Shanghai", "shanghai": "Asia/Shanghai", "china": "Asia/Shanghai",
    "hong kong": "Asia/Hong_Kong", "taipei": "Asia/Taipei", "taiwan": "Asia/Taipei", "singapore": "Asia/Singapore",
    "kuala lumpur": "Asia/Kuala_Lumpur", "malaysia": "Asia/Kuala_Lumpur", "bangkok": "Asia/Bangkok", "thailand": "Asia/Bangkok",
    "jakarta": "Asia/Jakarta", "manila": "Asia/Manila", "philippines": "Asia/Manila", "hanoi": "Asia/Ho_Chi_Minh",
    "vietnam": "Asia/Ho_Chi_Minh", "ho chi minh city": "Asia/Ho_Chi_Minh", "delhi": "Asia/Kolkata", "new delhi": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata", "bangalore": "Asia/Kolkata", "india": "Asia/Kolkata", "kolkata": "Asia/Kolkata",
    "karachi": "Asia/Karachi", "lahore": "Asia/Karachi", "pakistan": "Asia/Karachi", "dhaka": "Asia/Dhaka", "bangladesh": "Asia/Dhaka",
    "kathmandu": "Asia/Kathmandu", "nepal": "Asia/Kathmandu", "colombo": "Asia/Colombo", "sri lanka": "Asia/Colombo",
    "dubai": "Asia/Dubai", "abu dhabi": "Asia/Dubai", "uae": "Asia/Dubai", "riyadh": "Asia/Riyadh", "saudi arabia": "Asia/Riyadh",
    "doha": "Asia/Qatar", "qatar": "Asia/Qatar", "tehran": "Asia/Tehran", "iran": "Asia/Tehran", "jerusalem": "Asia/Jerusalem",
    "tel aviv": "Asia/Jerusalem", "israel": "Asia/Jerusalem", "baghdad": "Asia/Baghdad", "iraq": "Asia/Baghdad",
    "cairo": "Africa/Cairo", "egypt": "Africa/Cairo", "lagos": "Africa/Lagos", "nigeria": "Africa/Lagos", "nairobi": "Africa/Nairobi",
    "kenya": "Africa/Nairobi", "johannesburg": "Africa/Johannesburg", "cape town": "Africa/Johannesburg",
    "south africa": "Africa/Johannesburg", "casablanca": "Africa/Casablanca", "morocco": "Africa/Casablanca", "accra": "Africa/Accra",
    "ghana": "Africa/Accra", "addis ababa": "Africa/Addis_Ababa", "ethiopia": "Africa/Addis_Ababa",
    "sydney": "Australia/Sydney", "melbourne": "Australia/Melbourne", "brisbane": "Australia/Brisbane", "perth": "Australia/Perth",
    "adelaide": "Australia/Adelaide", "auckland": "Pacific/Auckland", "wellington": "Pacific/Auckland", "new zealand": "Pacific/Auckland",
    "fiji": "Pacific/Fiji", "utc": "UTC", "gmt": "UTC",
}
MANY_ZONES = {"usa": "New York, Chicago, Denver, Los Angeles", "us": "New York, Chicago, Denver, Los Angeles",
              "america": "New York, Chicago, Denver, Los Angeles", "united states": "New York, Chicago, Denver, Los Angeles",
              "canada": "Toronto, Vancouver", "australia": "Sydney, Brisbane, Perth", "brazil": "São Paulo",
              "russia": "Moscow", "mexico": "Mexico City", "indonesia": "Jakarta"}


def zone_for(place: str) -> str:
    """IANA zone for a place; raises ValueError (with what to say instead) when it's unknown or ambiguous."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    raw = str(place or "").strip()
    key = re.sub(r"\s+", " ", raw.lower().strip(" ?.!,")).removeprefix("the ")
    if key in MANY_ZONES:
        raise ValueError(f"{raw} has several time zones - say a city, e.g. {MANY_ZONES[key]}.")
    if key in CITIES:
        return CITIES[key]
    if "/" in raw:
        try:
            ZoneInfo(raw.strip())
            return raw.strip()
        except (ZoneInfoNotFoundError, ValueError):
            pass
    raise ValueError(f"I don't know the time zone of '{raw}'. Try a big city nearby (e.g. Tokyo, Chicago, Paris).")


def time_in(place: str, now: _dt.datetime | None = None) -> str:
    from zoneinfo import ZoneInfo
    zone = zone_for(place)
    utc = (now or _dt.datetime.now(_dt.timezone.utc)).astimezone(_dt.timezone.utc)
    there = utc.astimezone(ZoneInfo(zone))
    here = utc.astimezone()
    diff = (there.utcoffset() - here.utcoffset()).total_seconds() / 3600
    rel = "the same time as here" if diff == 0 else (f"{abs(diff):g} hour{'s' if abs(diff) != 1 else ''} "
                                                      f"{'ahead of' if diff > 0 else 'behind'} you")
    day = "" if there.date() == here.date() else (" (tomorrow there)" if there.date() > here.date() else " (yesterday there)")
    name = place.strip().strip("?").strip()
    return (f"It's {there.strftime('%I:%M %p').lstrip('0')} on {there.strftime('%A')}{day} in {name.title() if name.islower() else name} "
            f"({zone}, {there.tzname()}) - {rel}.")
