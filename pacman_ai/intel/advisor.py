"""Advisor: help choosing things. A real fragrance guide that works with no AI model, a weighted decision matrix for any purchase,
and a 'trusted friend' mode that asks the right questions. It recommends and compares; it never buys (see shopping rules)."""
from __future__ import annotations

import json
import re

FAMILIES = {
    "fresh citrus": {"notes": "lemon, bergamot, grapefruit, light herbs", "vibe": "clean, energetic, easy to wear", "when": "summer, daytime, school, work, gym, heat",
                     "examples": ["Versace Pour Homme", "Dolce & Gabbana Light Blue Pour Homme"], "life": "short to moderate (reapply midday)"},
    "aquatic": {"notes": "sea salt, marine notes, mint, light musk", "vibe": "airy, outdoorsy, casual", "when": "spring/summer, daytime, casual, humid weather",
                "examples": ["Armani Acqua di Giò", "Davidoff Cool Water"], "life": "moderate"},
    "fresh spicy": {"notes": "pepper, bergamot, ambroxan, lavender", "vibe": "confident, modern, crowd-pleasing", "when": "all-rounder, dates, going out, spring/fall",
                    "examples": ["Dior Sauvage", "Paco Rabanne Invictus"], "life": "good to strong (can be loud; go easy)"},
    "woody aromatic": {"notes": "cedar, sandalwood, incense, citrus top", "vibe": "polished, mature, versatile", "when": "work, office, interviews, fall/spring, evenings",
                       "examples": ["Bleu de Chanel", "Hermès Terre d'Hermès"], "life": "good"},
    "sweet gourmand": {"notes": "vanilla, tonka, caramel, warm spice", "vibe": "warm, cozy, attention-grabbing", "when": "fall/winter, night out, dates, cold weather",
                       "examples": ["Jean Paul Gaultier Le Male", "Azzaro The Most Wanted", "Viktor&Rolf Spicebomb"], "life": "strong (1-2 sprays is plenty)"},
    "spicy amber": {"notes": "cardamom, cinnamon, amber, leather", "vibe": "sexy, bold, evening", "when": "night, winter, formal events, dates",
                    "examples": ["Yves Saint Laurent La Nuit de L'Homme", "Paco Rabanne 1 Million"], "life": "strong"},
    "leather smoky": {"notes": "leather, tobacco, smoke, dark woods", "vibe": "rugged, distinctive, mature", "when": "winter, evenings, special occasions",
                      "examples": ["Tom Ford Ombré Leather"], "life": "strong; not for everyone, so sample first"},
}
SEASON = {"summer": ["fresh citrus", "aquatic", "fresh spicy"], "spring": ["aquatic", "fresh spicy", "woody aromatic"], "fall": ["woody aromatic", "fresh spicy", "sweet gourmand"],
          "autumn": ["woody aromatic", "fresh spicy", "sweet gourmand"], "winter": ["sweet gourmand", "spicy amber", "leather smoky"]}
OCCASION = {"school": ["fresh citrus", "aquatic", "fresh spicy"], "work": ["woody aromatic", "fresh citrus", "aquatic"], "office": ["woody aromatic", "fresh citrus"],
            "date": ["fresh spicy", "sweet gourmand", "spicy amber"], "night": ["sweet gourmand", "spicy amber", "fresh spicy"], "party": ["sweet gourmand", "fresh spicy", "spicy amber"],
            "gym": ["fresh citrus", "aquatic"], "daily": ["fresh spicy", "woody aromatic", "aquatic"], "formal": ["woody aromatic", "spicy amber", "leather smoky"]}
TIPS = ("How to buy it right:\n"
        "• Never blind-buy a full bottle: get a sample or small decant first and wear it a full day (it changes over 3-4 hours; the first sniff lies).\n"
        "• Test on skin, not paper, and try only 2 or 3 scents per visit.\n"
        "• 'Eau de Toilette' is lighter, 'Eau de Parfum' lasts longer, 'Parfum/Extrait' is strongest. Stronger means fewer sprays.\n"
        "• 2 to 4 sprays on chest/neck, not the wrists-rubbing. Less is more indoors.\n"
        "• Buy from authorized retailers or the brand: bargain-priced bottles from random sellers are often fake.\n"
        "• Ask a friend or partner what they like, since you stop smelling your own scent.\n"
        "• Say 'compare <name> prices' and I'll search sellers for you. You place the order yourself.")


def fragrance(budget: str = "", occasion: str = "", season: str = "", likes: str = "", dislikes: str = "") -> str:
    ask = []
    if not (occasion or season or likes):
        return ("Happy to help you pick a cologne. A few quick questions so I don't guess:\n"
                "1. When will you wear it: school/work, dates/nights out, everyday, gym?\n"
                "2. What season/weather is it mostly for?\n"
                "3. Do you like fresh and clean, sweet and warm, woody, or bold and spicy? Any smell you hate?\n"
                "4. Budget range, and do you want it to last all day or stay subtle?\n\n"
                "Answer any of those and I'll narrow it down. Quick starter that most people like: a fresh spicy or woody aromatic scent.\n\n" + TIPS)
    scores: dict[str, float] = {}
    for src, key in ((SEASON, season), (OCCASION, occasion)):
        for word, fams in src.items():
            if word in (key or "").lower():
                for i, f in enumerate(fams):
                    scores[f] = scores.get(f, 0) + (3 - i)
    low = (likes or "").lower()
    for fam in FAMILIES:
        if any(w in low for w in fam.split() + FAMILIES[fam]["notes"].replace(",", "").split()[:4]):
            scores[fam] = scores.get(fam, 0) + 2
    for fam in list(FAMILIES):
        if any(w and w in (dislikes or "").lower() for w in fam.split() + FAMILIES[fam]["notes"].replace(",", "").split()[:3]):
            scores[fam] = scores.get(fam, 0) - 50
    if not scores:
        scores = {"fresh spicy": 1, "woody aromatic": 1, "aquatic": 1}
    top = [f for f, _ in sorted(scores.items(), key=lambda x: -x[1]) if scores[f] > -1][:3]
    lines = [f"For {', '.join(x for x in (occasion, season) if x) or 'what you described'}, I'd look at these styles:"]
    for f in top:
        d = FAMILIES[f]
        lines.append(f"\n{f.title()}: {d['vibe']}. Notes: {d['notes']}. Best for: {d['when']}. Lasts: {d['life']}.\n   Well-known examples to try: {', '.join(d['examples'])}")
    b = (budget or "").lower()
    if b:
        lines.append("\nBudget note: " + ("on a tight budget, popular value houses (Armaf, Lattafa and similar) make scents inspired by designer ones. Sample first, quality varies."
                                          if any(w in b for w in ("low", "cheap", "under", "tight", "$20", "$30", "$40", "$50")) else
                                          "designer bottles are widely available; decants/samples let you try pricier ones without committing."))
    lines.append("\n" + TIPS)
    return "\n".join(lines)


def decide(criteria: str, options: str) -> str:
    """criteria: {"price": 4, "battery": 5}  (importance 1-5).  options: {"A": {"price": 7, "battery": 6}, "B": {...}}  (scores 1-10, higher is better)."""
    try:
        c, o = json.loads(criteria), json.loads(options)
    except ValueError:
        raise ValueError('give JSON, e.g. criteria={"price":4,"quality":5} options={"Phone A":{"price":7,"quality":6},"Phone B":{"price":4,"quality":9}}')
    if not isinstance(c, dict) or not isinstance(o, dict) or not c or len(o) < 2:
        raise ValueError("need at least one criterion and two options")
    w = {k: float(v) for k, v in c.items()}
    tot = sum(w.values()) or 1
    res = []
    for name, sc in o.items():
        res.append((sum(w[k] * float(sc.get(k, 0)) for k in w) / tot, name))
    res.sort(reverse=True)
    lead = res[0][0] - res[1][0]
    verdict = "Close call: pick the one you feel better about." if lead < 0.5 else f"{res[0][1]} wins clearly."
    return "\n".join(f"{i}. {n}: {s:.1f}/10" for i, (s, n) in enumerate(res, 1)) + f"\n{verdict} (Based only on your scores and weights.)"


FRIEND_SYSTEM = """You are Pakman acting as a thoughtful, honest friend giving advice. Ask 1-3 short clarifying questions if you truly need them, otherwise give a clear recommendation
with reasons and the main trade-off. Be direct and warm, not preachy. For purchases, suggest comparing sellers and testing/sampling first, and remind them the order is theirs to place.
For medical, legal or serious money decisions, give general information and suggest a qualified professional. Keep it under about 150 words unless asked for more."""
PERSONAL = re.compile(r"girlfriend|boyfriend|crush|relationship|breakup|family|parents|mom|dad|friend|lonely|depress|anxi|self|body|health|therapy|sex|dating", re.I)
