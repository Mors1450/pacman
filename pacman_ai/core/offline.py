"""Offline brain: a rule-based intent parser that speaks the same JSON tool protocol as the real models.
It means Pakman is useful the moment it's installed - even with no Ollama and no API key - and it is the
last-resort fallback whenever every model is unreachable."""
from __future__ import annotations

import json
import re

from .brain import Backend

ADDRESS = "sir"          # set from config persona.address at start-up
_URL = re.compile(r"^(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:[/:?#]\S*)?$", re.I)
# 'open report.pdf' is a file, not a website: a bare name ending like a document/media file is never read as an address
# (.zip and .mov are real top-level domains too - with no scheme and no path they are taken as files)
_FILE_LIKE = re.compile(r"^[^/\s:]+\.(?:pdf|docx?|xlsx?|xlsm|pptx?|txt|md|csv|rtf|odt|png|jpe?g|gif|webp|heic|bmp|mp4|mov|mkv|"
                        r"mp3|wav|m4a|zip|json|log|html?|py|exe|msi)$", re.I)

_WAKE = re.compile(r"^\s*(?:(?:hey|ok|okay|yo)\s+)?(?:pac\s?man|pak\s?man|jarvis)\s*[,:!.]?\s*", re.I)

HELP = ("I'm in offline mode (no AI model reachable), so I understand simple commands:\n"
        "  brief me · open <app or website> · type <text> · volume up/down/mute · set a timer for 5 minutes · weather in <city>\n"
        "  open <app> · screenshot · system status · security scan · remind me in 10 minutes to <x>\n"
        "  add goal: <x> · list goals · remember <x> · what do you remember about <x>\n"
        "  research <topic> · search <query> · run <command> · read <file> · list <folder>\n"
        "  play <song> · pause/next music · backup · git status · scan project <path> · what time is it\n"
        "Connect a brain for full conversation: install Ollama, or store an API key "
        "(`pacman-ai vault set anthropic_api_key`, the current CLI name).")


def _svc_action(verb: str) -> str:
    v = verb.lower().strip()
    return "play" if v in ("play", "put on", "listen to", "stream", "shuffle", "queue") else "watch" if v == "watch" else \
        "open" if v in ("open", "launch", "go to", "start", "pull up", "visit") else "search"


def _text_via(verb: str) -> str:
    v = verb.lower()
    return "whatsapp" if "whatsapp" in v else "email" if "email" in v or "mail" in v else "sms" if ("text" in v or "sms" in v) else ""


_PIC = r"(?:pictures?|photos?|images?|pics?|wallpapers?)"
_PIC_OF = re.compile(r"\b" + _PIC + r" of (?:an? |the |some )?(?!(?:my|the|this|that) (?:screen|desktop|window)\b)([^,.;]+?)(?=,| and | then | on (?:my|the) screen|$)", re.I)
_PIC_BEFORE = re.compile(r"\b(?:search(?: for)?|find|show|get|grab|pull up|look up|look for|open)(?: me)? (?:an? |some |the )?"
                         r"(?:good |nice |cool |great |high[- ]res(?:olution)? |hd |4k )*([^,.;]+?) " + _PIC + r"\b", re.I)
_NOT_FIND = re.compile(r"\b(?:make|draw|generate|create|paint|design|take|edit|crop|resize|screenshot|of (?:my|the|this) (?:screen|desktop))\b", re.I)


def _photo_request(text: str) -> dict | None:
    """'find me a lamborghini picture', 'open chrome, search for lamborghini aventador pictures, find a good one and put it on
    my screen' -> image.show (find several real photos, pick a good one, open it on the screen). Drawing/making a picture and
    screenshots are other tools."""
    if _NOT_FIND.search(text) or re.search(r"\b(?:whatever|what) (?:i see|i'm (?:looking at|seeing)|is on)\b", text, re.I):
        return None                                           # the screen itself: screenshot tools
    m = _PIC_OF.search(text) or _PIC_BEFORE.search(text)
    if not m:
        return None
    one = re.search(r"\b(?:a good one|a nice one|the best one|one of them|pick one|on (?:my|the) screen|put it)\b", text, re.I)
    if re.search(r"\b(?:pictures|photos|images|pics|wallpapers)\b", text, re.I) and not one:
        return None                                           # 'show me pictures of cats': a results grid (image.pullup)
    q = re.sub(r"^(?:for |me |a |an |some )+", "", m.group(1).strip(), flags=re.I).strip()
    if re.search(r"\b(?:my|our|mine|i took|i've taken|we took|folder)\b", q + " " + text, re.I) and not re.search(r"\bon my screen\b", text, re.I) \
            or re.search(r"\b(?:my|our)\b", q, re.I):
        return None                                          # your own photos are files, not a web search
    if len(q) < 2 or q.lower() in ("a", "some", "good", "nice", "it", "that", "this"):
        return None
    return _tool("image.show", {"query": q}, "Finding a good photo.")


_EDITOR = r"(vs ?code|visual studio code|visual studio|pycharm|intellij|sublime(?: text)?|notepad\+\+|cursor|my editor|file explorer|explorer)"
# Words that start an action, not an app name: "open notepad AND WRITE hello" is two steps, never an app called "write hello"
_ACTION = (r"(?:write|type|search|play|go|find|tell|check|make|create|send|close|show|put|move|snap|maximi[sz]e|minimi[sz]e|read|"
           r"save|copy|paste|press|click|look|turn|set|switch|take|start|run|do|work|calculate|compute|add|ask|draw|edit|load|watch|"
           r"listen|navigate|visit|enter|fill|sign|log|print|email|text|message|call|scroll|zoom|record|upload|download|translate|sort|"
           r"arrange|group|filter|select|pick|change|rename|delete|remove|empty|clear|resize|show|tell|count|list|sum|total)")
# Programs you type into: "type hello in notepad" types into Notepad (opened first if needed), never 'hello in notepad' into
# whatever happens to be in front. Matched by process, so 'word' can't hit a browser tab titled 'Password'.
_TYPE_APPS = {"notepad": "notepad", "notepad++": "notepad++", "wordpad": "wordpad", "word": "word", "microsoft word": "word",
              "excel": "excel", "onenote": "onenote", "sticky notes": "sticky notes", "vs code": "code", "vscode": "code",
              "visual studio code": "code", "powerpoint": "powerpoint", "outlook": "outlook", "chrome": "chrome",
              "google chrome": "chrome", "edge": "edge", "microsoft edge": "edge", "firefox": "firefox"}


def _type_in_app(m):
    text, where = m.group(1).strip(), m.group(2).strip().lower()
    where = re.sub(r"^(?:the\s+|my\s+)", "", where)
    where = re.sub(r"\s+(?:app|window|document|doc)$", "", where)
    target = _TYPE_APPS.get(where)
    if not target or not text:
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return _tool("app.type", {"text": text, "app": target}, f"Typing into {where}")
_TEST_TOO = r"(?:,? (?:and |then )*(?:test it|run (?:its|the) tests?|make sure it works))?"
# "...and email it to my teacher" is a second job, not part of what to build: a build rule must not swallow it into the spec
# (the emailing would silently never happen). Such requests go to the Director's planner instead.
_NO_SECOND_JOB = r"(?!.*\b(?:and|then)\s+(?:e-?mail|send|post|upload|deploy|publish|share|message|text|tweet|install|delete|remove|commit|push)\b)"


def _service_search(name: str, query: str) -> dict | None:
    """'search amazon for headphones' -> that site's own search; None (later rules) when it isn't a known service."""
    if re.fullmatch(r"(?:the )?(?:web|internet|net)|online", name.strip()):
        return None                                   # "search the web for X" keeps its own (research/web) handling
    from ..computer.services import resolve
    svc = resolve(name.strip())
    if svc is None or not getattr(svc, "search", ""):
        return None
    return _tool("service.go", {"action": "search", "service": svc.name, "query": query.strip()})


def _fill(field: str, value: str) -> dict:
    """ui.act set_value on the field named `field`, verified by reading the same value back."""
    return _tool("ui.act", {"action": "set_value", "name": field.strip(), "role": "edit", "value": value,
                            "expect_prop": "value", "expect_equals": value})


def _build_path(kind: str, what: str) -> str:
    """A project folder named after what was asked ("prints hello" -> projects/prints-hello), not one shared new_python folder."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(what or "").lower()).strip("-")[:40].strip("-")
    return "projects/" + (slug or "new_" + kind)


def _role_name(text: str) -> str:
    """'research', 'windows operator', 'the coder' -> a role id the specialists module understands ('' if none)."""
    t = re.sub(r"\s+", "_", str(text or "").strip().lower())
    names = {"research": "research_agent", "researcher": "research_agent", "research_agent": "research_agent",
             "windows_operator": "windows_operator", "operator": "windows_operator", "windows": "windows_operator",
             "software_engineer": "software_engineer", "engineer": "software_engineer", "coder": "software_engineer", "coding": "software_engineer",
             "intelligence_analyst": "intelligence_analyst", "analyst": "intelligence_analyst",
             "memory": "memory_context", "memory_context": "memory_context",
             "verification": "verification_agent", "verifier": "verification_agent", "verification_agent": "verification_agent"}
    return names.get(t, t)


def _not_web(found: dict | None) -> dict | None:
    """'find out what's using my disk space' -> the inner question's tool, but never a web search that merely swallowed it."""
    if not found or found.get("tool") in ("browser.search", "browser.pullup", "browser.google", "research.run", "web.search"):
        return None
    return found


_INSTALLED_CACHE: list = [0.0, []]
_NOT_APPS = re.compile(r"\b(file|files|folder|reminder|event|task|note|notes|email|mail|message|memory|memories|draft|skill|shortcut|"
                       r"history|alarm|timer|photo|picture|screenshot|download|downloads|cache|junk|temp|it|this|that|everything)\b", re.I)


def _installed_name(name: str) -> bool:
    """'delete fortnite' is an uninstall only when Fortnite really is installed - 'delete the report' stays a file action."""
    import time as _t
    if _NOT_APPS.search(name or ""):
        return False
    try:
        from ..winapp import appmgr
        if _t.time() - _INSTALLED_CACHE[0] > 60:
            _INSTALLED_CACHE[:] = [_t.time(), appmgr.inventory()]
        return bool(appmgr.match_installed(name, _INSTALLED_CACHE[1]))
    except Exception:                                            # noqa: BLE001 - no inventory: not an uninstall
        return False


def _tool(tool: str, args: dict, say: str = "") -> dict:
    out = {"tool": tool, "args": args}
    if say:
        out["say"] = say
    return out


def _guest_minutes(phrase: str) -> int:
    """'guest mode off' -> 0; 'guest mode for 2 hours' -> 120; plain 'guest mode on' -> 30."""
    p = phrase.lower()
    if re.search(r"\boff\b|\b(?:disable|end|stop)\b", p):
        return 0
    m = re.search(r"for\s+(an?|\d+)\s*(minute|min|hour|hr)", p)
    if not m:
        return 30
    n = 1 if m.group(1) in ("a", "an") else int(m.group(1))
    return n * (60 if m.group(2).startswith(("hour", "hr")) else 1)


_FILLER = re.compile(r"[,.]?\s*(?:i )?(?:you have|you've got|i give you|you got) (?:my )?permission\.?$|[,.]?\s*i (?:don'?t|do not) care (?:what|which)(?: it is)?\.?$|\s+for me\b|^(?:yeah|yes|ok|okay|dude|bro|bruh|yo|man|hey|nigga|bro+|pakman|jarvis),?\s+|\bplease\b|^(?:nothing(?:'s| is) playing|you didn'?t play anything|that'?s not it|not this)[,.]?\s*(?:i said\s+)?|^i said\s+", re.I)


def _img_prompt(m) -> str:
    """'draw me a logo for my gaming channel' -> 'a logo for my gaming channel' (the kind of picture matters)."""
    kind = re.search(r"(picture|image|photo|pic|drawing|painting|illustration|art|artwork|wallpaper|logo|poster)s?\s+(of|showing|with|for|that shows)?", m.group(0), re.I)
    rest = m.group(2).strip()
    if kind and kind.group(1).lower() in ("logo", "poster", "wallpaper", "illustration", "painting", "drawing"):
        return f"a {kind.group(1).lower()} {(kind.group(2) or 'of').lower()} {rest}"
    return rest


def _search_q(q: str) -> str:
    """'ebikes under 2000s dollars give me the best ones' -> 'best ebikes under 2000 dollars'; drops 'now', 'for me', 'please'."""
    q = q.strip().rstrip("?.!")
    best = bool(re.search(r"\b(?:give me|show me|find|list)?\s*(?:the )?(?:best|top) ones?\b", q, re.I))
    q = re.sub(r"[,.]?\s*(?:and\s+)?(?:give|show|tell|list)\s+me\s+(?:the\s+)?(?:best|top|good)(?:\s+ones?)?\s*$", "", q, flags=re.I)
    q = re.sub(r"\s+(?:right\s+)?now$", "", q, flags=re.I)
    q = re.sub(r"(\d)s\b", r"\1", q)                      # "2000s dollars" -> "2000 dollars"
    return ("best " + q if best and not q.lower().startswith(("best", "top")) else q).strip()


def _tidy(t: str) -> str:
    """Spoken-English clean-up before matching: 'you tube' -> youtube, 'open up X' -> 'open X', drop 'you have my permission' / 'for me' padding."""
    t = re.sub(r"\byou ?tube\b", "youtube", t, flags=re.I)
    # app names as speech recognition writes them ("open note pad", "close spot if i")
    # (only the split-up forms: a name already written as one word keeps its own capitals - 'About Notepad')
    for a, b in ((r"note pad", "notepad"), (r"word pad", "wordpad"), (r"power point", "powerpoint"), (r"one note", "onenote"),
                 (r"spot (?:if|a) ?(?:i|y|eye|fy|fi)", "spotify"), (r"spot ify", "spotify"), (r"net flix", "netflix"),
                 (r"dis cord", "discord")):
        t = re.sub(rf"\b{a}\b", b, t, flags=re.I)
    # people type fast: "whats", "hows", "im", "dont" - every rule is written with the apostrophe
    t = re.sub(r"\b(what|how|where|who|that|there|when)s\b", r"\1's", t, flags=re.I)
    t = re.sub(r"\b(don|can|won|didn|isn|aren|doesn|wasn|shouldn|couldn|wouldn)t\b", r"\1't", t, flags=re.I)
    t = re.sub(r"\bim\b", "i'm", t, flags=re.I)
    t = re.sub(r"\bu\b", "you", t, flags=re.I)
    t = re.sub(r"\bpls\b|\bplz\b", "please", t, flags=re.I)
    # the user's most common typos (from their logs): "teh", "taht", "waht", "yuo", "adn", "hte", "pul up"
    for a, b in (("teh", "the"), ("hte", "the"), ("taht", "that"), ("waht", "what"), ("yuo", "you"), ("adn", "and"), ("pul", "pull"), ("plz", "please"), ("ur", "your")):
        t = re.sub(rf"\b{a}\b", b, t, flags=re.I)
    t = re.sub(r"\b(open|launch|start) up\b", r"\1", t, flags=re.I)
    for _ in range(3):
        t2 = _FILLER.sub(" ", t).strip()
        if t2 == t:
            break
        t = t2
    t = re.sub(r"\s{2,}", " ", t)
    m = re.match(r"^(?:go|get) on (?:to )?(youtube|google|netflix|spotify|amazon)(?: and)?\s+(?:find|search for|play|watch)\s+(.+)$", t, re.I)
    if m:
        t = f"search {m.group(2)} on {m.group(1)}"
    if re.fullmatch(r"(?:find|play|put on|watch)(?: me)? (?:a |any |some )?(?:random |good |funny )?(?:youtube )?video(?: and play it)?(?: on youtube)?", t, re.I):
        t = "search funny videos on youtube"
    return t


def _sports(team: str):
    team = re.sub(r"^(?:when(?:'s| is)|is|what(?:'s| is| was)) (?:the )?", "", team.strip()).strip()
    if team in ("you", "it", "i", "they", "he", "she", "that", "this", "a", "the") or len(team) < 2 or len(team.split()) > 4:
        return None
    if re.match(r"(?i)^(?:text|play|send|open|start|show|find|pull|close|launch|record|save|watch|get|make|give|tell|message|email|"
                r"call|put|load|run|stop|pause|resume|quit|exit|join|host|download|install|me|my|our|your|a|an)\b", team):
        return None                                   # "text me the score", "play the game": not a team
    return _tool("sports.score", {"team": team})


_SERVICES = {"print spooler": "Spooler", "printer": "Spooler", "spooler": "Spooler", "windows update": "wuauserv", "audio": "Audiosrv",
             "windows audio": "Audiosrv", "sound": "Audiosrv", "bluetooth": "bthserv", "wifi": "WlanSvc", "wi-fi": "WlanSvc", "wlan": "WlanSvc",
             "search": "WSearch", "windows search": "WSearch"}


_KNOWN_FOLDERS = {"downloads": "~/Downloads", "documents": "~/Documents", "desktop": "~/Desktop", "pictures": "~/Pictures", "photos": "~/Pictures",
                  "music": "~/Music", "videos": "~/Videos", "home folder": "~", "user folder": "~"}


def _folder_arg(s: str) -> str:
    """'downloads folder' -> '~/Downloads'; an explicit path is kept as typed."""
    t = re.sub(r"\s+folder$", "", (s or "").strip(), flags=re.I)
    return _KNOWN_FOLDERS.get(t.lower(), t)


def _audio_default(kind: str, name: str, whole: str):
    n = (name or "").strip()
    n = re.sub(r"\s+(?:for|as) (?:sound|audio|(?:my |the )?(?:speakers?|output))$", "", n, flags=re.I).strip()
    low = whole.lower()
    if low.startswith(("use ", "play ")) and not re.search(r"\b(?:for|as) (?:sound|audio|(?:my |the )?(?:speakers?|output))$|^play (?:sound|audio)", low):
        return None                                   # "use chrome" is not an audio request
    if not n or n.lower() in ("it", "that", "this"):
        return None
    return _tool("audio.set_default", {"kind": kind, "name": n})


def _theme_mode(m) -> str:
    t = m.group(0).lower()
    if t.startswith(("is ", "which ")):
        return "status"
    if t.startswith(("toggle", "switch the", "switch dark", "switch light")) and " to " not in t:
        return "toggle"
    if t.startswith(("turn off", "disable")):
        return "light" if "dark" in t else "dark"
    return "dark" if "dark" in t else "light"


_VOCAB = ("open", "close", "launch", "start", "turn", "volume", "screenshot", "search", "what", "the", "time", "weather", "play", "pause",
          "mute", "unmute", "brightness", "wifi", "bluetooth", "chrome", "notepad", "calculator", "spotify", "settings", "screen", "music",
          "next", "song", "lock", "note", "notes", "remind", "google", "find", "show", "take", "down", "louder", "quieter", "tomorrow",
          "today", "news", "calendar", "window", "windows", "downloads", "documents", "desktop", "folder", "files", "browser", "youtube",
          "battery", "restart", "explorer", "timer", "minutes", "reminder", "pictures", "discord", "steam")
_FOREIGN_WHOLE = {"que hora es": "what time is it", "qué hora es": "what time is it", "quelle heure est-il": "what time is it",
                  "quelle heure est il": "what time is it", "wie spät ist es": "what time is it", "wie spaet ist es": "what time is it",
                  "pon música": "play some music", "pon musica": "play some music", "mets de la musique": "play some music",
                  "spiel musik": "play some music", "metti la musica": "play some music"}
_FOREIGN_OPEN = re.compile(r"^(?:abre|abrir|abra|ouvre|ouvrir|öffne|öffnen|oeffne|apri|aprire)\s+(?:el |la |los |las |le |les |l'|den |die |das |il |lo )?(.+)$", re.I)
_FOREIGN_APPS = {"bloc de notas": "notepad", "bloc-notes": "notepad", "bloc notes": "notepad", "blocco note": "notepad", "editor": "notepad",
                 "rechner": "calculator", "taschenrechner": "calculator", "calculadora": "calculator", "calculatrice": "calculator",
                 "calcolatrice": "calculator", "configuración": "settings", "configuracion": "settings", "paramètres": "settings",
                 "parametres": "settings", "einstellungen": "settings", "impostazioni": "settings", "explorador de archivos": "explorer",
                 "explorateur de fichiers": "explorer", "explorer": "explorer", "navegador": "edge", "navigateur": "edge"}


_VERBS = ("open", "close", "play", "turn", "mute", "find", "show", "take", "lock", "start", "launch", "search", "pause")


# Ordinary words one letter away from a command word: never "fixed". 'then' -> 'the' turned "open word and then type my essay"
# into "open word and the type my essay" (= open two apps), and "check the weather then open notepad" lost its 'then'.
_REAL_WORDS = frozenset("then them they their there these those than that this when with were where your yours into onto from "
                        "here hers have here just like make made more most much need want what whats will would could should "
                        "some same take tell told time type wait went file song note mute next".split())


def _fix_word(w: str, first: bool = False) -> str:
    """One misspelt command word -> the word it almost certainly is (swapped letters or one slip). Destructive verbs are never produced.
    Three-letter slips ('opn') are only fixed for the first word and only into a command verb, so 'the tie was nice' stays as it is."""
    if len(w) < 3 or not w.isalpha() or w in _VOCAB or w in _REAL_WORDS:
        return w
    same = [v for v in _VOCAB if len(v) == len(w) and v[0] == w[0] and sorted(v) == sorted(w)]
    if len(same) == 1:
        return same[0]
    import difflib
    if len(w) >= 4:
        near = difflib.get_close_matches(w, _VOCAB, 1, 0.84)
        return near[0] if near else w
    near = difflib.get_close_matches(w, _VERBS, 1, 0.84) if first else []
    return near[0] if near and near[0][:2] == w[:2] else w


def normalize(text: str) -> str:
    """'opne notepad' -> 'open notepad', 'abre el bloc de notas' -> 'open notepad', 'quelle heure est-il' -> 'what time is it'."""
    low = re.sub(r"\s+", " ", (text or "").strip().lower().rstrip("?!. "))
    if low in _FOREIGN_WHOLE:
        return _FOREIGN_WHOLE[low]
    m = _FOREIGN_OPEN.match(low)
    if m:
        name = m.group(1).strip()
        return "open " + _FOREIGN_APPS.get(name, name)
    return " ".join(_fix_word(w, i == 0) for i, w in enumerate(low.split(" ")))


def _named_target(name: str, folder: str | None) -> str:
    """Where a new file goes: '<known folder>/<name>' for desktop/documents/downloads..., a folder of that name on the Desktop
    or in Documents if one exists, else the Desktop (the user can see it there)."""
    known = {"desktop": "~/Desktop", "documents": "~/Documents", "downloads": "~/Downloads", "pictures": "~/Pictures",
             "music": "~/Music", "videos": "~/Videos"}
    f = (folder or "").strip().lower()
    if not f:
        return "~/Desktop/" + name
    if f in known:
        return known[f] + "/" + name
    try:
        from ..computer.filesystem import find_named
        return str(find_named(folder.strip()) / name)
    except (OSError, LookupError):
        return "~/Desktop/" + folder.strip() + "/" + name


_CLOSE_APPS = ("edge", "microsoft edge", "chrome", "google chrome", "firefox", "brave", "opera", "notepad", "word", "microsoft word",
               "excel", "powerpoint", "outlook", "teams", "spotify", "discord", "steam", "vs code", "vscode", "visual studio code",
               "file explorer", "explorer", "paint", "calculator", "slack", "zoom", "obs", "vlc", "wordpad")


_FOLDER_WORDS = {"desktop", "documents", "downloads", "pictures", "music", "videos", "home", "onedrive", "documents folder",
                 "downloads folder", "desktop folder", "pictures folder"}


def _xfer_end(words: str) -> str | None:
    w = re.sub(r"\s+", " ", words.strip().strip("'\"")).removesuffix(" window").removesuffix(" app").strip()
    if not w or w.lower() in _FOLDER_WORDS:
        return None
    if w.lower() in ("clipboard", "the clipboard", "my clipboard"):
        return "clipboard"
    if re.search(r"\.[a-z0-9]{1,6}$", w, re.I):
        return "file:" + w
    return "window:" + w


def _sel_dest(words: str) -> str | None:
    """Where 'this' (your selection) can go: a program you type into, a named file, or the clipboard - 'put this in the
    recycle bin' or '... on my other screen' are other jobs."""
    d = _xfer_end(words)
    if not d:
        return None
    if d == "clipboard" or d.startswith("file:"):
        return d
    return d if d.split(":", 1)[1].strip().lower() in _TYPE_APPS else None


def _xfer_rule(what: str, src: str, dst: str):
    """Only when both ends are apps/windows, files or the clipboard - 'copy my photos from desktop to pictures' is a file copy."""
    if re.search(r"\b(?:and|then)\b", dst, re.I):        # '... into notepad and then save it': two jobs, the Director splits them
        return None
    s, d = _xfer_end(src), _xfer_end(dst)
    if not s or not d or d == "clipboard":
        return None
    w = re.sub(r"^(?:text|everything|all of it|it|all the text|whole thing|contents?)$", "", what.strip().lower())
    return _tool("xfer.copy", {"source": s, "what": w, "dest": d})


def _find_kind(kind: str, folder: str):
    """'find all excel files' / 'find my .psd files' - only a kind of file it knows ('big files' is a size question)."""
    from ..computer import fileops
    from ..computer.organize import kind_exts
    k = kind.strip().lower()
    if not (fileops.KINDS.get(k) or fileops.KINDS.get(k.removesuffix("s")) or fileops.KINDS.get(k.removesuffix(" files"))):
        from ..computer.organize import CATEGORIES
        known = {e for exts in list(CATEGORIES.values()) + list(fileops.KINDS.values()) for e in exts}
        try:
            exts = kind_exts(k)
        except ValueError:
            return None
        if not k.startswith(".") and not set(exts) <= known:
            return None                                # 'big files', 'old files': not a file type
    return _tool("files.find_kind", {"kind": kind, "folder": folder})


def _kind_move(kind: str, src: str, dst: str):
    """'move all pdfs from downloads to documents' - only for a kind of file it knows, between known folders or paths."""
    from ..computer.organize import kind_exts
    try:
        kind_exts(kind)
    except ValueError:
        return None
    return _tool("files.move_kind", {"kind": kind, "from": src.strip(), "to": dst.strip()})


def _settings_page(word: str) -> str:
    w = str(word or "").lower().replace("-", "")
    return {"wifi": "wifi", "network": "wifi", "personalization": "personalization", "personalisation": "personalization",
            "update": "updates", "windows update": "updates", "notification": "notifications", "power": "power", "battery": "battery",
            "accessibility": "accessibility", "text size": "accessibility"}.get(w, w)


def _list_show(name: str):
    n = str(name or "").strip().lower()
    if n in ("set", "wait", "black", "white", "hit", "track", "mailing", "price", "contact", "contacts", "process", "task", "app", "apps",
             "window", "file", "files", "reminder", "reminders", "song", "songs"):
        return None                                   # 'show me the set list' / 'the task list' etc. are not one of your lists
    return _tool("lists.show", {"list": n or "to-do"})


def _unit_q(one: str, many: str):
    """'how many ounces in a pound' -> convert 1 pound to ounces - only when both are units the converter knows."""
    from ..computer import mathlab
    q = f"1 {one.strip()} to {many.strip()}"
    try:
        mathlab.convert_text(q)
    except Exception:  # noqa: BLE001 - 'how many people in the world' is not a unit question
        return None
    return _tool("math.convert", {"text": q})


def _date_weekday(text: str):
    from ..intel import datecalc
    import datetime as _d
    try:
        datecalc.parse_day(text, _d.date.today())
    except (ValueError, OverflowError):
        return None
    return _tool("date.weekday", {"date": text.strip()})


# How people TALK to an assistant (and what speech recognition hands over): hesitations, a polite wrapper around the command.
# Tried only when the words as said found nothing specific - a rule written for "can you hear me" still wins.
_HESITATE = re.compile(r"\b(?:um+|uh+|erm+|er|hmm+|ah+)\b,?\s*", re.I)
_OPENER = re.compile(r"^(?:(?:ok(?:ay)?|alright|all right|right|so|well|like|actually|now|hey|yo|and|oh)\s*,?\s+)+", re.I)
# Only wrappers that hand Pakman a job: "I want to sleep" is about YOU (never 'sleep the PC'), so it stays as said.
_ASK = re.compile(r"^(?:would you mind|do you mind|(?:can|could|would|will) you(?: please| possibly| just| quickly| maybe)?|"
                  r"i (?:want|need|would like|'d like) you to|go ahead and|(?:can|could) i get you to|please)\s+", re.I)
_GERUND = {"opening": "open", "closing": "close", "typing": "type", "playing": "play", "checking": "check", "turning": "turn",
           "making": "make", "showing": "show", "setting": "set", "starting": "start", "stopping": "stop", "copying": "copy",
           "pasting": "paste", "putting": "put", "taking": "take", "moving": "move", "finding": "find", "searching": "search",
           "reading": "read", "saving": "save", "pausing": "pause", "muting": "mute", "locking": "lock", "running": "run"}


def depolite(text: str) -> str:
    """'um can you uh type hello in notepad please' -> 'type hello in notepad'; 'would you mind opening calculator' -> 'open calculator'."""
    t = _WAKE.sub("", str(text or "").strip())
    t = _HESITATE.sub("", t).strip(" ,")
    for _ in range(3):
        t2 = _ASK.sub("", _OPENER.sub("", t)).strip(" ,")
        if t2 == t:
            break
        t = t2
    t = re.sub(r"[,\s]+(?:please|for me|thanks|thank you|if you can|if you could|real quick|quickly)\s*[?!.]*$", "", t, flags=re.I)
    w = t.split(" ", 1)
    if w and w[0].lower() in _GERUND:
        t = _GERUND[w[0].lower()] + (" " + w[1] if len(w) > 1 else "")
    return re.sub(r"\s{2,}", " ", t).strip()


def intent(text: str) -> dict | None:
    """The parser's best guess. If fixing typos / another language changes the words, the fixed text is tried FIRST: a typo used to
    reach a catch-all as typed ('open my downlaods' -> an app called 'my downlaods', 'open file exploer' -> read a document
    'exploer'). The text as typed is the fallback."""
    first = _intent(text)
    if first is not None and first.get("tool") not in _CATCH_ALL:
        return first                                         # a specific match is never second-guessed
    plain = re.sub(r"\s+", " ", depolite(text)).strip()
    if plain and plain.lower() != re.sub(r"\s+", " ", (text or "").strip().lower()):
        it = intent(plain)                                   # the command inside 'um, could you ... please'
        if it is not None and (first is None or it.get("tool") not in _CATCH_ALL):
            it = dict(it)
            it.setdefault("normalized", plain)
            return it
    fixed = normalize(text)
    if fixed and fixed != re.sub(r"\s+", " ", (text or "").strip().lower().rstrip("?!. ")):
        it = _intent(fixed)
        if it is not None:
            it = dict(it)
            it["normalized"] = fixed
            return it
    return first


# Rules that take ANY leftover text (an app called "my downlaods", a web search, a document, a site query): a typo landing here
# is worth one retry with the typos fixed.
_DEV_CMD = (r"(?:python3?|py|pip3?|git|node|npm|npx|pnpm|yarn|code|java|javac|dotnet|cargo|rustc|go|ruby|perl|php|pwsh|powershell|"
            r"winget|choco|scoop|docker|kubectl|gh|ollama|gcc|clang|cmake|make|ffmpeg)(?:\.exe)?")
_CATCH_ALL = {"app.open", "app.focus", "doc.read", "browser.search", "browser.pullup", "service.go", "app.open_many"}


_RULE_RX: dict[str, re.Pattern] = {}         # rule pattern -> compiled once per process


def _intent(text: str) -> dict | None:
    t = _tidy(_WAKE.sub("", text.strip()).strip())
    low = t.lower().rstrip("?!. ")
    # Accept explicit tool identifiers shown in Pakman's event log as user commands too.
    # These are read-only status actions and safe to execute on the instant path.
    if low == "autopilot.status":
        return _tool("autopilot.status", {})
    if re.fullmatch(r"(?:what have you (?:worked on|done|been doing) while i was (?:out|away|gone)|what did you do while i was (?:out|away|gone)|what have you been working on while i was (?:out|away|gone))", low):
        return _tool("autopilot.status", {})
    mission_status = re.fullmatch(r"mission\.status(?:\s+#?(\d+))?", low)
    if mission_status:
        return _tool("mission.status", {"id": mission_status.group(1) or ""})
    _target = re.sub(r"^(?:open|go to|visit)\s+", "", low).strip()
    if not _FILE_LIKE.match(_target) and (_URL.match(_target) and low.startswith(("open ", "go to ", "visit ")) or _URL.match(low)):
        url = re.sub(r"^(?:open|go to|visit)\s+", "", t.strip(), flags=re.I)
        return _tool("browser.open", {"url": url if url.startswith("http") else "https://" + url}, f"Opening {url}")
    from ..computer.services import ALIAS_PATTERN
    from ..interface.understand import media_intent
    if re.match(r"^(?:pause|stop|resume|unpause) (?:the |my )?(?:youtube|video|music|song|netflix|movie|show|podcast|spotify|playback)$|"
                r"^(?:play|go to|skip to|put on) (?:the )?(?:next|previous|last) (?:episode|video|track|song)$", low):
        mi = None                                            # a playback control, not "search YouTube for 'pause'" - the media-key rule below
    else:
        mi = None if re.match(r"^(?:un)?block\s|^(?:close|switch to|go to|change to|jump to|go back to|switch back to) (?:the |my )?(?:tab |.{1,40} tab$)", low) else media_intent(t)   # "block youtube.com" / "close tab youtube" are not YouTube requests
    if mi is not None and re.search(r"\b(?:and|then)\s+(?:then\s+)?(?:go to|open|visit|type|write|search|click|press)\b", low):
        mi = None                                            # "open chrome and go to youtube.com" is two steps (the Director), not a YouTube search
    if mi is not None:
        return mi
    rules = [
        # "can you code something for me in notepad, a cinematic python turtle thing" (owner's log 2027-01-01: fell through to
        # the brain, which answered nothing): ONE script, written, checked, saved and opened in the editor named
        (r"^(?:(?:can|could|would) you |please |pakman,? )*(?:code|write|make|create|build|generate|give|program)(?: me| us)?\b(?=.*\b(?:code|script|program|animation|game|python|javascript|html|turtle|pygame)\b)(?=.*\b(?:in|into|using|with|on|open(?:ed)? in) (?:the )?(notepad\+\+|notepad|vs ?code|visual studio code)\b).*$",
         lambda m: _tool("code.script", {"request": m.group(0), "editor": {"vs code": "code", "vscode": "code", "visual studio code": "code"}.get(m.group(1).lower(), m.group(1).lower())})),
        (r"^(?:now |ok |okay |then )?(?:run (?:it|that|the script|that script|that code|the code|the program|my script|the animation|that animation)|"
         r"(?:start|launch|play) (?:the script|that script|that code|the code|the program|my script|the animation|that animation))"
         r"(?: (?:you|u) (?:just )?(?:wrote|made))?(?: for me)?(?: please)?$",
         lambda m: _tool("code.run_script", {})),
        # cross-app: 'copy the order number from the order page into notepad' (core/xfer.py) - first: it needs 'from ... into ...' and declines folders
        (r"^(?:copy|put|take|transfer|grab) (?:the |my )?(.{2,60}?) (?:from|off|out of|on|in) (?:the |my )?(.{2,80}?) (?:in ?to|onto|over to|and paste it (?:in ?to|in)|and put it (?:in ?to|in)) (?:the |my |a )?(.{2,80}?)$",
         lambda m: _xfer_rule(m.group(1), m.group(2), m.group(3))),
        (r"^(?:find|look for|locate|get|pull up|dig up) (?:my |the |that )?(.{2,60}?)(?: file| document| doc)? (?:and|then|and then) open (?:it|that|them)$",
         lambda m: None if re.search(r"\b(?:and|then|from|on|in|at|near|online|web|internet|website|site|page|link|video|song|app|"
                                     r"i|you|we|yesterday|today|week|month|last|latest|newest|recent|downloaded|saved|made|wrote|sent)\b", m.group(1))
         else _tool("files.find_open", {"name": m.group(1)})),
        (r"^(?:delete|remove|trash|bin|get rid of) (?:my |the )?(?:latest|last|newest|most recent) download(?:ed file)?$",
         lambda m: _tool("files.latest_act", {"action": "delete"})),
        (r"^(?:move|put) (?:my |the )?(?:latest|last|newest|most recent) download(?:ed file)? (?:to|into|in) (?:my |the )?(.{2,60})$",
         lambda m: _tool("files.latest_act", {"action": "move", "to": m.group(1).strip()})),
        (r"^rename (?:my |the )?(?:latest|last|newest|most recent) download(?:ed file)? (?:to|as) ([\w .()-]{1,80})$",
         lambda m: _tool("files.latest_act", {"action": "rename", "to": m.group(1).strip()})),
        (r"^(?:open|show(?: me)?) (?:the |my )?(?:last|latest|newest|most recent) screenshot(?: i took)?$",
         lambda m: _tool("files.newest", {"kind": "screenshot", "folder": "pictures", "open": True})),
        (r"^read (?:out |me )?(?:the |all the )?(?:text|words) on (?:my |the )?screen$|^what does (?:my |the )?screen say\??$",
         lambda m: _tool("screen.read", {})),
        (r"^what (?:processor|cpu|chip) (?:do i have|is (?:in )?(?:this|my) (?:pc|computer|laptop))\??$|^how much (?:ram|memory) (?:does|is in) (?:this|my) (?:pc|computer|laptop)(?: have)?\??$",
         lambda m: _tool("hardware.check", {})),
        (r"^how (?:much|long) (?:battery|battery time|battery life) (?:is |do i have )?(?:left|remaining)\??$|^how long will (?:my |the )?battery last\??$",
         lambda m: _tool("battery.check", {})),
        (r"^(?:is|am i) (?:my |the )?(?:wifi|wi-fi|internet) (?:connected|on|working|online)\??$|^am i (?:connected|online)\??$|^how fast is (?:my |the )?(?:internet|wifi|connection)\??$",
         lambda m: _tool("net.diagnose", {})),
        # ('read this page' stays Pakman's own browser page - browser.page)
        (r"^read (?:me )?(?:this|the) (?:article|story|post|document)(?: (?:to me|out loud|aloud|for me))?$|^read (?:out )?(?:this|the) article$",
         lambda m: _tool("screen.page_text", {})),
        # Windows has no safe public switch for these: the exact Settings page opens, honestly, instead of a pretend toggle
        (r"^(?:turn|switch) (?:on|off) (?:the )?night ?light$|^(?:turn|switch) (?:the )?night ?light (?:on|off)$|^night ?light (?:on|off)$",
         lambda m: _tool("system.settings", {"page": "night light"}, "Opening the Night light setting - flip it there")),
        (r"^(?:turn|switch) (?:on|off) (?:the )?(?:airplane|aeroplane|flight) mode$|^(?:airplane|aeroplane|flight) mode (?:on|off)$",
         lambda m: _tool("system.settings", {"page": "airplane mode"}, "Opening Airplane mode in Settings")),
        (r"^(?:change|set|update) (?:my |the )?(?:wallpaper|desktop background|background picture)$",
         lambda m: _tool("system.settings", {"page": "wallpaper"})),
        (r"^make (?:the |my )?(?:cursor|mouse pointer|pointer|mouse) (?:bigger|larger|smaller|easier to see)$|^change (?:my |the )?(?:cursor|pointer) size$",
         lambda m: _tool("system.settings", {"page": "cursor"})),
        (r"^change (?:my |the )?mouse (?:speed|sensitivity)$|^make (?:my |the )?mouse (?:faster|slower)$", lambda m: _tool("system.settings", {"page": "mouse"})),
        (r"^make (?:my |the )?screen (?:brighter|lighter)$|^brighten (?:my |the )?screen$", lambda m: _tool("system.brightness", {"action": "up"})),
        (r"^make (?:my |the )?screen (?:darker|dimmer)$|^dim (?:my |the )?screen$", lambda m: _tool("system.brightness", {"action": "down"})),
        (r"^set (?:my |the )?default (?:speakers?|output|audio(?: device)?) to (.{2,40})$", lambda m: _tool("audio.set_default", {"kind": "output", "name": m.group(1).strip()})),
        (r"^set (?:my |the )?default (?:mic|microphone|input) to (.{2,40})$", lambda m: _tool("audio.set_default", {"kind": "input", "name": m.group(1).strip()})),
        (r"^what (?:version of )?windows (?:version )?(?:do i have|am i (?:on|running)|is this)\??$|^when did (?:i|my pc|my computer) last (?:restart|reboot)\??$",
         lambda m: _tool("system.info", {})),
        (r"^open (?:my |the )?(?:([\w .-]{1,40}?) )?project in (vs ?code|visual studio code|code|explorer|file explorer|cursor)$",
         lambda m: _tool("project.open", {"name": (m.group(1) or "").strip(), "app": m.group(2)})),
        (r"^(?:show me |what'?s )?(?:the )?git status(?: of| for| in)? (?:my |the )?(?:([\w .-]{1,40}?) )?project$|^what (?:changed|have i changed) in (?:my |the )?(?:([\w .-]{1,40}?) )?project(?: today)?\??$",
         lambda m: _tool("project.changes", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:review|check) my (?:([\w .-]{1,40}?) )?(?:code|project)$|^what'?s wrong with my (?:([\w .-]{1,40}?) )?(?:code|project)\??$",
         lambda m: _tool("project.review", {"name": (m.group(1) or m.group(2) or "").strip()})),
        # 'this' = what you've SELECTED (read through UI Automation, never the clipboard): 'copy this into notepad'
        (r"^(?:copy|put|paste|transfer) (?:this|that|(?<=paste )it|the selection|the selected text|what i(?:'ve| have)? (?:selected|highlighted)|"
         r"the highlighted text|what'?s (?:selected|highlighted)) (?:in ?to|into|in|onto|over to|to) (?:the |my |a )?(.{2,80}?)$",
         lambda m: (lambda d: _tool("xfer.copy", {"source": "clipboard" if m.group(0).startswith("paste") else "selection", "what": "", "dest": d})
                    if d else None)(_sel_dest(m.group(1)))),
        # ('read THAT to me' stays "read your last answer" - voice.read_last)
        (r"^(?:read|say|speak)(?: out)? (?:this|the selection|the selected text|what i(?:'ve| have)? (?:selected|highlighted)|the highlighted text)"
         r"(?: (?:to me|out loud|aloud|for me))?$|^what (?:have i|did i) (?:selected|highlighted|select|highlight)$|^what'?s (?:selected|highlighted)$",
         lambda m: _tool("screen.selection", {})),
        (r"^close (?:this|that|it)(?: one| app| program| thing)?$", lambda m: _tool("window.arrange", {"action": "close"})),
        (r"^(?:show(?: me)?|open|read(?: me)?|what'?s on) (?:my |the )?(to ?do|to-do|todo|shopping|grocery|packing|reading|wish|gift|christmas) list\??$",
         lambda m: _tool("lists.show", {"list": m.group(1)})),
        # dates, stopwatch, spelling, units
        (r"^how (?:long|many days|many weeks) (?:is it )?(?:until|till|til|to|before) (.{2,40}?)\??$|^how many days (?:are there )?(?:until|till|left until) (.{2,40}?)\??$",
         lambda m: _tool("date.until", {"date": (m.group(1) or m.group(2)).strip()})),
        (r"^what day (?:of the week )?(?:is|was|will be|does) (.{2,40}?)(?: (?:fall on|be|on))?\??$", lambda m: _date_weekday(m.group(1))),
        (r"^(?:what day is it|what'?s today|what is today|what'?s the day today|what day is today)\??$", lambda m: _tool("system.time", {})),
        (r"^how (?:much time|long) (?:is )?(?:left|remaining) (?:on )?(?:my |the )?timers?\??$|^how much time is left\??$|^how long (?:is )?left on (?:my |the )?timer\??$",
         lambda m: _tool("timer.left", {})),
        (r"^(?:cancel|stop|delete|kill) (?:my |the |all )?(?:my )?timers?$", lambda m: _tool("timer.cancel", {})),
        (r"^(?:check|show(?: me)?|open|what'?s on) (?:my )?calendar(?: today| for today)?\??$", lambda m: _tool("calendar.today", {})),
        (r"^(?:write|draft|compose|start) (?:an? )?(?:new )?e-?mail (?:to|for) ([\w.@+'-]{2,60}(?: [a-z]{2,20})?) (?:saying|that says|telling (?:him|her|them)|to say|about) (.{2,1500})$",
         lambda m: _tool("mail.compose", {"to": m.group(1), "text": m.group(2)})),
        (r"^show (?:me )?the (?:code )?diff$|^(?:show(?: me)?|what) (?:exactly )?(?:what )?(?:code )?changes? (?:did you make|you made)(?: (?:in|to) the (?:code|project))?\??$|^what did you change in the (?:code|project)\??$",
         lambda m: _tool("code.diff", {})),
        (r"^(?:start|begin) (?:a |the )?stopwatch$", lambda m: _tool("clock.stopwatch", {"action": "start"})),
        (r"^(?:stop|pause) (?:the )?stopwatch$", lambda m: _tool("clock.stopwatch", {"action": "stop"})),
        (r"^(?:reset|clear) (?:the )?stopwatch$", lambda m: _tool("clock.stopwatch", {"action": "reset"})),
        (r"^(?:lap|stopwatch lap|lap time)$", lambda m: _tool("clock.stopwatch", {"action": "lap"})),
        (r"^(?:how long has the stopwatch been running|stopwatch(?: time| status)?|what does the stopwatch say)\??$", lambda m: _tool("clock.stopwatch", {"action": "status"})),
        (r"^(?:how do (?:you|i) )?spell ['\"]?([a-z][a-z' -]{0,40}?)['\"]?\??$|^how is ['\"]?([a-z][a-z'-]{0,40})['\"]? spelled\??$",
         lambda m: _tool("text.spell", {"word": m.group(1) or m.group(2)})),
        (r"^how many ([a-z ]{2,25}?) (?:are )?(?:in|per) (?:a |an |one )?([a-z ]{2,25}?)\??$", lambda m: _unit_q(m.group(2), m.group(1))),
        (r"^(?:cancel|delete|remove|clear) (?:all )?(?:of )?my reminders$", lambda m: _tool("reminder.cancel", {"all": True})),
        (r"^(?:cancel|delete|remove) (?:the |my )?reminder (?:about|to|for) (.{2,80}?)$", lambda m: _tool("reminder.cancel", {"text": m.group(1)})),
        (r"^(?:cancel|delete|remove) reminder #?(\d{1,6})$", lambda m: _tool("reminder.cancel", {"id": m.group(1)})),
        (r"^wake me(?: up)? (?:at|by) (.{1,20}?)$", lambda m: _tool("reminder.add", {"when": "at " + m.group(1), "text": "Wake up!"})),
        (r"^(?:which|what) (?:window|app|program) (?:is|am i) (?:in front|active|focused|using|in use)(?: now)?\??$|^what am i (?:using|in) (?:right )?now\??$",
         lambda m: _tool("screen.context", {})),
        (r"^(?:is|why is) (?:my |the )?(" + "|".join(sorted((re.escape(k) for k in _CLOSE_APPS), key=len, reverse=True))
         + r") (?:not responding|responding|frozen|stuck|hanging|hung)\??$", lambda m: _tool("app.responding", {"app": m.group(1)})),
        (r"^(?:is (?:anything|something|any app|an app) (?:frozen|stuck|not responding|hung)|what'?s (?:frozen|not responding)|which apps? (?:is|are) (?:frozen|not responding))\??$",
         lambda m: _tool("app.responding", {})),
        (r"^lock (?:my |the )?(?:screen|computer|pc|laptop) (?:in|after) (\d{1,4}) ?(minutes?|mins?|hours?|hrs?)$",
         lambda m: _tool("system.lock", {"minutes": int(m.group(1)) * (60 if m.group(2).startswith("h") else 1)})),
        (r"^(?:cancel|stop|don'?t do) (?:the )?(?:screen )?lock(?: timer)?$", lambda m: _tool("system.cancel_lock", {})),
        (r"^(?:open|show(?: me)?|go to) (?:the |my )?(display|sound|bluetooth|wi-?fi|network|personali[sz]ation|apps|update|windows update|privacy|storage|notifications?|keyboard|mouse|power|battery|accessibility|text size)(?: settings| setting| options)$|^open (?:the )?settings (?:for|of) (?:the |my )?(display|sound|bluetooth|wi-?fi|network|storage|notifications|keyboard|mouse|power|battery|accessibility)$",
         lambda m: _tool("system.settings", {"page": _settings_page(m.group(1) or m.group(2))})),
        (r"^make (?:the )?text (?:bigger|larger)(?: in windows| on (?:my )?(?:screen|pc))?$|^(?:change|increase) (?:the )?text size$",
         lambda m: _tool("system.settings", {"page": "accessibility"})),
        (r"^(?:switch|change|set) (?:the )?(?:sound|audio|output|speaker)s? (?:to|over to) (?:my |the )?(.{2,40}?)$|^(?:switch|change) to (?:my |the )?(headphones|headset|speakers|earbuds|airpods|monitor speakers|tv)$|^use (?:my |the )?(headphones|headset|speakers|earbuds|airpods) for (?:sound|audio)$",
         lambda m: _tool("audio.set_default", {"kind": "output", "name": (m.group(1) or m.group(2) or m.group(3)).strip()})),
        (r"^(?:force (?:close|quit)|kill|end task(?: for| on)?) (?:the )?(" + "|".join(sorted((re.escape(k) for k in _CLOSE_APPS), key=len, reverse=True))
         + r"|[\w.-]{1,40}\.exe)(?: app| process| program)?$", lambda m: _tool("app.kill", {"name": m.group(1).strip()})),
        (r"^what'?s my wi-?fi(?: network)? called\??$|^(?:which|what) wi-?fi (?:am i|is this pc|is the pc) (?:on|connected to)\??$|^how (?:strong|good) is (?:my |the )?wi-?fi(?: signal)?\??$",
         lambda m: _tool("net.diagnose", {})),
        # everyday file requests by name (computer/fileops.py); file extensions here are never read as web addresses
        (r"^open (?:the |my )?(?:file )?['\"]?([^'\"/\\]{1,150}?\.(?:pdf|docx?|xlsx?|xlsm|pptx?|txt|md|csv|rtf|odt|png|jpe?g|gif|webp|heic|bmp|mp4|mov|mkv|mp3|wav|m4a|zip|json|log|html?))['\"]?$", lambda m: _tool("files.open", {"path": m.group(1)})),
        (r"^(?:open (?:the )?folder (?:where|that has|with) (?:my |the )?['\"]?(.{1,150}?)['\"]?(?: is| in it)?|show me where (?:my |the )?['\"]?(.{1,150}?)['\"]? is|where(?:'s| is| did you put| did i put| did i save) (?:my |the )?['\"]?([^'\"/\\ ]{1,150}?\.[a-z0-9]{1,6})['\"]?)\??$",
         lambda m: _tool("files.reveal", {"path": (m.group(1) or m.group(2) or m.group(3)).strip()})),
        (r"^(?:(?:find|list) (?:all |every )?|show(?: me)? (?:all|every) )(?:my |the |of my )?(excel files|spreadsheets|pdfs|word documents|word files|documents|photos|pictures|images|videos|songs|music files|presentations|powerpoints|zips|zip files|screenshots|\.[a-z0-9]{1,8} files|[a-z0-9]{2,5} files)(?: (?:on|in) (?:my |the )?([a-z][\w ]{1,30}?)(?: folder)?)?$",
         lambda m: _find_kind(m.group(1), m.group(2) or "")),
        (r"^how (?:big|large) is (?:my |the )?(downloads|documents|desktop|pictures|music|videos)(?: folder)?\??$|^how (?:big|large) is (?:my |the )?([a-z][\w .-]{1,60}?) folder\??$",
         lambda m: _tool("files.size", {"folder": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:what'?s|what is|show me what'?s|list what'?s) (?:in|inside) (?:my |the )?['\"]?([^'\"]{1,150}?\.zip)['\"]?\??$",
         lambda m: _tool("files.zip_list", {"path": m.group(1)})),
        (r"^(?:show me |list |what'?s |what is )?(?:what'?s |everything )?(?:in|inside) (?:my |the )?(downloads|documents|desktop|pictures|music|videos)(?: folder)?\??$",
         lambda m: _tool("fs.list", {"path": "~/" + m.group(1).capitalize()})),
        (r"^(?:make|create) (?:a )?(?:copy|duplicate) of (?:my |the )?['\"]?([^'\"/\\]{1,150}?\.[a-z0-9]{1,6})['\"]?$|^duplicate (?:my |the )?['\"]?([^'\"/\\]{1,150}?\.[a-z0-9]{1,6})['\"]?$",
         lambda m: _tool("fs.duplicate", {"path": m.group(1) or m.group(2)})),
        (r"^(?:restore|bring back|recover|undelete) (?:my |the )?['\"]?([^'\"/\\]{1,150}?\.[a-z0-9]{1,6})['\"]?(?: from (?:the )?(?:trash|bin|recycle bin))?$",
         lambda m: _tool("fs.restore", {"name": m.group(1)})),
        (r"^(?:show|list|what'?s in|open)(?: me)? (?:the |your |pakman'?s )?(?:trash|deleted (?:files|things))$|^what (?:have|did) you delete(?:d)?\??$",
         lambda m: _tool("fs.trash_list", {})),
        (r"^(?:open|show(?: me)?) (?:the |my )?(?:recycle|recycling) bin$", lambda m: _tool("app.open_path", {"path": "recycle bin"})),
        (r"^(?:undo (?:the |that |my )?(?:last )?delet(?:e|ion)|bring (?:it|that) back|restore (?:the |what you |what i )?(?:last )?(?:deleted )?(?:file|thing|deleted))$",
         lambda m: _tool("fs.restore", {})),
        (r"^(?:what'?s|what is|show me|find) (?:the |my )?(?:newest|latest|most recent|last) (file|word document|document|pdf|photo|picture|screenshot|spreadsheet|excel file|presentation|powerpoint|video|song|zip)s?(?: (?:on|in) (?:my |the )?([a-z][\w ]{1,30}?)(?: folder)?)?\??$",
         lambda m: _tool("files.newest", {"kind": m.group(1).replace(" file", "") if m.group(1) != "file" else "file", "folder": m.group(2) or ""})),
        (r"^open (?:the |my )?(?:newest|latest|most recent|last) (word document|document|pdf|photo|picture|screenshot|spreadsheet|excel file|presentation|powerpoint|video|song)s?(?: (?:on|in|from) (?:my |the )?([a-z][\w ]{1,30}?)(?: folder)?)?$",
         lambda m: _tool("files.newest", {"kind": m.group(1).replace(" file", ""), "folder": m.group(2) or "", "open": True})),
        (r"^(?:create|make) (?:a |an )?(?:new )?(?:empty )?(?:text )?file (?:called|named) ['\"]?([^'\"/\\]{1,120}?\.[a-z0-9]{1,6})['\"]?(?: (?:on|in) (?:my |the )?(desktop|documents|downloads))?$",
         lambda m: _tool("fs.write", {"path": _named_target(m.group(1), m.group(2)), "content": ""})),
        (r"^(?:add|append|write|put) ['\"]?(.{1,500}?)['\"]? (?:to|on|into|at the end of) (?:my |the )?['\"]?([^'\"/\\ ]{1,120}?\.(?:txt|md|csv|log))['\"]?$",
         lambda m: _tool("fs.append", {"path": m.group(2), "content": m.group(1), "line": True})),
        (r"^what does (?:my |the )?['\"]?([^'\"/\\]{1,120}?\.(?:txt|md|csv|log|json))['\"]? say\??$", lambda m: _tool("fs.read", {"path": m.group(1)})),
        (r"^(?:put|send) (?:my |the |this )?(?:pc|computer|laptop) to sleep$|^sleep (?:my |the |this )?(?:pc|computer|laptop)$",
         lambda m: _tool("system.power", {"action": "suspend"})),
        (r"^(?:move|put|shift) (?:all )?(?:of )?(?:the |my )?(.{2,30}?) (?:from|in|out of) (?:my |the )?([a-z][\w ]{1,30}?)(?: folder)? (?:to|into) (?:my |the )?([a-z][\w ]{1,30}?)(?: folder)?$",
         lambda m: _kind_move(m.group(1), m.group(2), m.group(3))),
        # close an app's windows, checked (winapp/closeapp.py); unknown names keep the older close-by-title rule below
        (r"^(?:close|quit|exit|shut) (?:down )?(?:all |every )?(?:of )?(?:my |the )?(?:open )?(" + "|".join(sorted((re.escape(k) for k in _CLOSE_APPS), key=len, reverse=True))
         + r")(?: app| windows?| program)?(?: (?:for me|now|please))?$",
         lambda m: _tool("app.close_all", {"app": m.group(1)})),
        (r"^(?:unzip|extract|unpack|decompress|open up) (?:the |my |this )?['\"]?([^'\"]{1,200}?\.zip)['\"]?(?: (?:here|for me|please))?$",
         lambda m: _tool("files.unzip", {"path": m.group(1)})),
        (r"^(?:delete|remove|trash|bin|get rid of) (?:the (?:file|folder) |my )?['\"]?([^'\"/\\]{1,200}?\.[a-z0-9]{1,6})['\"]?(?: (?:for me|please))?$",
         lambda m: _tool("fs.delete", {"path": m.group(1)})),
        (r"^(?:what(?:'s| is) the (?:time|local time)|what time is it|what'?s the time|current time|time)(?: right now| now)? in ([a-z][\w .'/-]{1,40}?)(?: right now| now)?\??$",
         lambda m: None if re.search(r"\b(?:and|then|plus)\b", m.group(1)) else _tool("system.time", {"place": m.group(1)})),
        (r"^how much (?:ram|memory)(?: do i have| is| have i got)?(?: free| left| available| used| in use)?(?: on (?:my |this )?(?:pc|computer))?\??$",
         lambda m: _tool("system.info", {})),
        (r"^(?:which|what) (?:apps|programs|things) (?:start|run|open|launch) (?:with windows|when (?:i|my pc|windows) (?:log in|sign in|start|starts|boot|boots)|at (?:startup|boot|login))\??$",
         lambda m: _tool("startup.list", {})),
        # saved website logins (security/logins.py) - the password itself never goes through chat
        (r"^(?:log|sign) (?:me )?(?:in|into|in to|on to|onto) (?:my )?([a-z0-9][a-z0-9.-]*\.[a-z]{2,})(?: account)?(?: as ([^\s]{1,120}))?$",
         lambda m: _tool("web.login", {"url": m.group(1), **({"username": m.group(2)} if m.group(2) else {})})),
        (r"^(?:make|generate|create|give me) (?:a |me a )?(?:new |strong |random |secure )*password for ([a-z0-9][a-z0-9.-]*\.[a-z]{2,})(?: (?:as|for|username|user|with username) ([^\s]{1,120}))$",
         lambda m: _tool("logins.new_password", {"site": m.group(1), "username": m.group(2)})),
        (r"^(?:save|remember|store|keep) (?:my |a |the )?(?:password|login|log-?in)(?: for ([a-z0-9][a-z0-9.-]*\.[a-z]{2,}))?(.*)$",
         lambda m: _tool("logins.how_to_save", {"site": m.group(1) or "", **({"typed_more": True} if m.group(2).strip(" .!?") else {})})),
        (r"^(?:what|which|show(?: me)?|list)(?: my)? (?:passwords|logins|saved logins|saved passwords)(?: (?:have you|do you have|are) saved| do you have)?\??$",
         lambda m: _tool("logins.list", {})),
        (r"^(?:copy|what'?s|what is|tell me|show me|give me) (?:my |the )?(?:password for ([a-z0-9][a-z0-9.-]*\.[a-z]{2,})|([a-z0-9][a-z0-9.-]*\.[a-z]{2,}) password)\??$",
         lambda m: _tool("logins.copy", {"site": m.group(1) or m.group(2)})),
        (r"^(?:check|test) (?:that |whether |if )?you can (?:operate|control|use|drive) (?:my |this )?(?:pc|computer|desktop|windows)\??$|^(?:run )?(?:the )?(?:desktop |pc )?operator self-?test$",
         lambda m: _tool("operator.selftest", {})),
        # everyday file operations by name (computer/filesystem.find_named finds a bare name in your usual folders)
        (r"^rename (?:the (?:file|folder) )?['\"]?([^'\"]{1,200}?\.[a-z0-9]{1,6}|[^'\"]{1,200}? folder)['\"]? (?:to|as) ['\"]?([^'\"/\\]{1,120}?)['\"]?$",
         lambda m: _tool("fs.rename", {"path": re.sub(r"^(?:the|my) | folder$", "", m.group(1)), "new_name": m.group(2)})),
        (r"^(move|copy) (?:the (?:file|folder) )?['\"]?([^'\"]{1,200}?\.[a-z0-9]{1,6})['\"]? (?:to|into) (?:my |the )?['\"]?([^'\"]{1,200}?)['\"]?(?: folder)?$",
         lambda m: _tool("fs.move" if m.group(1) == "move" else "fs.copy", {"src": m.group(2), "dst": m.group(3)})),
        (r"^(?:make|create|write) (?:a |me a )?(?:new )?(?:text )?file (?:called|named) ['\"]?([^'\"/\\]{1,120}?\.[a-z0-9]{1,6})['\"]?(?: (?:in|on) (?:my |the )?([a-z][\w ]{0,40}?)(?: folder)?)? (?:saying|that says|containing|with the text|with) ['\"]?((?:(?!,\s*(?:and\s+)?then\b|\s+and\s+then\b|\s+then\s|;).){1,2000}?)['\"]?$",
         lambda m: _tool("fs.write", {"path": _named_target(m.group(1), m.group(2)), "content": m.group(3)})),
        # edit existing Office files (computer/officeedit.py)
        (r"^(?:in|inside) (.{1,200}?\.(?:docx|pptx)),? (?:replace|change) ['\"]?(.{1,200}?)['\"]? (?:with|to) ['\"]?(.{0,200}?)['\"]?$",
         lambda m: _tool("doc.replace", {"path": m.group(1).strip("'\""), "find": m.group(2), "replace": m.group(3)})),
        (r"^set (?:cell )?([a-z]{1,3}[1-9]\d{0,6}) (?:in|of) (.{1,200}?\.xlsx)(?: on (?:the )?(?:sheet )?['\"]?([^'\"]{1,40}?)['\"]?(?: sheet)?)? to ['\"]?(.{0,200}?)['\"]?$",
         lambda m: _tool("sheet.set_cell", {"path": m.group(2).strip("'\""), "cell": m.group(1).upper(), "value": m.group(4), "sheet": m.group(3) or ""})),
        (r"^(?:add|append|put) (?:a |another |this |the )?(?:new )?(?:row|line|entry)(?: of)? ['\"]?(.{1,500}?)['\"]? (?:to|in|into|at the (?:bottom|end) of) (?:my |the )?(.{1,200}?\.xlsx)(?: on (?:the )?(?:sheet )?['\"]?([^'\"]{1,40}?)['\"]?(?: sheet)?)?$",
         lambda m: _tool("sheet.add_row", {"path": m.group(2).strip("'\""), "values": m.group(1), "sheet": m.group(3) or ""})),
        (r"^(?:add|append) (?:to|in|into) (?:my |the )?(.{1,200}?\.xlsx):? ['\"]?(.{1,500}?)['\"]?$",
         lambda m: _tool("sheet.add_row", {"path": m.group(1).strip("'\""), "values": m.group(2), "sheet": ""})),
        (r"^(?:what'?s in|show(?: me)?|read|open and read|look at) (?:my |the )?(.{1,200}?\.xlsx)(?: (?:sheet|on (?:the )?sheet) ['\"]?([^'\"]{1,40}?)['\"]?)?\??$",
         lambda m: _tool("sheet.read", {"path": m.group(1).strip("'\""), "sheet": m.group(2) or ""})),
        (r"^(?:add|insert|put) (?:a |another |one more )?(?:new )?slide (?:to|in|into|at the end of) (?:my |the )?(.{1,200}?\.pptx)(?: after slide (\d{1,3}))?(?: (?:called|titled|named|with the title)) ['\"]?(.{1,200}?)['\"]?(?:(?: with| saying|:) (?:bullets? |points? )?['\"]?(.{1,2000}?)['\"]?)?$",
         lambda m: _tool("slides.add", {"path": m.group(1).strip("'\""), "title": m.group(3), "bullets": m.group(4) or "",
                                        **({"after": m.group(2)} if m.group(2) else {})})),
        (r"^(?:what are the|list the|show(?: me)? the) slides? (?:in|of) (?:my |the )?(.{1,200}?\.pptx)\??$|^what'?s in (?:my |the )?(.{1,200}?\.pptx)\??$",
         lambda m: _tool("slides.list", {"path": (m.group(1) or m.group(2)).strip("'\"")})),
        # dialogs blocking the app in front (winapp/dialogs.py)
        (r"^(?:what (?:does|did) (?:the|this|that) (?:dialog|pop-?up|message box|box|window) say|what'?s (?:this|that|the) (?:dialog|pop-?up|message box)(?: saying| about)?|read (?:the|this|that) (?:dialog|pop-?up|message box)|is there a (?:dialog|pop-?up) open)\??$",
         lambda m: _tool("dialog.read", {})),
        (r"^(?:press|click|choose|hit|pick|select) ['\"]?(.{1,40}?)['\"]? (?:in|on) (?:the|this|that) (?:dialog|pop-?up|message box)$",
         lambda m: _tool("dialog.answer", {"button": m.group(1)})),
        # wake this PC from sleep (winapp/waketimer.py, blueprint 118)
        (r"^(?:wake (?:up )?(?:my |the |this )?(?:pc|computer|laptop)(?: up)?|set (?:a )?wake (?:timer|time|up time)(?: for)?|turn (?:my |the )?(?:pc|computer) on) (?:at |for )?((?:tomorrow |today )?(?:at )?\d{1,2}(?::\d{2})?\s*(?:am|pm)?|\d{4}-\d{2}-\d{2}[ t]\d{1,2}:\d{2})$",
         lambda m: _tool("power.wake_at", {"time": m.group(1).strip()})),
        (r"^(?:cancel|remove|delete) (?:the |my )?wake (?:timer|time|up)s?$", lambda m: _tool("power.wake_cancel", {})),
        (r"^(?:list|show|what are)(?: me)? (?:the |my )?wake (?:timers|times)$", lambda m: _tool("power.wake_list", {})),
        # DNS records (winapp/dnsrecords.py, blueprint 427) - before research/lookup rules
        (r"^(?:(?:what are|show(?: me)?|list|look up|get|check|find)(?: the)? )?(a|aaaa|mx|txt|ns|cname|soa|srv|caa|dns|name ?server) records? (?:for|of|on) ([a-z0-9.-]+\.[a-z]{2,})\??$",
         lambda m: _tool("net.dns", {"domain": m.group(2), "type": {"dns": "all", "name server": "NS", "nameserver": "NS"}.get(m.group(1), m.group(1).upper())})),
        (r"^(?:nslookup|dig|dns lookup|resolve) ([a-z0-9.-]+\.[a-z]{2,})$", lambda m: _tool("net.dns", {"domain": m.group(1), "type": "all"})),
        (r"^(un)?pin (?:my )?note (?:number |#)?(\d+)(?: to the top)?$", lambda m: _tool("note.pin", {"id": m.group(2), "on": not m.group(1)})),
        # bulk rename undo (blueprint 352) - before the generic "undo" rules
        (r"^(?:please )?(?:undo|revert|reverse) (?:the |that |my |last )?(?:bulk |batch )?renam(?:e|ing)(?: of (?:the |those )?files)?$|^put (?:the )?(?:file )?names back$",
         lambda m: _tool("fs.undo_rename", {})),
        # website rules: "unblock X for pakman" is a site, not an app (before control.allow_app)
        (r"^(?:unblock|allow) ([a-z0-9][a-z0-9.-]*\.[a-z]{2,}) (?:for (?:pakman|you)|in pakman)$", lambda m: _tool("sites.unblock", {"domain": m.group(1)})),
        # Windows privacy switches for the mic/camera (blueprint 62): read-only, before the microphone-fixing rules
        # (camera questions stay with camera.list, which also says who is using the camera)
        (r"^(?:is |are )?(?:windows |my (?:privacy )?settings? |privacy settings? )?(?:blocking|blocked from) (?:my |the )?(?:mic|microphone)s?$"
         r"|^(?:is |are )?(?:my |the )?(?:mic|microphone)s? blocked(?: by (?:windows|privacy(?: settings)?))?$"
         r"|^(?:check |show )?(?:my |the )?(?:mic|microphone) (?:privacy|permissions?)(?: settings?)?$",
         lambda m: _tool("mic.privacy", {})),
        # "remind me about X when I'm back" is presence (blueprint 484), not a clock time: before the reminder rules
        (r"^(?:tell me|remind me(?: about| to)? (.+?)) when i(?:'m| am| get)? (?:come )?back(?: (?:to|at) (?:my |the )?(?:pc|computer|desk))?$",
         lambda m: _tool("watch.when", {"what": "back", **({"target": m.group(1).strip()} if m.group(1) else {})})),
        # "run a virus scan" used to go to the TERMINAL as the command "a virus scan". Pakman's own file scan (not Defender's).
        (r"^(?:run|do|start)(?: a)? (?:virus|malware) scan$|^scan (?:my |the )?(?:pc|computer|laptop|files)(?: for (?:viruses|malware))?$|^(?:virus|malware) scan$",
         lambda m: _tool("security.scan_files", {}, "Scanning your folders for suspicious files (Pakman's own check - Windows Defender runs separately)")),
        (r"^(?:turn|put|change) (?:the )?volume (?:to|at) (\d{1,3})(?:%| percent)?$", lambda m: _tool("system.volume", {"action": "set", "level": m.group(1)})),
        # 'turn the volume down to 20' names the level: set it (was: just 'down')
        (r"^(?:turn|put|bring|set) (?:the )?(?:volume|sound) (?:down|up) to (\d{1,3})(?:%| percent)?$|^(?:turn|bring) (?:it|the volume) (?:down|up) to (\d{1,3})(?:%| percent)?$",
         lambda m: _tool("system.volume", {"action": "set", "level": m.group(1) or m.group(2)})),
        # 'write a note saying buy milk and save it to my desktop' is a FILE on the Desktop, not a note with that whole sentence
        (r"^(?:write|make|create) (?:a |me a )?(?:note|text file|file) (?:saying|that says|with) (.+?),? (?:and|then) (?:save|put) it (?:on|to|in) (?:my |the )?(desktop|documents|downloads)(?: as ([\w .-]{1,60}?\.(?:txt|md)))?$",
         lambda m: _tool("fs.write", {"path": f"~/{m.group(2).capitalize()}/{(m.group(3) or 'note.txt').strip()}", "content": m.group(1).strip()})),
        (r"^(?:create|make|start) (?:a |an )?(?:new )?(?:blank )?(?:excel )?(?:spreadsheet|sheet|workbook)(?: called| named) ([\w .,'-]{1,60}?)"
         r"(?: (?:on|in) (?:my |the )?(desktop|documents|downloads))?(?: with (?:the )?(?:columns? )?(.{2,200}))?$",
         lambda m: _tool("sheet.create", {"path": f"~/{(m.group(2) or 'documents').capitalize()}/{m.group(1).strip()}.xlsx",
                                          **({"columns": m.group(3).strip()} if m.group(3) else {})})),
        # 'create a new word document called meeting notes': a real .docx in Documents (then you can open it)
        (r"^(?:create|make|start) (?:a )?(?:new )?(?:blank )?(word|excel)? ?(?:doc|document|file|spreadsheet|sheet)(?: called| named) ([\w .,'-]{1,60}?)(?: (?:on|in) (?:my |the )?(desktop|documents|downloads))?$",
         lambda m: (_tool("doc.create", {"path": f"~/{(m.group(3) or 'documents').capitalize()}/{m.group(2).strip()}.docx", "content": "",
                                         "title": m.group(2).strip()}) if (m.group(1) or "word") == "word" and "spreadsheet" not in m.group(0)
                    and "sheet" not in m.group(0) else None)),
        (r"^what (?:programs|apps|applications) (?:start|run|open|launch) (?:with windows|at (?:start ?up|login|boot))\??$|^(?:show|list)(?: me)? (?:my )?start ?up (?:apps|programs)$",
         lambda m: _tool("startup.list", {})),
        (r"^what(?:'s| is) my (?:graphics card|gpu|video card)\??$|^what (?:graphics card|gpu) do i have\??$", lambda m: _tool("hardware.check", {})),
        (r"^what (?:speakers?|headphones?|microphones?|mics?|audio devices?) (?:am i using|do i have|are (?:connected|plugged in))\??$",
         lambda m: _tool("audio.devices", {})),
        (r"^(?:start|begin|turn on|resume) listening$|^(?:turn on|switch on) (?:the |your )?(?:mic|microphone)$", lambda m: _tool("voice.listen", {"on": "true"})),
        (r"^(?:stop|quit) listening(?: to me)?$|^(?:turn off|switch off|mute) (?:the |your )?(?:mic|microphone)$", lambda m: _tool("voice.listen", {"on": "false"})),
        (r"^(?:mute yourself|don'?t talk|stop speaking (?:out loud|aloud)|text only|answer (?:on screen|in text) only)$", lambda m: _tool("voice.quiet", {"on": "true"})),
        (r"^(?:start|begin|do)(?: a| me a)? (?:pomodoro|focus session|study session)(?: (?:for )?(\d{1,3}) ?(?:min(?:ute)?s?))?$",
         lambda m: _tool("focus.start", {"minutes": int(m.group(1) or 25), "label": "", "study": "study" in m.group(0)})),
        (r"^(?:what(?:'s| is) )?the (?:derivative|differential) of (.+?)(?: at x ?= ?(-?[\d.]+))?\??$|^(?:differentiate|derive) (.+)$",
         lambda m: _tool("math.derive", {"expression": (m.group(1) or m.group(3)).strip(), **({"at": m.group(2)} if m.group(2) else {})})),
        (r"^(?:find|show|list)(?: me)? (?:the )?(?:files|documents) (?:i|that i|i've) (?:edited|changed|worked on|saved|modified)(?: (today|yesterday|this week))?$|^show (?:me )?(?:my )?recent files$",
         lambda m: _tool("files.recent", {"folder": "documents", "days": {"yesterday": 2, "this week": 7}.get(m.group(1) or "", 1)})),
        (r"^(?:open|show)(?: me)? my (?:latest|last|newest|most recent) screenshot$", lambda m: _tool("files.recent", {"folder": "pictures", "days": 7, "kind": "screenshot"})),
        (r"^(?:read|show|check)(?: me)? (?:my )?(?:unread|new|latest) (?:e-?mails?|mail)$", lambda m: _tool("mail.unread", {})),
        (r"^(?:what|which|show|list)(?: are)? (?:my )?reminders(?: do i have)?\??$|^what reminders do i have\??$", lambda m: _tool("reminder.list", {})),
        (r"^what(?:'s| is) my next (?:meeting|event|appointment|class)\??$|^when(?:'s| is) my next (?:meeting|event|appointment)\??$",
         lambda m: _tool("calendar.upcoming", {"days": 7})),
        (r"^(?:set|make) (?:an? )?alarm (?:for|at) (.+)$", lambda m: _tool("reminder.add", {"when": "at " + m.group(1).strip(), "text": "Alarm"})),
        # owner's vision list: "Check my projects and tell me what needs attention", "Check my computer's performance",
        # "Clean up unnecessary files", "Research this topic and prepare a report", "Open my development environment"
        (r"^(?:how good is|rate|grade|score) (?:my |the |this )?(?:code|project|repo)(?: (?:for|in|of) (?:my |the )?([\w .'-]+?)(?: project)?)?\??$|"
         r"^(?:give me |show me |make )?(?:a )?(?:code )?quality (?:scorecard|report|score)(?: (?:for|of) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?$",
         lambda m: _tool("project.quality", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:write|make|give me|prepare) (?:a |the )?(?:handoff|hand-off|handover)(?: notes?)?(?: (?:for|on) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?$|"
         r"^where (?:am i|are we|did i leave off|did we leave off) (?:with|on|in) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?\??$",
         lambda m: _tool("project.handoff", {"name": (m.group(1) or m.group(2) or "").strip()})),
        # where memories came from (core/memory.py source, blueprint 276)
        (r"^where (?:do|did) (?:your|you get your|all your) memories (?:come from|from)\??$|^(?:show|list)(?: me)? (?:your |my )?memory sources$|"
         r"^where did you learn (?:all )?(?:that|this|these things|what you know about me)\??$",
         lambda m: _tool("memory.sources", {})),
        (r"^forget (?:everything|all(?: the things)?|anything) (?:you )?(?:learned|learnt|picked up|got|remember) from (.{2,80})$",
         lambda m: _tool("memory.forget_source", {"source": m.group(1).strip(" '\"")})),
        # menus by path (winapp/uia.py menu): "click File > Save As"
        (r"^(?:use|open|click|choose|pick|select|go to)(?: the)?(?: menu(?: item)?)?:? ['\"]?([^>→'\"]{1,40}(?:\s*(?:>|→)\s*[^>→'\"]{1,60}?){1,5})['\"]?"
         r"(?: in (?:the )?(.+?)(?: window)?)?$",
         lambda m: _tool("ui.menu", {"path": m.group(1).strip(), **({"window": m.group(2).strip()} if m.group(2) else {})})),
        # recommendations from stated preferences (intel/mediarec.py)
        (r"^(?:recommend|suggest)(?: me)?(?: (?:a|an|some|something|a good|some good))? ?(movie|film|show|series|tv show|song|songs|music|album|artist|book|books|game|games|podcast|podcasts|anime)s?"
         r"(?: to (?:watch|listen to|read|play))?(?: (?:tonight|today|this weekend))?(?: (?:that(?:'s| is)|for when i'm|for) (.+))?$|"
         r"^what (?:should|could|can) i (watch|listen to|read|play)(?: next| tonight| now| today| this weekend)?(?: (?:that(?:'s| is)|for when i'm|for) (.+))?\??$",
         lambda m: _tool("media.recommend", {"kind": {"watch": "watch", "listen to": "music", "read": "book", "play": "game",
                                                      "tv show": "show"}.get((m.group(1) or m.group(3) or "").lower(), (m.group(1) or m.group(3) or "").lower()),
                                             "mood": (m.group(2) or m.group(4) or "").strip()})),
        # QR codes (util_qr.py); reading one stays eyes.codes ("scan the qr code")
        (r"^(?:make|create|generate|give me|show)(?: me)? (?:a )?(?:wi-?fi )?qr(?: code)? (?:for|to join) (?:my |the )?wi-?fi(?: network)?(?: (?:called|named) )?\s*['\"]?([^'\"]+?)['\"]?"
         r"(?:,? (?:with )?(?:the )?password(?: is)?:? ?['\"]?(\S+?)['\"]?)?$",
         lambda m: _tool("qr.make", {"ssid": m.group(1).strip(), "password": (m.group(2) or "").strip(),
                                     "security": "WPA" if m.group(2) else "open"})),
        (r"^(?:make|create|generate|give me|show)(?: me)? (?:a )?qr(?: code)? (?:for|of|with|that says|linking to|to)\s+(.+)$",
         lambda m: _tool("qr.make", {"text": m.group(1).strip()}) if not re.match(r"^(?:my |the )?wi-?fi\b", m.group(1).strip(), re.I) else None),
        # presentations (intel/slides.py); "presentation mode" scenes stay separate
        (r"^(?:make|create|draft|write|build|prepare|put together)(?: me)? (?:a |an )?(?:(\d{1,3})[- ]minute )?(?:powerpoint|presentation|slide ?deck|slides|deck|talk)"
         r"(?: (?:about|on|for)) (.+?)(?: for (?:an? |the |my )?([\w ]+?(?:class|team|meeting|students|managers|investors|customers|audience|kids|parents|board|clients)))?"
         r"(?:,? (?:about |around )?(\d{1,3}) ?min(?:ute)?s?(?: long)?)?$",
         lambda m: _tool("slides.draft", {"topic": m.group(2).strip(), "minutes": m.group(1) or m.group(4) or "10",
                                          "audience": re.sub(r"^(?:an?|the|my) ", "", (m.group(3) or "").strip())})),
        (r"^(?:turn|make|convert) (?:this|my|the) outline(?: in)?to (?:a )?(?:powerpoint|presentation|slides|deck)(?:[:\n]\s*([\s\S]+))?$",
         lambda m: _tool("slides.from_outline", {"text": (m.group(1) or "").strip()}) if m.group(1) else None),
        # build the project / installer (dev/buildrun.py)
        (r"^(?:build|compile|package)(?: (?:my|the|this))? (?:app|project|code|program|release)(?: (?!and )(?:called |named )?([\w .'-]+?))?(?: and (?:the |its |an )?(installer))?$|"
         r"^(?:build|make|create)(?: (?:my|the|a|an|its))? (installer|setup(?: file)?)(?: for (?:my |the |this )?([\w .'-]+?)(?: project| app)?)?$|"
         r"^(?:build|compile) ([\w.'-]+) (?:project|app)$",
         lambda m: _tool("project.build", {"name": (m.group(1) or m.group(4) or m.group(5) or "").strip(),
                                           "installer": "true" if (m.group(2) or m.group(3)) else "false"})),
        (r"^(?:do i|does (?:my |the |this )?([\w .'-]+?)) need (?:a |to )?(?:re-?build|build)(?:ing)?(?: (?:my |the |this )?([\w .'-]+?)(?: project| app)?)?\??$|"
         r"^is (?:my |the )?build (?:up to date|current|stale|out of date)\??$",
         lambda m: _tool("project.needs_build", {"name": (m.group(1) or m.group(2) or "").strip()})),
        # GitHub Actions (dev/ci.py)
        (r"^(?:how(?:'s| is)|check|what(?:'s| is)(?: the)?(?: status of)?|did) (?:the |my )?(?:ci|build|github actions|actions|pipeline|workflow)(?: run)?(?: for (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?(?: (?:pass|passing|go|doing|status|green))?\??$|"
         r"^(?:did|has) (?:my |the )?(?:(?:windows )?(?:ci|build)|(?:windows )?tests? on github|windows tests?) (?:pass|passed|finish|finished|fail|failed)(?: (?:for|on) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?\??$|"
         r"^is (?:my |the )?(?:ci|build) (?:green|red|passing|failing|done)\??$",
         lambda m: _tool("ci.status", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:why did|why is) (?:the |my )?(?:ci|build|workflow)(?: run)? (?:fail|failing|red)(?:ed)?(?: (?:for|on) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?\??$|"
         r"^(?:show|get)(?: me)? (?:the )?(?:ci|build) (?:log|error|failure)s?(?: (?:for|of) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?$",
         lambda m: _tool("ci.log", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:re-?run|retry|restart) (?:the )?(?:failed |failing )?(?:ci|build|jobs|workflow|checks)(?: (?:for|on) (?:my |the |this )?([\w .'-]+?)(?: project| repo)?)?$",
         lambda m: _tool("ci.rerun", {"name": (m.group(1) or "").strip()})),
        (r"^(?:review|check|look over) (?:my |the )?(?:uncommitted |latest |code )?changes(?: (?:in|to|for) (?:my |the |this )?([\w .'-]+?)(?: project| repo| code)?)?$|"
         r"^is (?:it|this|my code) safe to commit\??$|^what did i change(?: in (?:my |the )?([\w .'-]+?)(?: project| repo)?)?\??$",
         lambda m: _tool("project.changes", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:check|review|look (?:at|over))(?: on)? (?:all )?my projects(?:,? and tell me what needs (?:attention|work|fixing|doing))?$|"
         r"^(?:which|what) (?:of )?my projects need (?:attention|work|fixing)\??$|^what needs (?:attention|work) in my projects\??$",
         lambda m: _tool("project.review", {})),
        (r"^(?:check|review)(?: on)? (?:my |the )([\w .'-]+?) project$", lambda m: _tool("project.review", {"name": m.group(1).strip()})),
        (r"^(?:help me )?(?:prep(?:are)?|get (?:me )?ready) (?:me )?for (?:my |the )?(?:next )?(?:meeting|call)(?: (?:with|about|on) ([\w .'-]+?))?$|"
         r"^(?:help me )?(?:prep(?:are)?|get (?:me )?ready) (?:me )?for (?:my |the )?([\w .'-]+?) (?:meeting|call)$|^what(?:'s| is) my next meeting about\??$",
         lambda m: _tool("meeting.prep", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:am i|are we) (?:free|available|busy) (.+?)\??$|^(?:do i have|have i got) (?:anything|something|plans) (?:on )?(.+?)\??$|"
         r"^is (.+?) free (?:on my calendar|for me)\??$|^(?:can i|could i) (?:fit|book|schedule) (?:a |an )?(?:meeting|call|appointment|something) (.+?)\??$",
         lambda m: _tool("calendar.free", {"when": next(g for g in m.groups() if g)}) if re.search(r"\d|noon|midnight", next(g for g in m.groups() if g)) else None),
        (r"^(?:add|put|turn) (?:the |my )?study (?:plan|sessions)(?: in| into| as)? (?:as )?reminders$|^remind me (?:to study|of the study (?:plan|sessions))(?: as planned)?$",
         lambda m: _tool("study.plan", {"remind": "true"})),
        (r"^(?:make|build|create|give me|plan|help me (?:make|build|plan))(?: me)? (?:a |my )?study (?:plan|schedule)(?: for (?:this|the) week)?$|"
         r"^when should i (?:study|do my homework)\??$|^help me plan (?:my )?(?:studying|homework)$",
         lambda m: _tool("study.plan", {})),
        (r"^(?:i think )?(?:i(?:'ve| have) been|i got|i'm being|my (?:pc|computer|laptop|account) (?:has been|was|is|got)(?: being)?) hacked\??!?$|"
         r"^(?:is|was) my (?:pc|computer|laptop) (?:hacked|compromised)\??$|^(?:check|find out) if (?:i(?:'ve| have) been|my (?:pc|computer) (?:has been|was|is)) hacked$|"
         r"^(?:someone|somebody) (?:is|has been|was) (?:in|inside|on|controlling) my (?:pc|computer|laptop)\??!?$",
         lambda m: _tool("security.incident", {})),
        (r"^(?:check|show|what(?:'s| is| are))(?: me)? (?:my |the )?proxy(?: settings?| config(?:uration)?)?\??$|^am i (?:using|behind) a proxy\??$|^is (?:there )?a proxy (?:set|on|enabled)\??$",
         lambda m: _tool("net.proxy", {})),
        (r"^(?:cite|make (?:a |me a )?citation (?:for|of)|reference|give me (?:a |an )?(?:apa|mla|harvard)? ?(?:citation|reference) for) (https?://\S+)(?: (?:in|as) (apa|mla|harvard)(?: style| format)?)?$|"
         r"^(?:cite|reference) (https?://\S+) (apa|mla|harvard)$",
         lambda m: _tool("cite.make", {"url": m.group(1) or m.group(3), **({"style": (m.group(2) or m.group(4)).lower()} if (m.group(2) or m.group(4)) else {})})),
        # browser history, opt-in (computer/browserhistory.py)
        (r"^(?:let (?:pakman|yourself|you) (?:read|see|look (?:at|in)|search)|turn on|enable|allow) (?:my )?(?:browser|browsing|web) history(?: access)?$",
         lambda m: _tool("browser.history_access", {"on": "true"})),
        (r"^(?:stop reading|don'?t read|turn off|disable) (?:my )?(?:browser|browsing|web) history(?: access)?$",
         lambda m: _tool("browser.history_access", {"on": "false"})),
        (r"^(?:search|look (?:in|through)|check) my (?:browser |browsing |web )?history for (.+)$|^find (.+?) in my (?:browser |browsing |web )?history$",
         lambda m: _tool("browser.history", {"query": (m.group(1) or m.group(2)).strip()})),
        (r"^what was (?:that|the) (?:page|site|article|video|link)(?: about| on| for)? (.+?) (?:i|that i) (?:looked at|visited|was (?:on|reading|looking at)|read|watched)(?: (yesterday|today|last week|this week))?\??$",
         lambda m: _tool("browser.history", {"query": m.group(1).strip(), **({"days": "2"} if m.group(2) in ("yesterday", "today") else {})})),
        (r"^(?:what|which) (?:hardware|devices?) (?:is|are|has been) (?:proven|verified|tested|working)(?: on (?:my|this) (?:pc|computer))?\??$|"
         r"^(?:show|give me)(?: me)? (?:the |my )?hardware (?:matrix|test results|checklist)$|^is my (?:hardware|mic(?:rophone)? and speakers?) (?:tested|verified)\??$",
         lambda m: _tool("hardware.matrix", {})),
        # taskbar and system tray (winapp/shelltray.py)
        (r"^what(?:'s| is)(?: on| in)? (?:my |the )?(?:taskbar|system tray|tray|notification area)\??$|^(?:show|list)(?: me)? (?:the |my )?(?:taskbar|tray) (?:icons|items|apps)$",
         lambda m: _tool("taskbar.items", {})),
        (r"^(?:click|open|press) (?:the )?(.+?) (?:icon |button )?(?:in|on) (?:the |my )?(?:taskbar|system tray|tray|notification area)$|^click (?:on )?show hidden icons$",
         lambda m: _tool("taskbar.click", {"name": (m.group(1) or "Show hidden icons").strip()})),
        # per-app input permissions (winapp/apppolicy.py)
        (r"^(?:which|what) apps (?:can|may) (?:you|pakman) (?:control|type (?:in|into)|click(?: in)?)\??$|^(?:show|list) (?:the )?(?:app permissions|blocked apps)$",
         lambda m: _tool("control.apps", {})),
        (r"^(?:don'?t|do not|never) (?:let (?:pakman|yourself) )?(?:control|type (?:in|into)|click (?:in|on)|touch) ([\w .+-]+?)(?: again| any more| anymore)?$|"
         r"^block (?:pakman|yourself) from (?:controlling |using )?([\w .+-]+?)$",
         lambda m: _tool("control.block_app", {"app": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:allow|let) (?:pakman|yourself) (?:to )?(?:control|use|type (?:in|into)|click (?:in|on)) ([\w .+-]+?)(?: again)?$|^unblock ([\w .+-]+?) for pakman$",
         lambda m: _tool("control.allow_app", {"app": (m.group(1) or m.group(2)).strip()})),
        # Nmap for in-scope targets (winapp/nmapscan.py); "what ports are open" (this PC) and "what's on my network" stay as they were
        (r"^(?:(?:nmap|port ?scan|scan(?: the)? ports (?:on|of)) ((?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?|localhost|[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9][a-z0-9\-]*)+)|scan ((?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?|localhost))(?: for (open ports|services|versions|devices))?(?: (?:on )?ports? ([\d,\- ]+))?$|"
         r"^(?:what|which) (?:ports are open|services are running|is running) on ((?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?|localhost|[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9][a-z0-9\-]*)+)$|^(?:nmap|port ?scan) (?:my|the) (?:network|lan|subnet)(?: for (devices|services))?$",
         lambda m: (lambda tgt, kind, ports: _tool("network.scan", {"target": tgt, "type": kind,
                                                                    **({"ports": ports.replace(" ", "")} if ports else {})}) if tgt or kind else None)(
             m.group(1) or m.group(2) or m.group(5) or ("" if not re.search(r"network|lan|subnet", m.group(0), re.I) else "my network"),
             ("services" if re.search(r"services|versions|running", (m.group(3) or "") + (m.group(6) or "") + m.group(0), re.I) else
              "devices" if re.search(r"devices", (m.group(3) or "") + (m.group(6) or ""), re.I) else "quick"),
             (m.group(4) or "").strip())),
        (r"^(?:authori[sz]e|allow|add) ((?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?|localhost|[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9][a-z0-9\-]*)+) (?:for (?:nmap |port )?scanning|to (?:my|the) (?:nmap |port )?scan list)$",
         lambda m: _tool("scan.authorize", {"target": m.group(1)})),
        (r"^(?:remove|take|delete) ((?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?|localhost|[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9][a-z0-9\-]*)+) (?:off|from) (?:my|the) (?:nmap |port )?scan list$",
         lambda m: _tool("scan.unauthorize", {"target": m.group(1)})),
        (r"^(?:what|which hosts) (?:can|may|are) you (?:allowed to )?scan$|^(?:show|list)(?: me)? (?:my|the) (?:nmap |port )?scan list$",
         lambda m: _tool("scan.authorized", {})),
        # read charts/tables/diagrams into data with uncertainty (intel/readvisual.py)
        (r"^(?:read|extract|copy|get|pull)(?: me)?(?: the)?(?: data| numbers| values)?(?: from| out of| off)? (?:this|that|the) (chart|graph|table|diagram|flowchart|spreadsheet|plot)(?: (?:on|from) (?:my |the )?screen)?(?: for me)?$|"
         r"^what (?:does|do) (?:this|that|the) (chart|graph|table|diagram|flowchart|plot)(?: on (?:my |the )?screen)? (?:say|show|mean)\??$|"
         r"^(?:turn|convert) (?:this|that|the) (chart|graph|table)(?: on (?:my |the )?screen)? into (?:data|numbers|a table)$",
         lambda m: _tool("eyes.read", {"kind": {"graph": "chart", "plot": "chart", "flowchart": "diagram", "spreadsheet": "table"}.get(
             (m.group(1) or m.group(2) or m.group(3)).lower(), (m.group(1) or m.group(2) or m.group(3)).lower())})),
        # hash reputation (security/hashrep.py): before file.check, which answers "is this file safe" locally
        (r"^(?:is|check if|check whether) ([0-9a-f]{32}|[0-9a-f]{40}|[0-9a-f]{64}) (?:a )?(?:known )?(?:malware|malicious|bad|safe|clean)$|"
         r"^(?:check|look ?up|virustotal|vt)(?: the)?(?: reputation of| hash)? ([0-9a-f]{32}|[0-9a-f]{40}|[0-9a-f]{64})$|"
         r"^(?:check the reputation of|virus ?total|look up the hash of|is) (.+?\.[a-z0-9]{2,5})(?: (?:known )?(?:malware|malicious|on virustotal))?$",
         lambda m: (lambda t: _tool("file.reputation", {"target": t}) if t else None)(
             (m.group(1) or m.group(2) or (m.group(3) if re.search(r"(?:reputation|virus ?total|hash of|malware|malicious)", m.group(0), re.I) else "") or "").strip())),
        # public IP, RDAP/WHOIS, ASN (intel/netlookup.py); "what's my ip" stays the local address
        (r"^(?:what(?:'s| is) )?my (?:public|external|internet|outside|wan) ip(?: address)?$|^what ip (?:does|do) (?:the internet|websites) see(?: for me)?$|"
         r"^where does my ip (?:say|show|put) (?:i am|i'm|me)$",
         lambda m: _tool("net.public_ip", {})),
        (r"^(?:look ?up|lookup|who owns|whois|where is|info on|information (?:on|about)|check)(?: the)?(?: ip)?(?: address)? "
         r"((?:\d{1,3}\.){3}\d{1,3}|[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7})$",
         lambda m: _tool("ip.info", {"ip": m.group(1)})),
        (r"^(?:whois|rdap|who registered|who owns the domain|when does|registration (?:info|details) for|domain info(?:rmation)? for|look ?up the domain)\s+"
         r"((?:[a-z0-9\-]+\.)+[a-z]{2,63})(?: expire)?$",
         lambda m: _tool("domain.info", {"domain": m.group(1)})),
        (r"^(?:who (?:runs|owns|is)|look ?up|whois|info on)\s+(as ?\d{1,10})$",
         lambda m: _tool("asn.info", {"asn": m.group(1).replace(" ", "")})),
        # packet captures and Wireshark filters (winapp/pcapread.py, wsfilter.py, tshark.py)
        (r"^(?:summari[sz]e|analy[sz]e|read|check|what(?:'s| is) in)(?: me)? (?:this |the |my )?(?:packet )?(?:capture|pcap|pcapng|wireshark capture|trace)(?: file)?:? "
         r"(\S+\.(?:pcapng|pcap|cap))(?: (?:with|using|filtered by)(?: the)?(?: filter)?:? (.+))?$|"
         r"^(?:summari[sz]e|analy[sz]e) (\S+\.(?:pcapng|pcap|cap))(?: (?:with|using|filtered by)(?: the)?(?: filter)?:? (.+))?$",
         lambda m: _tool("capture.summary", {"path": m.group(1) or m.group(3), "filter": (m.group(2) or m.group(4) or "").strip()})),
        (r"^(?:is|check|check if|check whether) (?:wireshark|tshark|npcap) (?:is )?installed$|^can you capture (?:network )?(?:packets|traffic)$|"
         r"^(?:list|show)(?: me)? (?:the )?(?:capture|wireshark|tshark) (?:adapters|interfaces)$",
         lambda m: _tool("capture.status", {})),
        (r"^(?:capture|record|sniff) (?:the |my )?(?:network )?(?:packets|traffic)(?: for (\d+) ?(seconds?|secs?|s|minutes?|mins?|m))?"
         r"(?: on (?:the |my )?([\w\- ]+?))?(?: for (\d+) ?(seconds?|secs?|s|minutes?|mins?|m))?$",
         lambda m: _tool("capture.start", {"interface": (m.group(3) or "").strip(),
                                           "seconds": (lambda n, u: int(n) * (60 if u and u.startswith("m") else 1) if n else 30)(
                                               m.group(1) or m.group(4), m.group(2) or m.group(5))})),
        (r"^(?:check|validate|verify|is) (?:this |my |the )?(?:wireshark |display )filter(?: right| valid| ok| okay| correct)?:? (.+)$",
         lambda m: _tool("wireshark.check", {"filter": m.group(1).strip()})),
        (r"^save (?:this |the )?(?:wireshark |display )?filter:? (.+?) as ['\"]?(.+?)['\"]?$",
         lambda m: _tool("wireshark.save", {"filter": m.group(1).strip(), "name": m.group(2).strip()})),
        (r"^(?:list|show)(?: me)? (?:my |the )?(?:saved )?(?:wireshark |display )filters$|^my (?:saved )?(?:wireshark |display )filters$",
         lambda m: _tool("wireshark.filters", {})),
        (r"^(?:delete|remove|forget) (?:my |the )?(?:saved )?(?:wireshark |display )filter:? ['\"]?(.+?)['\"]?$",
         lambda m: _tool("wireshark.delete", {"name": m.group(1).strip()})),
        (r"^(?:make|build|write|give)(?: me)? (?:a )?(?:wireshark |display )+filter (?:for|that shows|to show|showing):? (.+)$|"
         r"^(?:wireshark|display) filter (?:for|to show):? (.+)$|^how do i filter (?:for )?(.+?) in wireshark$",
         lambda m: _tool("wireshark.filter", {"text": (m.group(1) or m.group(2) or m.group(3)).strip()})),
        # PATH / environment diagnostics (winapp/envdiag.py)
        (r"^(?:check|diagnose|fix|look at)(?: me)? (?:my |the )?(?:path|path variable|environment variables?|env vars?)(?: for problems)?$|"
         r"^(?:is|what(?:'s| is) wrong with) my path(?: (?:ok|okay|broken))?\??$",
         lambda m: _tool("env.check", {})),
        # developer commands only: "which one", "what app is running" mean something else
        (rf"^(?:which|what) ({_DEV_CMD}) (?:is|am i) (?:being )?(?:used|running|run)\??$|^where is ({_DEV_CMD}) (?:installed|coming from|on my path)\??$|"
         rf"^which ({_DEV_CMD})$",
         lambda m: _tool("env.which", {"command": m.group(1) or m.group(2) or m.group(3)})),
        (r"^(?:list|show)(?: me)? (?:my |the |all )?environment variables$|^(?:list|show)(?: me)? (?:my |the )?env vars$",
         lambda m: _tool("env.vars", {})),
        # private journal (intel/journal.py)
        (r"^(?:journal|dear diary|diary|write in my (?:journal|diary)(?: that)?|add to my (?:journal|diary))[:,]?\s+(.+)$",
         lambda m: _tool("journal.add", {"text": m.group(1).strip()})),
        (r"^(?:read|show)(?: me)? my (?:journal|diary)(?: (?:from|for) (?:the )?(?:last|past) (\d+) days?| from (?:this|the last) week)?$",
         lambda m: _tool("journal.read", {"days": m.group(1)} if m.group(1) else {})),
        (r"^(?:give me )?(?:a )?(?:journal|reflection|journaling) (?:prompt|question)$|^what should i (?:journal|write) about(?: today)?\??$",
         lambda m: _tool("journal.prompt", {})),
        (r"^delete (?:my )?(?:journal|diary) entry #?(\d+)$", lambda m: _tool("journal.delete", {"id": m.group(1)})),
        (r"^(?:read|scan|check) (?:this |my |the )?receipt(?: (?:at|in|from))? (\S+\.(?:png|jpe?g|bmp|tiff?|webp))$",
         lambda m: _tool("receipt.read", {"path": m.group(1)})),
        (r"^(?:export|save|put) my (?:spending|expenses|money|ledger|transactions)(?: for (this month|last month|\d{4}-\d{2}))? (?:to|as|in(?:to)?) (?:an? )?(?:excel|spreadsheet|xlsx)(?: file)?$|"
         r"^make (?:me )?(?:a |an )?(?:spreadsheet|excel file) of my (?:spending|expenses|money)(?: for (this month|last month|\d{4}-\d{2}))?$",
         lambda m: _tool("money.export", ({"month": (m.group(1) or m.group(2)).split()[0]} if (m.group(1) or m.group(2)) else {}))),
        # savings goals (intel/money.py) - tracking only
        (r"^(?:i want to |help me )?save (?:up )?\$?(\d[\d,.]*) (?:dollars |pounds |euros )?for (?:a |an |my |the )?([\w '-]+?)(?: by (.+))?$",
         lambda m: _tool("savings.set", {"target": m.group(1), "name": m.group(2).strip(), **({"by": m.group(3).strip()} if m.group(3) else {})})),
        (r"^i (?:saved|put (?:away|aside)) \$?(\d[\d,.]*) (?:more )?(?:for|towards?) (?:a |an |my |the )?([\w '-]+?)$",
         lambda m: _tool("savings.add", {"amount": m.group(1), "name": m.group(2).strip()})),
        (r"^(?:how (?:are|is) my savings(?: goals?)?(?: doing)?|show (?:me )?my savings(?: goals)?|my savings goals)\??$",
         lambda m: _tool("savings.list", {})),
        (r"^why (?:can'?t|won'?t|isn'?t|doesn'?t) ([\w .+-]+?) (?:connect|load|work online|go online|reach the internet|sign in)\??$|"
         r"^is (?!(?:my|the|this|it|everything)\b)([\w .+-]+?) (?:connected|online|connecting)\??$|^(?:check|show) (?!(?:on|my|the|our|this|all)\b)([\w.+-]+?)(?:'s)? (?:network|connections?)$",
         lambda m: (lambda n: None if n.lower() in ("my", "the", "my internet", "the internet", "internet", "my pc", "my computer", "wifi", "my wifi")
                    else _tool("net.app", {"name": n}))((m.group(1) or m.group(2) or m.group(3)).strip())),
        # the Projects-page terminal hands commands over as "run in powershell [in <folder>]: <command>"
        (r"^run in powershell(?: in (.+?))?: (.+)$",
         lambda m: _tool("terminal.run", {"command": m.group(2).strip(), **({"cwd": m.group(1).strip()} if m.group(1) else {})})),
        (r"^(?:check|see|find out) (?:whether|if) (?:my |the )?(?:windows )?firewall is (?:on|enabled|working)\??$", lambda m: _tool("security.firewall", {})),
        (r"^read (?:me )?my (?:unread |new )?e?mails?(?: and (?:summari[sz]e|sum up) them)?$", lambda m: _tool("mail.unread", {})),
        (r"^(?:look at|check) what(?:'s| is) on my screen(?: and (?:describe|explain) it| and tell me(?: about it)?)?$", lambda m: _tool("eyes.explain", {})),
        # local servers and ports (winapp/ports.py)
        (r"^(?:what(?:'s| is)|who(?:'s| is)|which (?:app|program|process) is) (?:running on|using|listening on|on) port (\d{1,5})\??$|^is (?:anything|something) (?:running|listening) on port (\d{1,5})\??$",
         lambda m: _tool("ports.list", {"port": m.group(1) or m.group(2)})),
        (r"^(?:show|list)(?: me)? (?:the |my |all )?(?:open|listening) ports$|^what ports are (?:open|in use|listening)(?: on (?:my|this) (?:pc|computer))?\??$|"
         r"^(?:show|list)(?: me)? (?:my |the )?(?:local|running|dev) servers$|^what servers are running\??$",
         lambda m: _tool("ports.list", {})),
        (r"^(?:(force) )?(?:stop|kill|end|shut down|close) (?:the |my )?(?:server|program|app|process|thing|whatever(?:'s| is)?)? ?(?:running |listening )?on port (\d{1,5})$|"
         r"^(force )?(?:stop|kill|free(?: up)?) port (\d{1,5})$",
         lambda m: _tool("ports.stop", {"port": m.group(2) or m.group(4), **({"force": "true"} if (m.group(1) or m.group(3)) else {})})),
        (r"^(?:preview|dry[- ]run|test) (?:the )?migration ([^\s]+\.sql) (?:on|against|for) ([^\s]+\.(?:db|sqlite3?))$",
         lambda m: _tool("db.preview_migration", {"sql": m.group(1), "path": m.group(2)})),
        (r"^(?:inspect|show|open|look (?:at|inside)|what(?:'s| is) in) (?:the |my )?(?:database |db )?([^\s]+\.(?:db|sqlite3?))\??$",
         lambda m: _tool("db.inspect", {"path": m.group(1)})),
        (r"^(?:test|check|call|hit|ping) (?:my |the )?(?:api|endpoint|server)(?: at)? ((?:https?://)?(?:localhost|127\.0\.0\.1|[\w.-]+\.(?:localhost|test))(?::\d+)?\S*)$|"
         r"^(get|head) ((?:https?://)?(?:localhost|127\.0\.0\.1)(?::\d+)?\S*)$",
         lambda m: _tool("api.test", {"url": m.group(1) or m.group(3), **({"method": m.group(2).upper()} if m.group(2) else {})})),
        (r"^(?:stop|cancel|halt) (?:the |my |all )?(?:running )?(?:code|coding|build|dev) jobs?$|^stop (?:building|coding)$",
         lambda m: _tool("code.stop", {})),
        (r"^(?:convert|change) (?:all )?(?:the )?(?:pictures|photos|images) in (?:my )?([\w :\\/.~-]+?) (?:to|into) (jpe?g|png|webp|bmp)s?$",
         lambda m: _tool("files.convert_images", {"folder": m.group(1).strip(), "to": m.group(2)})),
        (r"^(?:shrink|resize|make smaller) (?:all )?(?:the )?(?:pictures|photos|images) in (?:my )?([\w :\\/.~-]+?)(?: to (\d{3,4})(?: ?px| pixels)?)?$",
         lambda m: _tool("files.convert_images", {"folder": m.group(1).strip(), "max_side": m.group(2) or "1600"})),
        # the coding backlog (dev/backlog.py)
        (r"^add (.+?) to (?:the |my )(?:coding |dev )?backlog(?: (?:for|of|in) (?:my |the )?([\w .'-]+?)(?: project)?)?$",
         lambda m: _tool("backlog.add", {"title": m.group(1).strip(), "project": (m.group(2) or "").strip()})),
        (r"^(?:show|list|open)(?: me)? (?:the |my )(?:coding |dev )?backlog$|^what(?:'s| is) (?:next )?(?:in|on) (?:the |my )(?:coding |dev )?backlog\??$",
         lambda m: _tool("backlog.list", {})),
        (r"^approve (?:backlog )?item #?(\d+)(?: (?:in|on|from) the backlog)?$|^approve backlog #?(\d+)$",
         lambda m: _tool("backlog.approve", {"id": m.group(1) or m.group(2)})),
        (r"^(?:drop|remove|delete) (?:backlog )?item #?(\d+) (?:from|in) the backlog$|^(?:drop|remove) backlog item #?(\d+)$",
         lambda m: _tool("backlog.drop", {"id": m.group(1) or m.group(2)})),
        (r"^(?:work on|start on|do|process) (?:the |my )?(?:next )?(?:coding )?backlog(?: item)?$|^work on the next backlog item$",
         lambda m: _tool("backlog.work", {})),
        (r"^(?:fix|debug|repair) (?:the |all the )?(?:errors|bugs|problems|failing tests) in (?:my |the |this )(?:([\w .'-]+?) )?(?:project|code|repo|app)$",
         lambda m: _tool("project.fix", {"name": (m.group(1) or "").strip()})),
        (r"^(?:run|test) (?:the )?(?:tests (?:for|in|of) )?(?:my |the |this )(?:([\w .'-]+?) )?(?:project|code|repo|app)(?:'s tests)?$",
         lambda m: _tool("project.test", {"name": (m.group(1) or "").strip()})),
        (r"^(?:learn|explain|show me|tell me) how (?:this|my|the) (?:([\w .'-]+?) )?(?:project|repo|codebase|code) works(?:,? and help me improve it)?$",
         lambda m: _tool("project.explain", {"name": (m.group(1) or "").strip()})),
        (r"^(?:check|test|how(?:'s| is)) (?:my |the )?(?:computer|pc|laptop)(?:'s)? performance\??$",   # 'why is my pc slow' -> pc.slow (measures NOW)
         lambda m: _tool("health.report", {})),
        (r"^clean (?:up|out) (?:all )?(?:the )?(?:unnecessary|junk|temporary|temp|useless) files$", lambda m: _tool("cleanup.run", {})),
        (r"^research (.+?),? and (?:then )?(?:prepare|write|make|give me|create) (?:me )?(?:a |an )?(?:report|summary|write-?up)(?: on it| about it)?$",
         lambda m: _tool("research.run", {"topic": m.group(1).strip()})),
        (r"^(?:open|set up|start|load|get) (?:up )?my (?:development|dev|coding|programming) (?:environment|setup|workspace|stuff)(?: (?:for|on) (?:my |the )?([\w .'-]+?)(?: project)?)?$|"
         r"^(?:set up|open) my workspace$",
         lambda m: _tool("dev.environment", {"name": (m.group(1) or "").strip()})),
        # "what does my day look like" is my schedule, not a picture of "my day" (the image rule took it)
        (r"^(?:what should i do today|plan (?:out )?my day|what(?:'s| is) my day (?:like|looking like|look like)|what does my day look like|"
         r"what(?:'s| is) on (?:for )?today|what do i have (?:on )?today)\??$", lambda m: _tool("briefing.run", {}, "Here's your day")),
        (r"^what does my (?:week|weekend) look like\??$|^what(?:'s| is) my week (?:like|looking like)\??$|"
         r"^(?:help me )?plan (?:out )?my week$|^(?:help me )?organi[sz]e my week$|^what(?:'s| is) (?:on )?(?:for )?this week\??$",
         lambda m: _tool("calendar.week", {})),
        # Media keys. "pause youtube" used to SEARCH YouTube for "pause"; "play the next episode" searched "the next episode".
        (r"^(?:pause|stop) (?:the |my )?(?:youtube|video|music|song|netflix|movie|show|podcast|spotify|playback)$",
         lambda m: _tool("media.control", {"action": "pause"})),
        (r"^(?:resume|unpause|continue|keep playing)(?: (?:the |my )?(?:video|music|song|youtube|spotify|podcast|movie|show|playback))?$",
         lambda m: _tool("media.control", {"action": "play"})),
        (r"^(?:play|go to|skip to|put on) (?:the )?(next|previous|last) (?:episode|video|track|song)$",
         lambda m: _tool("media.control", {"action": "next" if m.group(1) == "next" else "previous"})),
        (r"^(?:put on|play)(?: some)? music (?:while i (?:work|study)|for (?:work|working|studying|focus|concentrating))$",
         lambda m: _tool("service.go", {"action": "play", "query": "focus music"})),
        (r"^(?:turn on|enable|switch on|start|go into|activate) (?:the )?privacy mode$|^privacy mode on$|^stop (?:watching|recording) (?:my screen|me)$",
         lambda m: _tool("privacy.mode", {"on": "true"})),
        (r"^(?:turn off|disable|switch off|leave|exit|stop) (?:the )?privacy mode$|^privacy mode off$", lambda m: _tool("privacy.mode", {"on": "false"})),
        # Security questions -> the existing read-only checks ("show me the audit log" used to search the WEB)
        (r"^(?:check|is) (?:my |the )?(?:windows )?firewall(?: on| enabled| working| running)?\??$|^(?:is|am i) (?:the )?firewall (?:on|protecting me)\??$",
         lambda m: _tool("security.firewall", {})),
        (r"^(?:check|is) (?:my |the )?(?:windows )?(?:defender|antivirus|uac)(?: on| enabled| working| running)?\??$|"
         r"^is (?:windows )?defender (?:on|enabled|running|working)\??$", lambda m: _tool("security.scan", {})),
        (r"^(?:has (?:anyone|someone) hacked|is (?:someone|anyone) (?:in|on|hacking)) (?:my )?(?:computer|pc|laptop)\??$|"
         r"^(?:check|look) for (?:suspicious|weird|strange|malicious) (?:programs|processes|apps|activity)$",
         lambda m: _tool("security.processes", {})),
        (r"^what(?:'s| is) (?:connecting|connected|talking) to the internet\??$|^(?:show|list)(?: me)? (?:my )?(?:network )?connections$",
         lambda m: _tool("security.network", {})),
        (r"^(?:show|open)(?: me)? (?:the |your |pakman'?s )?audit(?: log| trail)?$|^what (?:has|did) (?:pakman|you) (?:done|do) (?:today|recently|lately)\??$",
         lambda m: _tool("audit.tail", {"n": 20})),
        (r"^my name is ([a-z][a-z' -]{0,30})$", lambda m: _tool("profile.set", {"name": m.group(1).strip().title()})),
        (r"^(?:please )?call me (?!(?:back|later|when|if|tomorrow|tonight|at|in|after|soon|again|now|asap|an?|the|on|maybe|and|to|with|about)\b)([a-z][a-z'-]{0,20}(?: (?!and\b)[a-z][a-z'-]{0,20})?)$",
         lambda m: _tool("profile.set", {"address": m.group(1).strip()})),
        (r"^(?:stop|don'?t) call(?:ing)? me (?:sir|boss|that|ma'?am|madam)$", lambda m: _tool("profile.set", {"address": "nothing"})),
        (r"^(?:always )?(?:reply|answer|respond|talk|speak) (?:to me )?in (english|french|spanish|german|italian|portuguese|dutch|arabic|hindi|chinese|japanese|korean|russian|turkish|polish|urdu|bengali|tagalog|vietnamese)(?: from now on| please)?$",
         lambda m: _tool("profile.set", {"language": m.group(1)})),
        (r"^(?:run|do|start)(?: a| the| your)? (?:self[- ]?test|self[- ]?check|full check ?up|diagnostics?)(?: on yourself)?$|^test yourself$",
         lambda m: _tool("selftest.run", {})),
        (r"^(?:close|quit|exit|shut down) (?:pakman|pacman|yourself)$", lambda m: _tool("pacman.quit", {})),
        (r"^what (?:ai |model |llm )+(?:are you using|do you use|is running)\??$|^what(?:'s| is) your (?:ai|model|brain)\??$|"
         r"^what version (?:are you|of pakman is this)\??$|^how much (?:have you|has pakman|did you) cost(?: me)?(?: today| this month)?\??$|"
         r"^how much (?:am i|have i been) spending on (?:ai|the cloud|api calls)\??$", lambda m: _tool("ai.status", {})),
        (r"^(?:switch|change|go|move) (?:to |over to )?(?:the )?(local|cloud|hybrid) (?:ai|model|mode|brain)s?(?: only)?$|^use (?:the |only )?(local|cloud) (?:ai|model)s?(?: only)?$",
         lambda m: _tool("ai.mode", {"mode": (m.group(1) or m.group(2))})),
        # spoken arithmetic -> the safe calculator (it accepts words now: times, plus, divided by, to the power of, square root of)
        (r"^(?:what(?:'s| is) |calculate |compute )?(?=.*\d)((?:the )?square root of [\d.]+|[\d.]+ (?:times|multiplied by|divided by|plus|minus|to the power of|raised to|squared|cubed)(?: [\d.]+)?|[\d./]+ as a decimal)\??$",
         lambda m: _tool("math.calc", {"expression": re.sub(r"^the ", "", m.group(1))})),
        (r"^(?:what(?:'s| is) (?:a |the )?)?(\d{1,2}) ?%? tip on \$?([\d.]+)(?: dollars)?\??$|^(?:what(?:'s| is) (?:a |the )?)?tip on \$?([\d.]+)(?: dollars)?\??$",
         lambda m: _tool("math.calc", {"expression": f"{m.group(1) or 18}% of {m.group(2) or m.group(3)}"})),
        (r"^split \$?([\d.]+)(?: dollars)? (?:between|among|by|for) (\d{1,3})(?: people| ways| of us)?$",
         lambda m: _tool("math.calc", {"expression": f"{m.group(1)}/{m.group(2)}"})),
        (r"^(?:take|grab|make) (?:a )?screenshot,? (?:and |then )*(?:save|put) it (?:to|on|in) (?:my |the )?(desktop|documents|pictures|downloads)$",
         lambda m: _tool("screen.capture", {"save_to": m.group(1)})),
        # "tell me when ..." -> a one-shot watch (watch.when): notifies once, never runs anything
        (r"^(?:tell me|let me know|notify me|alert me|ping me|remind me) (?:when|once) (?:my |the )?downloads? (?:is |are )?(?:finish(?:es|ed)?|done|complete[sd]?|finished)$",
         lambda m: _tool("watch.when", {"what": "download"})),
        (r"^(?:tell me|let me know|notify me|alert me|ping me) (?:when|once) ([\w .+-]{2,40}?) (?:closes|quits|exits|is closed|shuts down|stops)$",
         lambda m: _tool("watch.when", {"what": "app_closed", "target": m.group(1).strip()})),
        (r"^(?:tell me|let me know|notify me|alert me) (?:when|once) my battery (?:is |gets )?(?:full|charged|fully charged|(?:at|reaches|hits) (\d{1,3}) ?%?)$",
         lambda m: _tool("watch.when", {"what": "battery_full", **({"target": m.group(1)} if m.group(1) else {})})),
        (r"^(?:tell me|let me know|notify me|alert me|warn me) (?:when|if) my battery (?:is |gets |goes )?(?:low|(?:drops |goes )?(?:below|under) (\d{1,3}) ?%?)$",
         lambda m: _tool("watch.when", {"what": "battery_low", **({"target": m.group(1)} if m.group(1) else {})})),
        (r"^(?:tell me|let me know|notify me|alert me|warn me) (?:when|if) (?:my )?(?:storage|disk|drive|hard drive|ssd) (?:is |gets |goes |runs )?(?:low|full|almost full|nearly full)$",
         lambda m: _tool("watch.when", {"what": "storage_low"})),
        (r"^(?:tell me|let me know|notify me|alert me|warn me) (?:if|when) (?:my |the )?(?:ci|github (?:actions|build)|build|pipeline|tests? on github)s? (?:fails?|breaks?|goes red|is red)$",
         lambda m: _tool("watch.when", {"what": "ci_failed"})),
        (r"^(?:tell me|let me know|notify me) (?:when|once) (?:my |the )?(?:ci|github (?:actions|build)|build|pipeline)s? (?:finishes|is done|completes|passes|is finished)$",
         lambda m: _tool("watch.when", {"what": "ci_done"})),
        (r"^watch ([\w.-]+/[\w.-]+) on github$|^watch (?:the )?github repo ([\w.-]+/[\w.-]+)$",
         lambda m: _tool("github.watch", {"repo": m.group(1) or m.group(2)})),
        (r"^(?:tell me|let me know|notify me) (?:when|once) (?:my |the )?(?:cpu|pc|computer) (?:goes back to normal|calms down|is (?:back to )?normal|cools down|is idle)$",
         lambda m: _tool("watch.when", {"what": "cpu_normal"})),
        (r"^(?:tell me|let me know|notify me) (?:when|once) (?:the )?file ([\w .\\/:~-]+?) (?:appears|shows up|is (?:created|there|saved))$",
         lambda m: _tool("watch.when", {"what": "file", "target": m.group(1).strip()})),
        # Browser basics as keys to the window in front (works in any browser). Before "close X" / "open X" can take them.
        (r"^(?:open|new|start)(?: up)? (?:a )?(?:new )?tab$", lambda m: _tool("app.key", {"combo": "ctrl+t"})),
        (r"^close (?:this|the|current|that|the current|the active|this current) tab$", lambda m: _tool("app.key", {"combo": "ctrl+w"})),
        (r"^(?:refresh|reload)(?: (?:the|this) (?:page|tab|site))?$", lambda m: _tool("app.key", {"combo": "f5"})),
        (r"^zoom (in|out)$", lambda m: _tool("app.key", {"combo": "ctrl+plus" if m.group(1) == "in" else "ctrl+minus"})),
        (r"^reset (?:the )?zoom$", lambda m: _tool("app.key", {"combo": "ctrl+0"})),
        (r"^search (?:on )?(google|bing|duckduckgo) for (.+)$",
         lambda m: _tool("browser.google" if m.group(1) == "google" else "browser.search", {"query": m.group(2).strip()})),
        (r"^search (?:on )?([a-z][a-z0-9 .]{1,20}?) for (.+)$", lambda m: _service_search(m.group(1), m.group(2))),
        # 'open youtube and search for lofi' is ONE job: YouTube's own search (not the web search the second half alone means)
        (r"^(?:open|go to|launch|pull up|bring up) ([a-z][a-z0-9 .]{1,20}?),? (?:and|then|and then) (?:search|look) (?:it )?(?:for |up )?(.+)$",
         lambda m: _service_search(m.group(1), m.group(2))),
        (r"^(?:show|go to)(?: me)? (?:my |the )?desktop$", lambda m: _tool("window.show_desktop", {})),
        # your own to-dos are your goals (the Tasks page is Pakman's running jobs)
        (r"^(?:what are|show|list)(?: me)? my (?:tasks|to-?dos?)(?: list)?\??$|^what(?:'s| is) (?:on )?my to-?do(?: list)?\??$",
         lambda m: _tool("goal.list", {"status": "active"})),
        (r"^what(?:'s| is) (?:on )?my (?:calendar|schedule|agenda) (?:for )?tomorrow\??$|^what (?:do i have|have i got)(?: on)? tomorrow\??$",
         lambda m: _tool("calendar.upcoming", {"days": 2})),
        (r"^(?:make|create)(?: me)? (?:a )?new folder(?: (?:on|in) (?:my |the )?(desktop|documents|downloads|pictures|music|videos))?$",
         lambda m: _tool("fs.mkdir", {"path": "~/" + (m.group(1) or "desktop").capitalize() + "/New folder", "unique": True})),
        (r"^rename (?:the |my )?folder ['\"]?([^'\"/\\]{1,80}?)['\"]? (?:to|as) ['\"]?([^'\"/\\]{1,80}?)['\"]?$",
         lambda m: _tool("fs.rename", {"path": m.group(1).strip(), "new_name": m.group(2).strip()})),
        (r"^(?:make|create)(?: me)? (?:a )?(?:new )?folder (?:called|named) [\"']?([\w .'-]{1,60}?)[\"']?(?: (?:on|in) (?:my |the )?(desktop|documents|downloads|pictures|music|videos))?$",
         lambda m: _tool("fs.mkdir", {"path": "~/" + (m.group(2) or "desktop").capitalize() + "/" + m.group(1).strip()})),
        (r"^(?:show|find|list|what are)(?: me)? (?:my |the )?(?:largest|biggest|huge|big) files(?: (?:in|on) (?!(?:my |the )?(?:computer|pc|laptop|disk|drive)\??$)(?:my |the )?(.+))?$",
         lambda m: _tool("storage.largest", {"path": _folder_arg(m.group(1)) if m.group(1) else "~"})),
        (r"^(?:empty|clear) (?:out )?(?:the |my )?(?:recycle bin|trash|bin)$", lambda m: _tool("cleanup.run", {"categories": "trash", "apply": "true"})),
        (r"^(?:zip|compress)(?: up)? (?:my |the )?(.+?)(?: folder)?,? (?:and|then) (?:put|save|move) (?:it|the zip) (?:on|to|in|into) (?:my |the )?(desktop|documents|downloads)$",
         lambda m: _tool("files.zip", {"path": m.group(1).strip(), "to": m.group(2)})),
        (r"^(?:zip|compress)(?: up)? (?:my |the )?(.+?)(?: folder)?$", lambda m: None if re.search(r"\b(?:and|then)\b", m.group(1)) else _tool("files.zip", {"path": m.group(1).strip()})),
        # Our earlier conversations (core/convorecall.py) - before "what did ... yesterday" can reach lecture/activity rules
        (r"^what (?:did|have) (?:we|you and i|i and you) (?:talk(?:ed)? about|discuss(?:ed)?|chat(?:ted)? about)(?: (today|yesterday|this week|last week|earlier(?: today)?))?$",
         lambda m: _tool("chat.recall", {"when": m.group(1) or ""})),
        (r"^what did (?:we|i) (?:say|talk about|discuss) about (.+?)(?: (today|yesterday|this week|last week|earlier))?$",
         lambda m: _tool("chat.recall", {"query": m.group(1), "when": m.group(2) or ""})),
        (r"^what did i (?:ask|tell) you(?: to do)?(?: (today|yesterday|this week|earlier(?: today)?))?$",
         lambda m: _tool("chat.recall", {"when": m.group(1) or "today", "who": "you"})),
        (r"^(?:let'?s )?(?:pick up|carry on|continue) (?:where we left off|from (?:where we|last time)|our (?:last )?conversation)$",
         lambda m: _tool("chat.last_session", {})),
        (r"^(?:forget|delete|scratch) (?:that|it|what i just said)(?: memory)?$", lambda m: _tool("memory.forget_last", {})),
        # Your own projects by name (computer/projects.py: Projects page folders + the usual Windows code folders). "my"/"the" is
        # required so "open project settings" stays an app; the editor phrase becomes the app to open it in.
        (rf"^(?:open|launch|start)(?: up)? {_EDITOR},? (?:and |then |and then )?(?:open |load )(?:up )?(?:my |the )([\w .'-]+?) (?:project|repo|repository)(?: folder)?(?: in it)?$",
         lambda m: _tool("project.open", {"name": m.group(2).strip(), "app": m.group(1)}, "Opening your project")),
        (rf"^(?:open|load|pull up|bring up)(?: up)? (?:my |the )(?!new\b|a\b)([\w .'-]+?) (?:project|repo|repository)(?: folder)?(?: (?:in|with|using) {_EDITOR})?$",
         lambda m: _tool("project.open", {"name": m.group(1).strip(), **({"app": m.group(2)} if m.group(2) else {})}, "Opening your project")),
        (r"^(?:where(?:'s| is)|find|locate) (?:my |the )([\w .'-]+?) (?:project|repo|repository)(?: folder)?\??$",
         lambda m: _tool("project.find", {"name": m.group(1).strip()})),
        (r"^(?:find|show me|where(?:'s| is)|open)? ?(?:the |my )?(?:latest |newest |last )?(file|pdf|document|picture|photo|video|installer|zip|thing)s? "
         r"(?:that )?i (?:just )?(downloaded|saved|got)(?: (yesterday|today|this morning|last night|this week|recently|earlier))?$|"
         r"^what (?:did i|have i) (?:download|save)(?:ed)?(?: (yesterday|today|this week|recently))?\??$",
         lambda m: _tool("files.recent", {"folder": "documents" if "saved" in (m.group(2) or m.group(0)) and "download" not in m.group(0) else "downloads",
                                          "days": {"yesterday": 2, "today": 1, "this morning": 1, "last night": 2, "this week": 7}.get(m.group(3) or m.group(4) or "", 3),
                                          **({"kind": m.group(1)} if m.group(1) and m.group(1) not in ("file", "thing") else {})})),
        (r"^(?:check|show|tell me)(?: me)? (?:my |the )?(?:disk(?: space)?|storage|drive space|free space)$|^how much (?:disk |storage |free )?space (?:do i have|is left|have i got)(?: left)?\??$",
         lambda m: _tool("disk.usage", {})),
        (r"^(?:tell me|what'?s|what is) the time(?: now| right now)?\??$|^tell me what time it is$",
         lambda m: _tool("system.time", {})),
        (r"^(?:tell me |show me )?what(?:'s| is) using (?:the most |all (?:my|the) |so much |most )?(memory|ram|cpu|processor)(?: right now)?\??$",
         lambda m: _tool("system.processes", {"sort": "mem" if m.group(1) in ("memory", "ram") else "cpu"})),
        (r"^(?:pakman,? )?(?:give me )?(?:a |the |your )?(?:status report|status update|sitrep|situation report)(?: please)?$|"
         r"^(?:what|anything) (?:needs|need) my attention\??$|^(?:is there )?anything i (?:should|need to) know(?: about)?\??$|"
         r"^what(?:'s| is) (?:going on|happening)(?: right now| now)?\??$|^what are you (?:working on|doing)(?: right now| now)?\??$|"
         r"^(?:pakman )?status$|^how(?:'s| is) everything(?: going)?\??$",
         lambda m: _tool("status.report", {})),
        (r"^(?:export|save|write up|download)(?: me)? (?:the )?(?:full |whole )?(?:report (?:of|for|on) )?mission #?(\d+)(?: (?:as a )?(?:report|file|markdown))?$|^(?:give me|save) (?:the )?(?:full|whole) report (?:of|for|on) mission #?(\d+)$",
         lambda m: _tool("op.export", {"id": m.group(1) or m.group(2)})),
        (r"^(?:retry|redo|try again|run again)(?: (?:on|with))? (?:the )?mission #?(\d+)(?:,? (?:just |only )?step #?(\d+))?(?:,? (?:with|using|by|and give it to) (?:the )?([a-z_ ]+?)(?: agent)?)?$|"
         r"^(?:retry|redo|try again on) step #?(\d+) of (?:the )?mission #?(\d+)(?:,? (?:with|using|by) (?:the )?([a-z_ ]+?)(?: agent)?)?$",
         lambda m: _tool("op.retry", {k: v for k, v in (("id", m.group(1) or m.group(5)), ("step", m.group(2) or m.group(4) or ""),
                                                        ("agent", _role_name(m.group(3) or m.group(6) or ""))) if v})),
        (r"^(?:give|hand|pass|move|reassign) step #?(\d+) of (?:the )?mission #?(\d+) to (?:the )?([a-z_ ]+?)(?: agent)?$",
         lambda m: _tool("op.reassign", {"id": m.group(2), "step": m.group(1), "agent": _role_name(m.group(3))})),
        (r"^(?:(?:please )?(?:check|get|tell me|give me|what'?s|what is|how'?s|how is) )?(?:the )?weather(?: like)?(?: (?:for |like )?(today|tomorrow|now|tonight|this week(?:end)?))?\??$",
         lambda m: _tool("weather.get", {"when": (m.group(1) or "today").replace("now", "today")})),
        (r"^(?:please )?open (?:up )?(?:the )?([a-z0-9][\w .+'\-]{0,30}?) (?:so (?:that )?i can|so i could|for me to|to let me|and let me|because i (?:want|need) to) .+$",
         lambda m: intent(f"open {m.group(1)}")),
        (r"^(?:can you |please )?(?:find out|figure out|tell me|let me know|i want to know|i'd like to know)(?: for me)? ((?:what|which|how|whether|if|who|where|when)\b.+)$",
         lambda m: _not_web(intent(m.group(1)))),
        (r"^(?:which|what) (?:windows|apps|programs) (?:are|do i have) open(?: right now| now)?\??$|^(?:list|show)(?: me)? (?:my |all )?(?:the )?open windows$",
         lambda m: _tool("app.windows", {})),
        (r"^(?:give me |show me |make |run |do )?(?:a |the )?clean ?-?up report$|^what can i clean up\??$",
         lambda m: _tool("system.cleanup_report", {})),
        (r"^(?:search (?:the web|online|the internet) for|research|look into) (.+?),? and (?:summari[sz]e|sum up|give me a summary of) (?:it|them|that|those|the results?)$",
         lambda m: _tool("research.run", {"topic": m.group(1).strip()}, "Researching - this takes a minute")),
        (r"^(?:look up|find|check|search(?: for)?) (?:the game |the app )?(.+?) on (?:the )?steam(?: store)?(?:,? and (?:tell me |check |see )?(?:how much (?:space|storage)|how big|the size|what it costs|the price|if it'?s free)\b.*)?$|^how (?:much (?:space|storage)|big) (?:does|is) (.+?) (?:need|take|use)?\??$",
         lambda m: _tool("apps.find", {"name": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:show me |tell me )?(?:what'?s|what is) on my screen,? and (?:which|what) (?:app|program|window) (?:i'?m|am i) (?:using|in|on)\??$|"
         r"^(?:which|what) (?:app|program|window) (?:am i|i'?m) (?:using|in|on),? and what'?s on (?:my|the) screen\??$",
         lambda m: _tool("screen.context", {})),
        (r"\b(?:pictures?|photos?|images?|pics?|wallpapers?)\b", lambda m: _photo_request(t)),
        (r"^(?:please )?(?:(?:download|install)(?: me)?|get(?: me)?(?= .+ (?:on|from) steam$)) (?:the )?(?:game |app |program )?"
         r"(?!.*\b(?:skills?|files?|pictures?|photos?|images?|pics?|wallpapers?|videos?|songs?|music|voices?|models?|updates?|progress|https?|www\.)\b)"
         r"(?!(?:it|this|that|them|one|these|those)$)(?!(?:a|an|some|something|anything|any)\b)"
         r"(?!.*\b(?:and|then) (?:open|close|play|check|tell|show|find|start|sort|look|launch|run|uninstall|delete|install|download)\b)([a-z0-9][\w .+:'\-]{0,40}?)(?: (?:on|from|through|via) (?:steam|winget))?"
         r"(?: (?:for me|on my (?:pc|computer|laptop)|please))?$",
         lambda m: None if re.search(r"\b(?:package|library|module|pip|npm|gem|crate|dependency|dependencies)\b", m.group(1))
         else _tool("apps.install", {"name": m.group(1).strip()})),     # 'install the requests package' is a code library, not a Windows app
        (r"^(?:please )?uninstall (?!(?:the )?skills?\b)(?:the )?(?:game |app |program )?(.+?)(?: (?:from|off) my (?:pc|computer|laptop))?$",
         lambda m: _tool("apps.uninstall", {"name": m.group(1).strip()})),
        (r"^(?:delete|remove|get rid of|uninstall) (?:the )?(?:game |app |program )?([a-z0-9][\w .+:'\-]{1,40}?)(?: (?:from|off) my (?:pc|computer|laptop))?$",
         lambda m: _tool("apps.uninstall", {"name": m.group(1).strip()}) if _installed_name(m.group(1)) else None),
        (r"^(?:is|do i have) ([\w .+:'\-]{2,40}?) installed\??$|^(?:have i got|do i have) ([\w .+:'\-]{2,40}?) (?:installed|on (?:my |this )?(?:pc|computer))\??$",
         lambda m: _tool("apps.installed", {"query": (m.group(1) or m.group(2)).strip()})),
        (r"^what (?:games|programs|apps|software) (?:do i have|are installed|have i got)(?: installed)?\??$|^(?:list|show)(?: me)? (?:my )?installed (?:games|programs|apps|software)$",
         lambda m: _tool("apps.installed", {})),
        (r"^how(?:'s| is) (?:the |my )?(?:download|install|installation|steam download)(?: of (.+?))? going\??$|^(?:download|install) progress(?: (?:of|for) (.+))?$",
         lambda m: _tool("apps.progress", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^where (?:do|can|should) i (?:click|press|tap|go)(?: (?:to|for|on))?\s+(.+?)\??$|^where(?:'s| is) the (.+?) (?:button|setting|option|menu|tab|link|field)\??$|"
         r"^(?:find|show me) the (.+?) (?:button|setting|option|menu|tab|link|field)(?: here| on (?:my |the )?screen| in this window)?$",
         lambda m: _tool("screen.where", {"goal": next(g for g in m.groups() if g).strip()})),
        (r"^(?:end|stop|exit|leave|turn off|cancel|quit) (?:the )?(movie|film|cinema|game|gaming|work|presentation|meeting|night|bedtime) (?:mode|scene)$", lambda m: _tool("scene.end", {})),
        (r"^(?:(?:turn on|start|enter|switch to|go into|activate|put (?:it|the pc|my pc) (?:in|into)) )?(?:the )?(movie|film|cinema|game|gaming|work|presentation|meeting|night|bedtime) (?:mode|scene)(?: on)?$", lambda m: _tool("scene.start", {"name": m.group(1)})),
        (r"^why (?:did|do) you (?:tell|remind|warn|notify|ping) me (?:that|this|about (?:that|this))|why did you (?:say|bring up|mention) (?:that|this)|why (?:am i getting|did i get) (?:that|this) (?:notification|reminder|suggestion)\??$", lambda m: _tool("nudges.why", {})),
        (r"^(?:(?:give me |do |run )?(?:my |the |an )?(?:evening|end of (?:the )?day|nightly|daily) (?:summary|wrap-?up|recap|report)|wrap up (?:my |the )?day|what did (?:we|you|i) (?:get done|do|finish) today|how did today go)\??$", lambda m: _tool("briefing.evening", {})),
        (r"^(?:what does (?:this|that|the) (?:error|message|pop-?up|box|warning) (?:mean|say)|(?:explain|read) (?:this|that|the) (?:error|pop-?up|error message|warning)(?: on (?:my |the )?screen)?|what(?:'s| is) (?:this|that) (?:error|pop-?up|warning)|why (?:am i getting|did i get) (?:this|that) (?:error|message|pop-?up))\??$", lambda m: _tool("error.screen", {})),
        (r"^(?:get|pull|extract|copy|put) (?:the |all )?tables? (?:out )?(?:of|from) ([^,]{1,200}?\.(?:docx|html?))(?: (?:into|to|as) (?:a )?(?:csv|excel|spreadsheet)s?)?$", lambda m: _tool("doc.tables", {"path": m.group(1).strip(' "')})),
        (r"^(?:compare|diff|what(?:'s| is) (?:changed|different) between|what changed between) ([^,]{1,200}?\.(?:txt|md|docx|pptx|pdf|html?|py|js|csv)) (?:and|with|to|vs\.?) ([^,]{1,200}?\.(?:txt|md|docx|pptx|pdf|html?|py|js|csv))\??$", lambda m: _tool("doc.compare", {"old": m.group(1).strip(' "'), "new": m.group(2).strip(' "')})),
        (r"^(?:list|show)(?: me)? (?:the |all |my )?(?:open )?tabs in (?:pakman's|your|the pakman) browser$", lambda m: _tool("browser.tabs", {})),
        (r"^(?:switch|go|change) to (?:the )?tab (.{1,60}) in (?:pakman's|your|the pakman) browser$", lambda m: _tool("browser.tab", {"which": m.group(1)})),
        # your website rules for Pakman itself (computer/web.py; 'block X' alone stays the whole-PC hosts-file block)
        (r"^(?:block|ban) ([a-z0-9][a-z0-9.-]*\.[a-z]{2,}) (?:for (?:pakman|you)|in pakman)$|^(?:never|don't|do not) (?:let pakman |you )?(?:go to|open|visit|read) ([a-z0-9][a-z0-9.-]*\.[a-z]{2,})(?: again)?$|^stop (?:going to|opening|visiting) ([a-z0-9][a-z0-9.-]*\.[a-z]{2,})$",
         lambda m: _tool("sites.block", {"domain": next(g for g in m.groups() if g)})),
        (r"^(?:what|which) (?:websites|sites) (?:are|have you) blocked(?: for (?:pakman|you))?\??$|^(?:show|list)(?: me)? (?:my |the )?(?:website|site) rules$|^(?:what are )?my website rules\??$",
         lambda m: _tool("sites.rules", {})),
        # your own browser windows (winapp/browsertabs.py; Pakman's own Edge window is one of them)
        (r"^(?:list|show)(?: me)? (?:the |all |my )?(?:open |browser )*tabs(?: (?:i have )?open)?$|^what (?:browser )?tabs (?:are|do i have) open\??$|"
         r"^which tabs (?:are|do i have) open\??$", lambda m: _tool("browser.my_tabs", {})),
        (r"^(?:switch|go|change|jump) (?:back )?to (?:the |my )?tab (.{1,60})$|^(?:switch|go|change|jump) (?:back )?to (?:the |my )?(.{1,60}?) tab$",
         lambda m: _tool("browser.switch_tab", {"tab": (m.group(1) or m.group(2)).strip()})),
        (r"^close (?:the )?tab (.{1,60})$", lambda m: _tool("browser.close_tab", {"which": m.group(1)})),
        (r"^close (?:the |my )(?!(?:current|active|this) tab$)(.{1,60}?) tab$", lambda m: _tool("browser.close_my_tab", {"tab": m.group(1).strip()})),
        (r"^open ((?:https?://)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+\S*) in a new tab$", lambda m: _tool("browser.new_tab", {"url": m.group(1)})),
        (r"^(?:why (?:is(?:n't| not)|does(?:n't| not)|won't) (?:my )?bluetooth(?: work(?:ing)?| connect(?:ing)?| turn(?:ing)? on)?|(?:my )?bluetooth (?:is(?:n't| not) working|not working|won't (?:connect|turn on|work)|is broken|stopped working)|(?:fix|troubleshoot|check) (?:my )?bluetooth(?: problems?)?|why won't my (?:headphones|earbuds|airpods|headset|speaker|controller|mouse|keyboard) connect)\??$", lambda m: _tool("bluetooth.diagnose", {})),
        (r"^(?:check (?:the |my )?(?:web ?site|site|domain) ((?:https?://)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/\S*)?)|is ((?:https?://)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/\S*)?) (?:up|down|working|online)|(?:check|when does) (?:the )?(?:ssl |https |tls )?cert(?:ificate)? (?:of |for |on )?((?:https?://)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/\S*)?)(?: expire)?|when does ((?:https?://)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/\S*)?)(?:'s)? (?:ssl |https )?cert(?:ificate)? expire)\??$", lambda m: _tool("site.check", {"url": next(g for g in m.groups() if g)})),
        (r"^(?:what(?:'s| is| devices are)|who(?:'s| is)) (?:on|connected to) my (?:home |wifi |wi-fi |local )?(?:network|wifi|wi-fi|lan|router)\??$|^(?:list|show) (?:the |all )?devices on my (?:home )?(?:network|wifi|wi-fi|lan)$", lambda m: _tool("lan.devices", {})),
        (r"^(?:scan|rescan|refresh) my (?:home |local )?(?:network|wifi|wi-fi|lan)(?: for devices)?$|^find (?:all )?(?:the )?devices on my (?:home )?(?:network|wifi|wi-fi|lan)$", lambda m: _tool("lan.devices", {"refresh": "true"})),
        (r"^(?:call|name|rename) ((?:\d{1,3}\.){3}\d{1,3}|(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}) (?:as |to )?(.{2,40})$", lambda m: _tool("lan.name", {"device": m.group(1), "nickname": m.group(2)})),
        (r"^(?:is (?:this|the) file (?:safe|signed|legit)|(?:check|scan|verify) (?:this|the) file|(?:is|check (?:if|whether)) ([^?]{3,200}?\.[a-z0-9]{2,5}\x22?) (?:is )?(?:safe|signed|legit)|(?:who signed|hash of|sha-?256 (?:of|for)|check the signature (?:of|on)) ([^?]{3,200}?\.[a-z0-9]{2,5}))\??$", lambda m: _tool("file.check", {"path": (m.group(1) or m.group(2) or "").strip(' "\'')}) if (m.group(1) or m.group(2)) else None),
        (r"^(?:(?:check|run|do) (?:a |my )?(?:full )?(?:pc|computer|laptop|system) (?:checkup|check-up|health check)|(?:full )?(?:pc|computer) checkup|is (?:my |the )?(?:pc|computer|laptop) (?:healthy|ok|okay|alright)|check (?:my |the )?(?:pc|computer|laptop) for problems)\??$", lambda m: _tool("system.checkup", {})),
        (r"^(?:check (?:for )?(?:windows )?updates?(?: status)?|(?:is|are) (?:windows|my (?:pc|computer|laptop)) up to date|windows update(?: status)?|why (?:did|does|is) (?:windows |the )?update(?:s)? (?:fail(?:ed|ing)?|not work(?:ing)?|stuck)|(?:any|did any) (?:windows )?updates? fail(?:ed)?|when (?:was|did) (?:windows|my pc) last update(?:d)?)\??$", lambda m: _tool("system.updates", {})),
        (r"^(?:check (?:my |the |windows )?services|(?:any|which) (?:windows )?services? (?:failed|stopped|broken|not running))\??$", lambda m: _tool("system.services", {})),
        (r"^is (?:the )?(.{2,30}?) service (?:running|on|working|started)\??$", lambda m: _tool("system.services", {"name": m.group(1)})),
        (r"^(?:check (?:my |the )?battery(?: health| wear)?|battery (?:health|wear|status|check)|how (?:worn|healthy|good) is my battery|what power plan am i (?:on|using)|(?:what'?s|what is) my power plan)\??$", lambda m: _tool("battery.check", {})),
        (r"^(?:why (?:did|does|is|has) (?:my |the )?(?:pc|computer|laptop|windows) (?:crash(?:ed|ing)?|restart(?:ed|ing)?|reboot(?:ed|ing)?|shut ?down|turn(?:ed)? off|blue ?screen(?:ed)?|keeps? (?:crashing|restarting|freezing))|what (?:keeps|has been|is) crashing|(?:any|check (?:for )?)(?:crashes|errors|blue ?screens)(?: on my (?:pc|computer))?|(?:check|read|show) (?:the |my )?(?:event ?logs?|crash logs?))\??$", lambda m: _tool("system.events", {})),
        (r"^(?:why (?:is|isn't|isnt) (?:my |the )?(?:internet|wi-?fi|connection|network) (?:not working|down|so slow|slow|broken|working)|(?:check|test|diagnose|fix) (?:my |the )?(?:internet|wi-?fi|connection|network)(?: connection)?|is (?:my |the )?(?:internet|wi-?fi|connection) (?:down|working|ok|broken)|(?:my |the )?(?:internet|wi-?fi) (?:is )?(?:not working|down|broken|slow))\??$", lambda m: _tool("net.diagnose", {})),
        (r"^(?:show|list|what are)(?: me)? (?:my )?(?:startup|start-up|start up) (?:apps|programs|items)\??$|^what (?:starts|runs|launches) (?:with windows|when i (?:sign|log) in|at startup)\??$", lambda m: _tool("startup.list", {})),
        (r"^(?:stop|disable|turn off|don't let|dont let) ([\w .+-]{2,40}?) (?:from )?(?:starting|launching|opening|running)?\s*(?:with windows|at startup|on startup|when i (?:sign|log) in)$", lambda m: _tool("startup.set", {"name": m.group(1).strip(), "enabled": "false"})),
        (r"^(?:let|make|have) ([\w .+-]{2,40}?) (?:start|launch|open|run) (?:with windows|at startup|on startup|when i (?:sign|log) in)(?: again)?$", lambda m: _tool("startup.set", {"name": m.group(1).strip(), "enabled": "true"})),
        (r"^(?:export|save|download|back ?up) (?:all )?(?:of )?(?:my|your) memor(?:y|ies)(?: to a file)?$", lambda m: _tool("memory.export", {})),
        (r"^(?:open|edit|view|play) (?:the |my )?(?:file )?[\"']?(.+?\.[a-z0-9]{1,6})[\"']? (?:in|with|using) (?:the |my )?([a-z][\w .+-]{1,40}?)(?: app)?$",
         lambda m: _tool("app.open", {"name": m.group(2).strip(), "args": m.group(1).strip()}, f"Opening {m.group(1).strip()} in {m.group(2).strip()}")),
        (r"^(?:undo|revert|roll ?back|reverse) (?:the |your |that |what you just )?(?:last |latest )?(?:code(?: change| job| changes)?|coding|changes? (?:you|pakman) (?:just )?made to (?:my|the) (?:code|project))(?: you (?:just )?(?:did|wrote|made))?$", lambda m: _tool("code.undo", {"id": "last"})),
        (r"^(?:undo|revert) (?:what|the code) you (?:just )?(?:coded|wrote|built)$", lambda m: _tool("code.undo", {"id": "last"})),
        (r"^(?:undo|revert|roll ?back) code change #?(\d+)$", lambda m: _tool("code.undo", {"id": m.group(1)})),
        (r"^(?:show|list|what were)(?: me)? (?:the |your )?(?:recent )?code (?:changes|jobs)(?: you (?:made|did))?\??$", lambda m: _tool("code.changes", {})),

        # task-benchmark findings (core/taskbench.py): each of these reached nothing or the wrong tool before
        (r"^(?:set |turn )?(?:the )?volume (?:to |at )?(\d{1,3})(?: ?%| percent)$", lambda m: _tool("system.volume", {"action": "set", "level": m.group(1)})),
        (r"^(?:open|launch|start) (?:the |a )?(?:file explorer|windows explorer|file manager)$", lambda m: _tool("app.open", {"name": "explorer"}, "Opening File Explorer")),
        (r"^(?:what|which) (?:apps|programs|windows) (?:are|do i have) (?:running|open)(?: right now)?$", lambda m: _tool("app.running", {})),
        (r"^(?:put|place|show|arrange) (\S+(?: \S+)?) and (\S+(?: \S+)?) side by side$", lambda m: _tool("window.side_by_side", {"left": m.group(1), "right": m.group(2)})),
        (r"^(?:start|run|launch|begin) (?:a |the )?mission (?:to|that|for) (.{4,200})$", lambda m: _tool("mission.start", {"goal": m.group(1).strip()})),
        (r"^(?:what'?s|what is|show(?: me)?|how'?s) (?:the |my )?missions? (?:status|progress)$", lambda m: _tool("mission.status", {"id": ""})),
        (r"^(?:go back|back)(?: a page| one page)?(?: in (?:the |your )?browser)?$", lambda m: _tool("browser.back", {})),
        (r"^read (?:this|the) (?:web ?)?page (?:to me|out loud|aloud)$", lambda m: _tool("browser.page", {})),
        (r"^(?:find|show me|where is) (?:the )?(.{2,40}?) (?:button|link|box|field) on (?:this|the) page$", lambda m: _tool("browser.controls", {"kind": "all"})),
        (r"^skip (?:this|that) one$", lambda m: _tool("media.control", {"action": "next"}, "Skipping to the next song.")),
        (r"^what(?:'s| is) my (favou?rite [a-z ]{3,30}|[a-z]+'?s? (?:name|birthday))$", lambda m: _tool("memory.search", {"query": m.group(1)})),
        (r"^(?:what|which) (?:services|accounts) (?:are|have you got|do you have) (?:connected|linked)(?: to you)?$|^(?:show )?(?:my )?connectors?(?: status)?$"
         r"|^connector status$", lambda m: _tool("connector.list", {})),
        (r"^(?:list|show)(?: me)? (?:my )?event rules$|^what event rules do i have$", lambda m: _tool("eventrule.list", {})),
        (r"^what are you watching(?: for)?(?: right now)?$|^(?:show )?event (?:watchers|status)$", lambda m: _tool("events.status", {})),
        (r"^(?:who|anyone|anybody|did anyone|did anybody)(?: just| recently)? (?:message|messaged|text|texted|dm|dmed|dm'd|ping|pinged|email|emailed|call|called|wrote to|write to|tag|tagged) me(?: on ([a-z]+))?$"
         r"|^(?:any|got any) (?:new )?(?:messages|notifications|texts|dms)(?: on ([a-z]+))?$|^what did i miss$|^(?:read|check|show) (?:me )?my notifications$"
         r"|^any(?:thing)? new on ([a-z]+)$",
         lambda m: _tool("notifications.recent", {"app": next((g for g in m.groups() if g), "")} if any(m.groups()) else {})),
        (r"^(?:you can|go ahead and|you're allowed to|you are allowed to) read my notifications(?: from now on)?$|^allow (?:you to read )?(?:my )?notifications$",
         lambda m: _tool("notifications.allow", {"on": True})),
        (r"^(?:stop|don'?t|do not) read(?:ing)? my notifications$", lambda m: _tool("notifications.allow", {"on": False})),
        # skill registry + MCP client (pacman_ai/skillhub)
        (r"^(?:inspect|review|vet) (?:the |a |this )?skill (?:at |from |in )?(\S+)$", lambda m: _tool("skills.inspect", {"source": m.group(1)})),
        (r"^(?:run|use) (?:the |my )?([a-z0-9][a-z0-9-]{1,47}) skill$", lambda m: _tool("skills.run", {"name": m.group(1)})),
        (r"^(?:test|validate) (?:the |my )?([a-z0-9][a-z0-9-]{1,47}) skill$", lambda m: _tool("skills.test", {"name": m.group(1)})),
        (r"^(?:roll ?back|revert) (?:the |my )?([a-z0-9][a-z0-9-]{1,47}) skill$", lambda m: _tool("skills.rollback", {"name": m.group(1)})),
        (r"^(?:list|show) (?:my |the )?(?:skill registry|workflow skills|code skills|skill library)$", lambda m: _tool("skills.list", {})),
        (r"^(?:list|show) (?:my |the )?mcp(?: servers?)?$|^what mcp servers do i have\??$", lambda m: _tool("mcp.servers", {})),
        (r"^(?:list|show) (?:the )?tools (?:on|of|from) (?:the |my )?([a-z0-9][a-z0-9_-]{0,31}) (?:mcp )?server$", lambda m: _tool("mcp.tools", {"server": m.group(1)})),
        # ---- devices (devicetools.py): displays, layouts, audio endpoints, bluetooth, printers, scanners, cameras, storage
        (r"^(?:list|show|what are)(?: me)? (?:my |the |all )?(?:monitors|displays|screens)(?: i have)?$|^(?:what|which) (?:monitors|displays|screens) (?:do i have|are (?:connected|plugged in))$|^what(?:'s| is) my (?:screen |display |monitor )?resolution$|^how many (?:monitors|displays|screens) do i have$",
         lambda m: _tool("display.list", {})),
        (r"^(?:what|which|list|show)(?: me)? (?:the )?(?:resolutions|display modes|refresh rates)(?: (?:can|does) (?:my )?(?:display|monitor|screen) (?:do|support))?$",
         lambda m: _tool("display.modes", {})),
        (r"^(?:set|change|switch|make) (?:the |my )?(?:screen |display |monitor )?resolution (?:of |on |for )?(?:(?:display|monitor|screen) (\d) )?to (\d{3,5}) ?[x\u00d7*] ?(\d{3,5})(?: (?:at |@ ?)?(\d{2,3}) ?hz)?(?: on (?:display|monitor|screen) (\d))?$",
         lambda m: _tool("display.set", {"display": m.group(1) or m.group(5) or "", "width": int(m.group(2)), "height": int(m.group(3)),
                                         **({"hz": int(m.group(4))} if m.group(4) else {})})),
        (r"^(?:set|change|switch|make) (?:the |my )?(?:screen |display |monitor )?refresh rate (?:of |on )?(?:(?:display|monitor|screen) (\d) )?to (\d{2,3}) ?(?:hz|hertz)?(?: on (?:display|monitor|screen) (\d))?$",
         lambda m: _tool("display.set", {"display": m.group(1) or m.group(3) or "", "hz": int(m.group(2))})),
        (r"^(?:rotate|turn|flip|set) (?:my |the )?(?:screen|display|monitor)(?: (\d))? (?:to )?(landscape|portrait)(?: (?:mode|orientation))?$",
         lambda m: _tool("display.set", {"display": m.group(1) or "", "orientation": m.group(2)})),
        (r"^keep (?:the |these |this )?(?:new )?(?:display|screen|monitor|resolution)(?: settings?| changes?| mode)?$|^keep this resolution$",
         lambda m: _tool("display.keep", {})),
        (r"^(?:undo|revert|put back) (?:the )?(?:display|screen|resolution|monitor)(?: settings?| changes?)?$|^(?:go back to|change back to) (?:the )?(?:old|previous) resolution$",
         lambda m: _tool("display.undo", {})),
        (r"^(?:make|set) (?:display|monitor|screen) (\d)(?: as)? (?:my |the )?(?:main|primary)(?: display| monitor| screen)?$|^(?:make|set) (?:my |the )?(left|right) (?:display|monitor|screen)(?: as)? (?:my |the )?(?:main|primary)(?: display| monitor| screen)?$",
         lambda m: _tool("display.primary", {"display": m.group(1) or m.group(2)})),
        (r"^(?:move|send|put|throw) (?:(?:it|this|that)(?: window)?|(.{2,40}?)) (?:to|on|onto) (?:display|monitor|screen) (\d)$|^(?:move|send|put|throw) (?:(?:it|this|that)(?: window)?|(.{2,40}?)) (?:to|on|onto) (?:my |the )?(main|primary|left|right) (?:display|monitor|screen)$",
         lambda m: _tool("window.to_display", {"display": m.group(2) or m.group(4), **({"title": (m.group(1) or m.group(3)).strip()} if (m.group(1) or m.group(3)) else {})})),
        (r"^save (?:this|my|the current|the|these)? ?(?:window )?(?:layout|window arrangement|windows) as (?:my |the |a )?([a-z0-9][\w -]{0,30}?)(?: layout)?$",
         lambda m: _tool("layout.save", {"name": m.group(1)})),
        (r"^(?:restore|load|apply|use|go back to) (?:my |the )?([a-z0-9][\w -]{0,30}?) (?:window )?layout$",
         lambda m: _tool("layout.restore", {"name": m.group(1)})),
        (r"^(?:list|show)(?: me)? (?:my |the )?(?:saved )?(?:window )?layouts$|^what layouts (?:do i have|have i saved)$",
         lambda m: _tool("layout.list", {})),
        (r"^(?:list|show)(?: me)? (?:my |the |all )?(?:audio|sound|playback|recording|output|input) devices$|^(?:what|which) (?:speakers|microphones|mics|audio devices|sound devices|headphones) (?:do i have|are (?:connected|plugged in))$|^(?:which|what) (?:speaker|microphone|mic|audio device) is (?:the )?default$",
         lambda m: _tool("audio.devices", {})),
        (r"^(?:switch|change|set) (?:the |my )?(?:audio|sound|output|playback|speaker|speakers)(?: output| device)? to (?:my |the )?(.{2,50})$|^(?:use|play (?:sound|audio) (?:through|on|from)) (?:my |the )?(.{2,50}?)(?: (?:for|as) (?:sound|audio|(?:my |the )?(?:speakers?|output)))?$",
         lambda m: _audio_default("output", m.group(1) or m.group(2), m.group(0))),
        (r"^(?:switch|change|set) (?:the |my )?(?:mic|microphone|input|recording)(?: device)? to (?:my |the )?(.{2,50})$|^use (?:my |the )?(.{2,50}?) as (?:my |the )?(?:mic|microphone|input)$",
         lambda m: _tool("audio.set_default", {"kind": "input", "name": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:play )?(?:a )?test (?:tone|beep)(?: (?:on|through) (?:my |the )?(.{2,50}))?$|^beep (?:on )?(?:my |the )?(.{2,50})$",
         lambda m: _tool("audio.test_tone", {"name": (m.group(1) or m.group(2) or "").strip()})),
        (r"^(?:list|show)(?: me)? (?:my |the |all )?(?:paired |connected )?bluetooth devices$|^(?:what|which) (?:bluetooth devices|devices) (?:are|is) (?:connected|paired)(?: (?:over|by|via) bluetooth)?$|^what(?:'s| is) connected (?:over|by|via) bluetooth$|^(?:what(?:'s| is) )?(?:the )?battery (?:level )?(?:of|on|for) my (?:headphones|earbuds|headset|mouse|keyboard|controller)$|^how much battery (?:do|does) my (?:headphones|earbuds|headset|mouse|keyboard|controller) have(?: left)?$",
         lambda m: _tool("bluetooth.devices", {})),
        (r"^(?:list|show)(?: me)? (?:my |the |all )?printers$|^(?:what|which) printers? (?:do i have|is (?:the )?default)$|^(?:what(?:'s| is) )?my default printer$",
         lambda m: _tool("printer.list", {})),
        (r"^(?:list|show|check)(?: me)? (?:the |my )?print(?:er)? (?:queue|jobs)(?: (?:on|for) (.{2,50}))?$|^(?:what(?:'s| is)|is anything) (?:printing|in the print queue)$",
         lambda m: _tool("printer.jobs", {**({"printer": m.group(1).strip()} if m.group(1) else {})})),
        (r"^(pause|resume|cancel|delete) (?:the )?print(?:er)? job #?(\d+)(?: on (.{2,50}))?$",
         lambda m: _tool("printer.job", {"action": m.group(1).lower(), "job": int(m.group(2)), **({"printer": m.group(3).strip()} if m.group(3) else {})})),
        (r"^(?:make|set) (?:the )?(.{2,60}?) (?:as )?(?:my |the )?default printer$|^(?:set|change) (?:my |the )?default printer to (?:the )?(.{2,60})$",
         lambda m: _tool("printer.set_default", {"name": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:list|show)(?: me)? (?:my |the )?scanners$|^do i have a scanner$|^(?:what|which) scanners? do i have$",
         lambda m: _tool("scanner.list", {})),
        (r"^scan (?:a |one |this )?(?:page|document|photo|paper)$",
         lambda m: _tool("scanner.scan", {})),
        (r"^(?:list|show)(?: me)? (?:my |the )?(?:cameras|webcams)$|^(?:what|which) (?:cameras|webcams) do i have$|^is (?:my |the )?(?:camera|webcam) (?:blocked|allowed|on|in use|being used)$|^(?:is anything|is any app|what(?:'s| is)|which app is) using (?:my |the )?(?:camera|webcam)$",
         lambda m: _tool("camera.list", {})),
        (r"^(?:list|show)(?: me)? (?:my |the |all )?(?:drives|disks|hard drives)$|^(?:how much (?:free )?space is (?:left )?on (?:each|my) drives?|what drives do i have)$",
         lambda m: _tool("storage.drives", {})),
        (r"^(?:find|show|list)(?: me)? (?:the )?(?:biggest|largest) files (?:in|inside|under) (?:my )?(.{2,80})$",
         lambda m: _tool("storage.largest", {"path": _folder_arg(m.group(1))})),
        (r"^(?:find|show|list|look for)(?: me)? (?:any )?duplicate (?:files|photos|pictures|videos)(?: (?:in|inside|under) (?:my )?(.{2,80}))?$",
         lambda m: _tool("storage.duplicates", {**({"path": _folder_arg(m.group(1))} if m.group(1) else {})})),
        (r"^(?:how (?:full|big) is|what(?:'s| is) in|check) (?:my |the )?recycle bin$|^recycle bin (?:size|status)$",
         lambda m: _tool("storage.recycle_bin", {})),
        (r"^(?:move|send|put) ((?:[a-z]:\\|~[\\/]).+?) to (?:the )?recycle bin$|^recycle ((?:[a-z]:\\|~[\\/]).+)$",
         lambda m: _tool("storage.recycle", {"paths": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:what|which) (?:app|program|window|file|page|tab) (?:am i|is this|is that|i'm|im)(?: in| on| looking at| using)?(?: right now)?$",
         lambda m: _tool("screen.context", {})),
        (r"^(?:my|the) ([a-z][\w ]{1,28}?) (?:site|page|website|portal) is (?:at )?((?:https?://)?[\w-]+(?:\.[\w-]+)+\S*)$",
         lambda m: _tool("browser.site_save", {"name": m.group(1), "url": m.group(2)})),
        (r"^(?:go|get|hop) (?:on|onto|to|into) (?:my |the )?(.+?) (?:and|then|to) (?:check|find|look at|look for|read|see|show me|get|tell me)(?: me)?(?: what)? (?:my |the |what |what's |whats )?(.+?)(?: is| are)?$",
         lambda m: _tool("browser.find", {"site": m.group(1), "what": m.group(2)}, "On it")),
        (r"^(?:go on|go to|open|pull up) my ([a-z][\w ]{1,28}?) (?:page|site|website|portal)$", lambda m: _tool("browser.find", {"site": m.group(1)}, "On it")),
        (r"^scroll (up|down)(?: a (?:bit|little)| more| some)?$|^scroll (?:to )?the (top|bottom)$|^(?:go to )?the (top|bottom) of the page$",
         lambda m: _tool("browser.scroll", {"direction": m.group(1) or m.group(2) or m.group(3)})),
        (r"^read (?:me )?(?:the )?(?:whole|entire|full|rest of the) page$|^read (?:the )?(?:whole|entire) thing$", lambda m: _tool("browser.read_all", {})),
        (r"^(?:open|click|go to) (?:the )?(.{2,40}?) (?:tab|link|section)$", lambda m: _tool("browser.open_link", {"name": m.group(1)})),
        (r"^(block|unblock) (?:the )?(?:website |site )?(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,})/?(?: on (?:this|my) (?:pc|computer|laptop))?$",
         lambda m: _tool("admin.block_site", {"domain": m.group(2), **({"unblock": True} if m.group(1) == "unblock" else {})})),
        (r"^(restart|stop|start) (?:the )?(.{2,40}?) service$", lambda m: _tool("admin.service", {"name": _SERVICES.get(m.group(2).lower(), m.group(2)), "action": m.group(1)})),
        (r"^(?:fix|repair|scan|check) (?:my |the )?(?:windows |system )+files$|^(?:run )?(?:an? )?sfc(?: scan| /scannow)?$", lambda m: _tool("admin.repair_files", {})),
        (r"^(?:test|check) (?:admin|administrator)(?: actions| access| rights)?$", lambda m: _tool("admin.check", {})),
        (r"^my (?:favou?rite )?team is (?:the )?(.{2,40})$|^i(?:'m| am) a (.{2,40}) fan$", lambda m: _tool("sports.set_team", {"team": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:who won (?:the|our|my) game(?: last night| yesterday| today)?|did (?:we|my team) (?:win|lose)(?: last night| yesterday| today)?|what(?:'s| was) the score(?: of the game)?|how did (?:we|my team) do(?: last night)?|when(?:'s| is) (?:the|our|my team'?s?) (?:next )?game)\??$",
         lambda m: _tool("sports.score", {})),
        (r"^(?:did|do) (?:the )?(.{2,40}?) (?:win|lose|play)(?: (?:last night|yesterday|today|tonight))?\??$|^(?:what(?:'s| was) the |how did the |)(?:score of the )?(.{2,40}?) (?:game|score)(?: (?:last night|yesterday|today|tonight))?\??$|^how did the (.{2,40}?) do(?: last night| yesterday)?\??$|^(?:is|when(?:'s| is)) the (.{2,40}?) game(?: on)?(?: tonight| today)?\??$",
         lambda m: _sports(next(g for g in m.groups() if g))),
        (r"^(?:what(?:'s| is) |how(?:'s| is) |how much is |check |give me |tell me )?(?:the )?(?:price of |current price of )?(?:a |one )?(bitcoin|btc|ethereum|eth|ether|solana|dogecoin|doge|xrp|ripple|cardano|litecoin|bnb|shiba|polkadot|avalanche|chainlink|(?:[a-z&]+(?: [a-z]+)?) stock|[a-z&]+ shares)(?: price)?(?: (?:at|doing|trading at|worth|going for))?(?: (?:right now|today))?(?: in (usd|cad|eur|gbp|aud|jpy|inr))?\??$",
         lambda m: _tool("price.get", {"what": re.sub(r" (?:stock|shares)$", "", m.group(1)), **({"currency": m.group(2)} if m.group(2) else {})})),
        (r"^(?:show (?:me )?(?:the )?desktop|go to (?:the )?desktop|minimi[sz]e (?:everything|all(?: (?:the )?windows)?|all apps)|hide (?:all|everything)(?: windows)?|clear (?:my|the) screen)$",
         lambda m: _tool("window.show_desktop", {})),
        (r"^(?:put|move|snap|place|send) (.{2,40}?) (?:on|to) the (left|right)(?: side| half)?(?: of the screen)? and (.{2,40}?) (?:on|to) the (left|right)(?: side| half)?(?: of the screen)?$",
         lambda m: _tool("window.side_by_side", {"left": (m.group(1) if m.group(2) == "left" else m.group(3)).strip(), "right": (m.group(3) if m.group(2) == "left" else m.group(1)).strip()})),
        (r"^(?:put|move|snap|place|send) (?!(?:it|this|that)\b)(.{2,40}?) (?:on|to) the (left|right|top|bottom)(?: side| half)?(?: of the screen)?$",
         lambda m: _tool("window.arrange", {"action": m.group(2), "title": m.group(1).strip()})),
        (r"^(?:put|move|snap|place|send) (?:it|this|that)(?: window)? (?:on|to) the (left|right|top|bottom)(?: side| half)?(?: of the screen)?$",
         lambda m: _tool("window.arrange", {"action": m.group(1)})),
        (r"^(?:move|send|put|throw) (?:(it|this|that)(?: window)?|(.{2,40}?)) (?:to|on|onto) (?:my |the )?(?:other|second|next|2nd) (?:monitor|screen|display)$",
         lambda m: _tool("window.arrange", {"action": "monitor", **({"title": m.group(2).strip()} if m.group(2) else {})})),
        (r"^(?:make|put) (?:(it|this|that)(?: window)?|(.{2,40}?)) (?:full ?screen|full size|bigger|maximi[sz]ed)$",
         lambda m: _tool("window.arrange", {"action": "maximize", **({"title": m.group(2).strip()} if m.group(2) else {})})),
        (r"^close (?:this|that|the) window$", lambda m: _tool("window.arrange", {"action": "close"})),
        (r"^(?:make|turn|put) (?:it|the (?:volume|sound|music)|that|this) (louder|quieter|softer|up|down|lower|higher)(?: (?:a bit|a little|please))?$|^(?:a (?:bit|little) )?(louder|quieter|softer)(?: please)?$",
         lambda m: _tool("system.volume", {"action": "up" if (m.group(1) or m.group(2) or "") in ("louder", "up", "higher") else "down"})),
        (r"^(?:turn on|switch to|enable|go to|use|put (?:it|windows|my (?:pc|computer)) (?:in|on)|make it) (dark|light) (?:mode|theme)(?: on)?$|^(dark|light) mode(?: on| please)?$|^(?:turn off|disable) (dark|light) mode$|^(?:toggle|switch) (?:the )?(?:dark|light) mode$|^(?:is (?:it|windows) (?:in )?(?:dark|light) mode|which (?:mode|theme) am i (?:in|using))\??$",
         lambda m: _tool("system.theme", {"mode": _theme_mode(m)})),
        (r"^(?:run (?:a |an |the )?|do (?:a |an |the )?|start (?:a |an |the )?)?(?:full )?(?:audio|sound|mic(?:rophone)? and speakers?) (?:check|test|diagnostics?)(?: please)?$|^(?:check|test) (?:my |the )?(?:audio|sound system|mic(?:rophone)? and speakers?)$",
         lambda m: _tool("audio.check", {})),
        (r"^(?:give (?:yourself|pakman|you) (?:some )?eyes|get (?:yourself )?(?:some )?eyes|(?:download|install|get) (?:a |the )?(?:vision|eyes?) model|(?:i want you to|can you) (?:really )?see (?:my screen|pictures|images))$",
         lambda m: _tool("eyes.get", {})),
        (r"^(?:(?:well |ok(?:ay)? |so )?(?:read|look at|check) (?:it|that|this|the screen|my screen)(?: (?:and|then) (?:tell me|explain)(?: (?:it|what it says|about it))?)?|what does (?:it|this|that|the (?:screen|page|search|website|site|error)) say|(?:tell me |explain )?what(?:'s| is) on (?:my|the) screen|what (?:do you see|can you see)(?: on my screen)?)\??$",
         lambda m: _tool("eyes.explain", {})),
        (r"^(?!.*\b(?:music|song|video|movie|youtube|spotify|game)\b).{0,80}\b(?:cannot|can not|can'?t|cant|couldn'?t|could not)\s+hear\s+(?:you|anything|a thing|your voice|it talk)\b.{0,160}$",
         lambda m: _tool("voice.doctor", {})),
        (r"^(?:(?:can you |could you )?(?:pull up|bring up|open|show(?: me)?|go to|take me to) )(?:my |the )?(downloads|documents|desktop|pictures|photos|music|videos|home)(?: folder)?$",
         lambda m: _tool("app.open_path", {"path": {"photos": "pictures"}.get(m.group(1), m.group(1))})),
        (r"^(?:(?:can you |could you )?(?:pull up|bring up|open|show(?: me)?|find|where(?:'s| is)) )?(?:my |the )?(?:last|latest|newest|most recent) (?:download|downloaded file|thing i downloaded|file i downloaded)\??$",
         lambda m: _tool("files.latest_download", {})),
        (r"^(?:pull up|bring up|show(?: me)?|open|check|get(?: me)?) (?:the |today'?s )?(?:weather|forecast)(?: (today|tomorrow))?$",
         lambda m: _tool("weather.get", {"when": "tomorrow" if m.group(1) == "tomorrow" else "today"})),
        (r"^(?:pull up|bring up|show(?: me)?|give me|read(?: me)?|tell me|get(?: me)?|what(?:'s| is)) (?:the |today'?s |some |latest )*(?:news|headlines)(?: today| headlines)?$|^what(?:'s| is) (?:going on|happening) in the world\??$",
         lambda m: _tool("news.headlines", {})),
        (r"^(?:what(?:'s| is) (?:playing|this song|the song|this track|on spotify)(?: right now| now)?|what song is (?:this|playing|on)|who (?:sings|is singing) (?:this|it))\??$",
         lambda m: _tool("media.now", {})),
        (r"^(?:read|show|list|open|pull up)(?: me)? (?:all )?(?:my|the) notes$|^what(?:'s| is| are) (?:in )?my notes\??$", lambda m: _tool("note.list", {})),
        (r"^(?:(?:give me |get me |show me |pull up |open )?directions|navigate|take me|how do i get) to (.{2,80}?)\??$", lambda m: _tool("maps.open", {"place": m.group(1), "how": "directions"})),
        (r"^(?:pull up|bring up|show(?: me)?|open)(?: me)? (?:a |the )?map (?:of|for) (.{2,80})$|^where is (.{2,60}) on (?:a|the) map\??$|^show (.{2,60}) on (?:a|the) map$",
         lambda m: _tool("maps.open", {"place": m.group(1) or m.group(2) or m.group(3)})),
        (r"^(?:is my (?:pc|computer|laptop|cpu|gpu)(?: running| getting)? (?:hot|warm|overheating)|how (?:hot|warm) is my (?:pc|computer|laptop|cpu|gpu)|(?:what(?:'s| is) )?(?:my )?(?:cpu|gpu|pc) temp(?:erature)?)\??$",
         lambda m: _tool("system.info", {})),
        (r"^(?:what(?:'s| is) new|what (?:changes|updates|improvements) (?:have you|did you) (?:made|make|got|get)(?: to yourself)?|what did you (?:change|improve|update|fix)(?: about yourself| in yourself)?|what have you (?:changed|improved|fixed)(?: about yourself)?)\??$",
         lambda m: _tool("pakman.whats_new", {})),
        (r"^(?:(?:can you |could you )?(?:pull up|bring up|show me|show|find|get|search(?: for)?|look up|google)(?: me| us)? )(?:a |an |some |the )?(?:photo|phot|foto|picture|pictre|pitcure|pic|image|imag|photograph|selfie) (?:of |showing )?(.{2,120})$",
         lambda m: _tool("image.show", {"query": m.group(1).strip()}, "Finding a photo.")),
        (r"^(?:what does|what do) (.{2,80}) look like\??$", lambda m: _tool("image.show", {"query": m.group(1).strip()})),
        (r"^(?:play|start|put) (?:it |this |the |that )?(?:song |track )?(?:from the (?:start|beginning|top)|over(?: again)?)$|^(?:restart|replay) (?:the |this |that )?(?:song|track)$|^start (?:it|the song|this song|this track) (?:over|again)$",
         lambda m: _tool("media.control", {"action": "previous"}, "Back to the start of the song.")),
        (r"^(?:(?:open|go to|start|launch) )?spotify(?:,)? (?:and )?play (?:me )?(?:a |some |any )?(?:song|songs|music|something|tunes)(?: for me)?$|^(?:.{0,20}\s)?(?:buy|by) me (?:a |some )?(?:song|music|tunes)$",
         lambda m: _tool("service.go", {"action": "play", "query": "Today's Top Hits", "service": "spotify"}, "Putting on Today's Top Hits on Spotify.")),
        (r"^(?:good ?night|night night|nighty night|i'm (?:going to|gonna|off to) (?:bed|sleep)|going to (?:bed|sleep)|time (?:for|to go to) bed)(?: (?:jarvis|pakman|pac man))?$", lambda m: _tool("briefing.night", {})),
        (r"^(?:(?:can you |could you )?(?:tell|show|give) me |what(?:'s| is| will be) |how(?:'s| is) )?(?:the )?(?:weather|forecast|temperature)(?: (?:like|going to be like))?(?: (?:outside|out|today|right now|now|tomorrow|for tomorrow))?(?: (?:in|for|at) ([a-z .'-]{2,40}?))?(?: (today|tomorrow))?\??$",
         lambda m: _tool("weather.get", {"when": "tomorrow" if "tomorrow" in m.group(0).lower() else "today", **({"place": m.group(1).strip()} if m.group(1) and m.group(1).strip().lower() not in ("today", "tomorrow", "outside") else {})})),
        (r"^(?:is it|will it|is it going to|it's going to) (?:rain|snow|be (?:cold|hot|warm|sunny))(?: (today|tomorrow|tonight|later))?\??$|^do i need (?:a |an )?(?:jacket|coat|umbrella)(?: (today|tomorrow))?\??$|^how (?:cold|hot|warm) is it(?: outside)?\??$|^how(?:'s| is| does) it (?:look )?(?:look )?(?:outside|out there)\??$",
         lambda m: _tool("weather.get", {"when": "tomorrow" if "tomorrow" in m.group(0).lower() else "today"})),
        (r"^find (?:my|our) (?!.*\b(?:about|on|for)\b)((?!phone\b|keys\b|car\b).{2,80}?)(?: file| document| doc| pdf| folder)?$", lambda m: _tool("files.search", {"query": m.group(1).strip()})),
        (r"^(?:list|show)(?: me)? (?:every|all|all of your|all your) (?:abilities|abilit(?:y|ies)|tools|skills|commands)$", lambda m: _tool("abilities.list", {"all": "true"})),
        (r"^(?:give me|read me|tell me|play|do|start|run|what'?s|what is)? ?(?:my |the |a |today'?s )?(?:morning |daily )?(?:briefing|brief|rundown|update for today)$", lambda m: _tool("briefing.run", {})),
        (r"^(?:can you |could you )?(?:generate|make|create|draw|paint|design|render)(?: me| us)? (?:a |an |some )?(?:(wide|widescreen|landscape|tall|portrait|phone) )?(?:picture|image|photo|pic|drawing|painting|illustration|art|artwork|wallpaper|logo|poster)s? (?:of |showing |with |for |that shows )?(.{3,})$",
         lambda m: _tool("image.generate", {"prompt": _img_prompt(m), "size": "wide" if (m.group(1) or "") in ("wide", "widescreen", "landscape") else "tall" if m.group(1) else "square"}, "Making that picture.")),
        (r"^(?:call|phone|ring) (?!me\b)(.+?) (?:at|on) (\+?[\d][\d\s().-]{6,}\d)(?:,)? (?:and |to )(.+)$", lambda m: _tool("calls.ai_call", {"number": m.group(2), "goal": f"(calling {m.group(1).strip()}) {m.group(3).strip()}"})),
        (r"^(?:what happened (?:on|with) (?:the|that|my) (?:ai )?call|how did the call go|(?:show|check) (?:my |the )?(?:ai )?calls?)\??$", lambda m: _tool("calls.status", {})),
        (r"^(?:stop|pause|kill|turn off|shut off|end)(?: the| this| that)? (?:music|song|track|spotify|playback|audio)(?: on spotify| please)?$", lambda m: _tool("media.control", {"action": "pause"}, "Stopped the music.")),
        # Follow-ups after a service search refer to the current player/result; route them to media control instead of asking the model or searching for a song literally named "it".
        (r"^(?:(?:please\s+)?click\s+(?:the\s+)?play(?:\s+button)?(?:\s+(?:for me|on (?:it|the (?:song|track|result)|spotify)))?|click play on (?:(?:the|teh|te) )?(?:song|track|result|that song|that track)(?: (?:in|on) spotify)?)(?:\s+please)?$",
         lambda m: _tool("ui.click", {"name": "Play"}, "Clicking Play in the active app.")),
        (r"^(?:(?:please\s+)?(?:press|hit)\s+play(?:\s+(?:for me|on (?:it|the (?:song|track|result)|spotify)))?|(?:now\s+)?play\s+(?:it|that|the song|the track|the result))(?:\s+please)?$",
         lambda m: _tool("media.control", {"action": "play"}, "Sending play to the current music player.")),
        (r"^(?:it'?s|its|this is) just playing the same song(?: again)?(?:,? (?:pick|play|find) (?:me )?something (?:else|different))?$|^(?:it'?s|its) the same song again$",
         lambda m: _tool("media.control", {"action": "next"}, "Skipping this track.")),
        (r"^(?:(?:stop|pause|skip)(?: the| this)? (?:music|song|track)(?: on spotify)? and )?(?:find|play|put on|pick|give me) (?:me )?something (?:else|different)(?: on spotify)?$|^(?:skip|next)(?: this)?(?: song| track)?$|^(?:skip|change) (?:the |this )?(?:song|track)$",
         lambda m: _tool("media.control", {"action": "next"}, "Skipping to the next song.")),
        (r"^(?:find|play|put on|pick|choose|get)(?: me)? (?:a |some |any )?(?:new |random |good |different )?(?:so+ngs?|music|track|tunes)(?: (?:and|then) play (?:it|them))?(?: on spotify)?(?: not this| instead)?$|^you didn'?t play anything$",
         lambda m: _tool("service.go", {"action": "play", "query": "Today's Top Hits", "service": "spotify"}, "Putting on Today's Top Hits on Spotify. Tell me a song or artist for something specific.")),
        (r"^(?:go to|open|visit) (\S+\.\S+) in (?:pakman'?s|your|the pakman) browser$|^(?:use|in) (?:your|pakman'?s) browser(?: to)? (?:go to|open) (\S+\.\S+)$", lambda m: _tool("browser.go", {"url": m.group(1) or m.group(2)})),
        (r"^(?:show|list|what are) (?:me )?(?:the )?(?:page )?(?:controls|buttons|links)(?: on (?:the|this) page)?$|^what can i click(?: on this page)?$", lambda m: _tool("browser.controls", {})),
        (r"^click (?:number |#|on )?\[?(\d{1,3})\]?$", lambda m: _tool("browser.click", {"n": m.group(1)})),
        (r"^type (.+?) (?:in|into) (?:box |field |number |#)?\[?(\d{1,3})\]?$", lambda m: _tool("browser.type", {"n": m.group(2), "text": m.group(1).strip("'\"")})),
        (r"^read (?:me )?(?:this|the) (?:web ?)?page(?: in (?:your|pakman'?s) browser)?$", lambda m: _tool("browser.page", {})),
        (r"^(?:press enter|hit enter)(?: on the page)?$", lambda m: _tool("browser.enter", {})),
        (r"^close (?:your|pakman'?s|the pakman) browser$", lambda m: _tool("browser.close", {})),
        (r"^(?:send|push|message|ping) (?:me |my phone )?(?:my |the )?(?:morning |daily )?(?:briefing|brief|update)(?: to my phone| on my phone)?$|^(?:send|push) (?:the )?(?:briefing|update) to my phone$", lambda m: _tool("phone.push_briefing", {})),
        (r"^(?:send|push|message|ping) (?:my phone|it to my phone|to my phone)(?: saying| and say|:)?\s*(.+)$", lambda m: _tool("phone.push", {"text": m.group(1).strip()})),
        (r"^(?:call|phone|ring) me(?: up)? (?:and )?(?:with|and read|read) (?:me )?(?:my |the )?(?:morning |daily )?(?:briefing|brief|update|news)$", lambda m: _tool("telephony.brief_call", {})),
        (r"^(?:call|phone|ring) me(?: up)?(?: and)?(?: tell me| say| to say| and say)\s+(.+)$", lambda m: _tool("telephony.call_me", {"message": m.group(1).strip()})),
        (r"^(?:text|sms|message) me(?: and say| saying| that| to say|:)?\s+(.+)$", lambda m: _tool("telephony.text_me", {"message": m.group(1).strip()})),
        (r"^(?:is )?(?:phone|calling|texting)(?: me)?(?: set ?up| working| ready)\??$|^phone status$", lambda m: _tool("telephony.status", {})),
        (r"^(?:preview|check|look at|show me|read) (?:the )?skill (?:at |from )?(\S+)$", lambda m: _tool("skillpack.preview", {"source": m.group(1)})),
        (r"^(?:install|import|add|get) (?:the |a )?skill (?:from |at )?(\S+)$", lambda m: _tool("skillpack.install", {"source": m.group(1)})),
        (r"^(?:list|show) (?:my |the )?(?:installed |imported )?skills$|^what skills (?:do you have|are installed)\??$", lambda m: _tool("skillpack.list", {})),
        (r"^(?:remove|uninstall|delete) (?:the )?skill (?:number |#)?(\d+)$", lambda m: _tool("skillpack.remove", {"id": m.group(1)})),
        (r"^(?:find|show|list|what(?:'s| are| is)) (?:me )?(?:the )?(?:largest|biggest|heaviest) (?:files?|folders?)(?: (?:on|in) (?:my )?(?:computer|pc|disk|drive))?\??$", lambda m: _tool("disk.usage", {})),
        (r"^(?:explain|describe) (?:what(?:'s| is) )?(?:on|happening on|going on (?:on|in)) (?:my )?(?:screen|display)\??$|^what am i looking at\??$", lambda m: _tool("eyes.explain", {})),
        (r"^(?:create|write|make|prepare|give me)(?: me)? (?:a |an )?(?:detailed |full )?(?:report|write-?up|summary) (?:about|on|of) (.+)$", lambda m: _tool("research.run", {"topic": m.group(1).strip(), "depth": "normal"})),
        (r"^(?:inspect|analy[sz]e) (?:my |this |the )?(?:project|codebase)(?: and (?:find|look for|check for|report) (?:any )?(?:bugs|problems|issues|errors))?$|^find (?:the )?bugs in (?:my |this |the )?(?:project|code|repo)$", lambda m: _tool("dev.scan_project", {"path": "."})),
        (r"^fix (?:the |all )?(?:errors|bugs|failures|failing tests?) and (?:re-?)?run (?:the )?tests?$|^(?:run|rerun) (?:the |my )?tests?(?: and fix (?:them|the errors|failures))?$", lambda m: _tool("dev.test", {"path": "."})),
        (rf"^{_NO_SECOND_JOB}(?:create|make|start|build|write)(?: me)? (?:a |an )?(?:(?:new|small|simple|quick|tiny|basic|little) )*(python|node|javascript|web|flask|cli) (app|application|project|program|script|tool)(?: (for|that|to|which) (.+?))?{_TEST_TOO}$",
         lambda m: _tool("code.build", {"spec": (f"a {m.group(1)} {m.group(2)} {m.group(3).lower()} {m.group(4)}" if m.group(4) else "a small starter " + m.group(1) + " application with tests").strip(),
                                        "path": _build_path(m.group(1).lower(), m.group(4)), **({"lang": m.group(1).lower()} if m.group(1).lower() in ("python", "node", "javascript") else {})})),
        (rf"^{_NO_SECOND_JOB}(?:create|make|build|write)(?: me)? (?:a |an )(?:(?:new|small|simple|quick|tiny|basic|little) )*([a-z][\w -]{{1,40}}?) (app|application|program|script|tool|game) in (python|node|javascript){_TEST_TOO}$",
         lambda m: _tool("code.build", {"spec": f"a {m.group(1)} {m.group(2)} in {m.group(3)}", "path": _build_path(m.group(3).lower(), m.group(1)), "lang": m.group(3).lower()})),
        (r"^(?:build|make|create|write)(?: me)? (?:something|anything|a small app|a small project) in (python|node|javascript)$", lambda m: _tool("code.build", {"spec": "Build a polished, practical " + m.group(1) + " command-line task manager with add, list, complete and delete commands, clear help, persistent local storage, and a unittest suite.", "path": "", "lang": m.group(1)})),
        (r"^(?:explain|describe|summari[sz]e|walk me through) (?:this |the |my )?(?:repo|repository|project|codebase)$", lambda m: _tool("dev.scan_project", {"path": "."})),
        (r"^what(?:'s| do i have| have i got| is) (?:planned|on|scheduled)(?: for)? (?:today|my calendar)\??$|^what do i have (?:planned|on|scheduled)(?: today)?\??$|^what(?:'s| is) (?:on )?my (?:day|schedule)(?: today)?\??$", lambda m: _tool("calendar.today", {})),
        (r"^(?:summari[sz]e|recap|tell me) (?:what|everything) i (?:worked on|did|was doing)(?: (yesterday|today|this week|this morning|this afternoon))?\??$", lambda m: _tool("activity.summary", {"when": m.group(1) or "yesterday"})),
        (r"^(?:save|add|keep) (?:this|that|it) as (?:a |my )?(?:project )?note$", lambda m: _tool("note.add", {"text": "(saved from conversation)", "tags": "project"})),
        (r"^what (?:projects|goals|plans) (?:are|do i have|haven'?t i) (?:unfinished|incomplete|still open|open|not (?:done|finished)|left)\??$|^(?:list|show) (?:my )?(?:unfinished|open|active) (?:projects|goals)$", lambda m: _tool("goal.list", {"status": "active"})),
        # organizing = sorting files into subfolders (files.organize, preview first); cleaning = old junk (cleanup.run)
        (r"^(?:organi[sz]e|tidy(?: up)?|sort)(?: out)? (?:my |the )?(downloads|desktop|documents|pictures)(?: folder)?(?: by (?:type|file type|kind))?$",
         lambda m: _tool("files.organize", {"folder": m.group(1)})),
        (r"^(?:undo|reverse) (?:the |that |my )?(?:organi[sz]e|organi[sz]ing|sort(?:ing)?)$", lambda m: _tool("files.organize_undo", {})),
        (r"^clean(?: up| out)? (?:my )?downloads(?: folder)?$", lambda m: _tool("cleanup.run", {"categories": "downloads"})),
        (r"^(?:monitor|watch) (?:this|my|the) (?:project|repo|repository)(?: and tell me when (?:the )?(?:build|tests?) (?:fails?|breaks?))?$", lambda m: _tool("repo.watch", {"path": "."})),
        (r"^(?:create|make|write|draw up|give me)(?: me)? (?:a |an )?(?:complete |full |detailed )?(?:development )?roadmap(?: for (.+))?$", lambda m: _tool("plan.create", {"goal": "Create a complete development roadmap" + (" for " + m.group(1).strip() if m.group(1) else "")})),
        (r"^(?:copy|collect|gather|make|give me|send) (?:the |my |a )?(?:diagnostics?|bug report|debug info|logs?)$|^diagnostics?$|^bug report$", lambda m: _tool("diag.bundle", {})),
        (r"^(?:run|start|do|take) (?:the |a |your )?(?:jarvis )?(?:exam|self[- ]?exam|jarvis test)$|^(?:test|grade|exam) yourself$", lambda m: _tool("exam.run", {})),
        (r"^(?:run|start|do) (?:the )?full (?:jarvis )?(?:exam|test)$", lambda m: _tool("exam.run", {"brain": "true"})),
        (r"^(?:run|start|do) (?:the |a |your )?task (?:benchmark|bench)$|^benchmark (?:your|the) routing$", lambda m: _tool("bench.tasks", {})),
        (r"^(?:compare|benchmark|test) (?:the |my |all )?(?:ai )?models on the task (?:benchmark|bench)$", lambda m: _tool("bench.tasks", {"models": "true"})),
        (r"^(?:what (?:have you|did you) learn(?:ed|t)? from (?:my|your) (?:corrections|mistakes)|(?:show |list )?(?:your )?learned changes)$", lambda m: _tool("learning.changes", {})),
        (r"^approve learned change #?(\d+)$", lambda m: _tool("learning.approve", {"id": m.group(1)})),
        (r"^(?:roll ?back|undo) learned change #?(\d+)$", lambda m: _tool("learning.rollback", {"id": m.group(1)})),
        (r"^(?:turn |make )?(?:the )?(?:screen |display )?(?:brightness|screen|display)(?: up| brighter)$|^(?:turn|make) (?:the )?(?:brightness|screen|display) up$|^(?:brighter|increase (?:the )?brightness|brightness up)$", lambda m: _tool("system.brightness", {"action": "up"})),
        (r"^(?:turn |make )?(?:the )?(?:screen |display )?(?:brightness|screen|display)(?: down| dimmer| lower)$|^(?:turn|make) (?:the )?(?:brightness|screen|display) down$|^(?:dimmer|dim (?:the )?screen|decrease (?:the )?brightness|brightness down)$", lambda m: _tool("system.brightness", {"action": "down"})),
        (r"^(?:compare|check|find|look up|what(?:'s| is)) (?:the )?(?:prices?|cost|deals?)(?: of| for| on)\s+(?:an? |the )?(.+)$|^(?:how much (?:is|are|does|do) )(?:an? |the )?(.+?)(?: cost)?\??$", lambda m: _tool("shop.compare", {"query": (m.group(1) or m.group(2)).strip()})),
        (r"^how much (?:disk |storage |drive )?(?:space|storage|room)(?: do i have| is (?:left|free)| have i got)?(?: left| free)?\??$|^(?:how full|what(?:'s| is) (?:the )?(?:free|left)) (?:is )?(?:my )?(?:disk|drive|storage|space)\??$|^(?:disk|storage|drive) (?:space|usage)\??$", lambda m: _tool("disk.usage", {})),
        (r"^what(?:'s| is) (?:using|eating|hogging|taking) (?:up )?(?:all )?(?:my )?(?:cpu|processor|ram|memory|resources)\??$|^(?:top|running) processes$", lambda m: _tool("system.processes", {"sort": "cpu"})),
        (r"^(?:add|make|save|write)(?: me)? a note(?: that| to self| saying|:)?\s+(.+)$", lambda m: _tool("note.add", {"text": m.group(1).strip()})),
        (r"^(?:check|scan|review|how(?:'s| is)|is) (?:my )?(?:pc|computer|system)?\s*(?:security|safe|secure|ok|ok\?|infected)\??$|^check my security$|^(?:any|are there any) (?:threats?|viruses|malware|alerts?|problems?)(?: on (?:my )?(?:pc|computer))?\??$|^(?:am i|is my pc) (?:safe|secure|hacked|infected)\??$", lambda m: _tool("security.status", {})),
        (r"^(?:find|look for|check for|scan for) (?:any )?(?:viruses|malware|threats?)(?: or (?:viruses|malware|threats?))?(?: on (?:my )?(?:device|computer|pc|machine|system))?\??$|^(?:scan|check) (?:my )?(?:device|computer|pc|machine|system) for (?:any )?(?:viruses|malware|threats?)(?: or (?:viruses|malware|threats?))?\??$",
         lambda m: _tool("security.scan_files", {}, "I'll check configured folders for suspicious files; this is a heuristic scan, not a full antivirus scan.")),
        (r"^(?:fix|find|set ?up|config(?:ure)?|check|test) (?:my |the )?(?:mic|microphone)$|^(?:my )?(?:mic|microphone) (?:isn'?t|is not|doesn'?t|does not|not) (?:working|work|picking up)|^(?:you )?(?:can(?:'|no)?t|cannot|can not|don'?t|do not|aren'?t|are not) (?:hear|hearing|picking up) me(?: at all| well| properly)?$|^(?:why )?(?:can'?t|can not) you hear me\??$|^(?:i )?(?:can'?t|cannot) get you to hear me$", lambda m: _tool("mic.autoconfig", {}, "Say something for three seconds")),
        (r"^(?:say|read|tell me) (?:the rest|that all|it all|all of (?:that|it)|that out|it out|that to me|that out loud)$|^(?:read|say) (?:that|it)(?: (?:out loud|aloud|to me|again|all))?$|^(?:go on|continue reading|keep reading)$", lambda m: _tool("voice.read_last", {})),
        (r"^(?:free up|clear up|make) (?:some )?(?:storage|space|disk space|room)(?: on my (?:pc|computer|drive|disk))?$|^(?:clean|clear)(?: out| up)? my (?:pc|computer|disk|drive|storage)$|^clean ?up(?: my (?:pc|computer))?$|^what(?:'s| is) (?:taking|using) (?:up )?(?:all )?(?:my )?(?:space|storage)\??$", lambda m: _tool("cleanup.run", {})),
        (r"^(?:clean|clear)(?: out| up)? my (?:pc|computer|disk|drive|storage|junk)(?: for real| now| properly)$|^(?:actually |really )(?:delete|clean|clear) (?:the )?(?:junk|cache|trash|temp files?)$|^(?:yes,? )?(?:go ahead and )?(?:delete|clean|clear) (?:the )?(?:junk|cache|trash|temp files?)$", lambda m: _tool("cleanup.run", {"apply": "true"})),
        (r"^(?:recode|rewrite|upgrade|improve|fix|update|make better|get better|level up|evolve) (?:yourself|your(?: own)? code|itself)$|^(?:make yourself|get) (?:better|smarter|faster)$|^improve(?: yourself)?(?: now)?$", lambda m: _tool("evolve.run", {}, "Starting a self-improvement round")),
        (r"^(?:help|assist) (?:me )?with (?:my )?homework$|^(?:do|take over|handle) my homework$", lambda m: _tool("school.homework", {})),
        (r"^(?:while i(?:'m| am) (?:away|gone|out|at \w+|sleeping|asleep)|i(?:'m| am) (?:leaving|going (?:out|to \w+)|heading out|off to \w+),?|(?:i(?:'ll| will) be (?:away|gone|out))[^,]*,?)\s*(.*)$", lambda m: _tool("autopilot.start", {"goal": (m.group(1) or "").strip() or "keep working on what I asked and prepare a summary"}, "On it while you're away")),
        (r"^(?:configure|set up|change|fix) (?:this|that|what i(?:'m| am) (?:looking at|on)|what(?:'s| is) on my screen)(?: for me)?$", lambda m: _tool("screen.agent", {"goal": "configure or fix whatever settings are on the screen right now, as the user would want"})),
        (r"^(?:run|execute|type) (.+?) (?:in|on) (?:the )?(?:terminal|cmd|command prompt|powershell|shell)$|^(?:in|on) (?:the )?(?:terminal|cmd|command prompt|powershell),? (?:run|type) (.+)$", lambda m: _tool("terminal.run", {"command": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:(?:turn|switch) )?do not disturb(?: (on|off))?$|^(?:(?:turn|switch) )(on|off) do not disturb$|^(?:silence|mute) (?:my )?notifications$|^(?:turn|switch) (on|off) (?:my )?notifications$", lambda m: _tool("system.dnd", {"on": "false" if "off" in m.group(0).split("do not disturb")[-1] + m.group(0).split("do not disturb")[0] and "silence" not in m.group(0) and "mute" not in m.group(0) else "true"})),
        (r"^(?:start |begin |turn on )dictation(?: mode)?$|^(?:let me )?dictate$|^type what i say$", lambda m: _tool("dictate.mode", {"on": "true"})),
        (r"^(?:stop|end|turn off) dictation(?: mode)?$", lambda m: _tool("dictate.mode", {"on": "false"})),
        (r"^(?:record|capture) (?:my )?screen(?: for (\d+) seconds?)?$", lambda m: _tool("screen.record", {"seconds": m.group(1) or "10"})),
        (r"^track (?:my )?(?:package|parcel|order|shipment)?\s*#?([0-9a-z ]{10,30})$", lambda m: _tool("track.package", {"number": m.group(1)})),
        (r"^(?:remember )?(.+?)'?s birthday is (?:on )?(.+)$", lambda m: _tool("person.birthday_add", {"name": m.group(1), "date": m.group(2)})),
        (r"^(?:upcoming |any )?birthdays?(?: coming up| soon| this month)?\??$|^whose birthday is (?:coming up|soon)\??$", lambda m: _tool("person.birthdays", {})),
        (r"^(?:play |watch |show me )?(?:another|the next|a different|next) (?:one|video|result|clip)$|^(?:next|skip)(?: video)?$|^something else$", lambda m: _tool("service.go", {"action": "next", "query": "", "service": "youtube"}, "Next one")),
        (r"^(?:(?:please|can you|could you|try to|please try to)\s+)*(?:play|put on)\s+(.+?)\s+(?:on|in) spotify\s+(?:and|but)\s+(?:also\s+)?(?:click(?:ing)?|press(?:ing)?|hit(?:ting)?)\s+(?:the\s+)?play(?:\s+button)?(?:\s+for me)?$",
         lambda m: _tool("service.go", {"action": "play", "query": m.group(1).strip(), "service": "spotify"}, f"Playing {m.group(1).strip()} on Spotify")),
        (r"^(?:please\s+|can you\s+|could you\s+|hey\s+)?(play|put on|listen to|stream|shuffle|queue|watch|search for|search|find|look up|look for|shop for|buy|open|launch|go to|pull up|show me)\s+(.+?)\s+(?:on|in|with|using|via|from|at)\s+(?:my\s+|the\s+)?(" + ALIAS_PATTERN + r")(?:\s+app)?$",
         lambda m: None if re.search(r"\b(?:and|then)\s+(?:check|look|see|read|find|search|tell|reply|send|open|close)\b", m.group(2)) else
         _tool("service.go", {"action": _svc_action(m.group(1)), "query": m.group(2).strip(), "service": m.group(3).strip().lower()}, f"On it - {m.group(1)} {m.group(2).strip()} on {m.group(3).strip()}")),
        (r"^(?:please\s+|can you\s+|could you\s+)?(?:open|launch|go to|start|pull up)\s+(?:my\s+|the\s+)?(" + ALIAS_PATTERN + r")(?:\s+app)?$",
         lambda m: _tool("service.go", {"action": "open", "query": "", "service": m.group(1).strip().lower()})),
        (r"^(?:show me|look at|check|see|scan)\s+(?:what(?:'s| is) on\s+)?(?:my|the)\s+(?:screen|display|monitor)$", lambda m: _tool("screen.read", {}, "Reading the screen")),
        (r"^why (?:was|is|did) (?:that|it|the last (?:one|thing|request)) (?:so )?(?:slow|laggy|take (?:so )?long|wrong|bad|off)$|^why did (?:you|that) (?:do|say|pick|choose|open|play) (?:that|it|what you did)$|^what (?:did you|have you) (?:just )?(?:hear|do|done)(?: just now| me say)?$|^what just happened$|^explain what (?:just )?happened$|^debug (?:that|the last (?:one|request))$", lambda m: _tool("diag.last", {})),
        (r"^(?:what(?:'s| is)|why(?:'s| is)) (?:making|slowing) you (?:slow|down)$|^what was (?:the )?slowest(?: request| thing)?$", lambda m: _tool("diag.slow", {})),
        (r"^(?:show|list|what were) (?:my |the )?(?:last|recent) (?:requests|things you did|things i asked)$|^request log$", lambda m: _tool("diag.recent", {})),
        (r"^how do i sound$|^(?:what(?:'s| is) )?my (?:mood|tone)(?: right now)?$|^do i sound (?:angry|upset|tense|stressed|tired|mad|frustrated|annoyed|off|different)$|^(?:am i|do i seem) (?:angry|upset|stressed|tense|tired|mad|annoyed)$|^how(?:'m| am) i (?:doing|feeling|sounding)$", lambda m: _tool("tone.status", {})),
        (r"^(?:how (?:have|has) i been(?: sounding)?(?: lately| this week)?|mood report|tone report|my mood (?:this|over the) week)$", lambda m: _tool("tone.report", {})),
        (r"^(?:forget|delete|clear) (?:my )?(?:mood|tone)(?: history| data| notes)?$", lambda m: _tool("tone.forget", {})),
        (r"^(?:turn|switch) (on|off) (?:the )?(?:mood|tone)(?: hints?| detection| sensing| reading)$", lambda m: _tool("tone.enable", {"on": "true" if m.group(1) == "on" else "false"})),
        (r"^(?:forget|clear) (?:what we were (?:just )?(?:talking|saying)(?: about)?|the conversation|our (?:last )?conversation|the context)$", lambda m: _tool("dialog.forget", {})),
        (r"^(?:what(?:'s| is) your personality|how are you (?:set up|configured|tuned)|show (?:your )?(?:personality|style)(?: settings)?)$", lambda m: _tool("style.show", {})),
        (r"^(?:nudge|reminder|suggestion) status$|^what (?:reminders|nudges|suggestions) (?:have you|did you) (?:sent|given|made)$|^what have you (?:been )?(?:nudging|reminding) me (?:about|of)$", lambda m: _tool("nudges.status", {})),
        (r"^(?:turn|switch) (on|off) (?:hands[- ]?free|wake[- ]?(?:word[- ]?)?free|no[- ]wake[- ]word)(?: (?:mode|listening))?$|^(?:listen|stay awake) (?:to me )?(?:without (?:the )?wake word )?(?:when|while) i(?:'m| am) at (?:my|the) (?:desk|computer)$|^(?:stop|don'?t) (?:need|requir)(?:ing|e) the wake word at my desk$", lambda m: _tool("wakefree.set", {"on": "false" if (m.group(1) == "off" or (m.group(0) or "").startswith(("stop", "don"))) else "true"})),
        (r"^(?:turn|switch) (on|off) (?:the )?(?:desk |presence )?(?:camera|webcam)(?: presence| desk)?(?: check| detection| sensing)?$", lambda m: _tool("wakefree.set", {"on": "true", "camera": "true" if m.group(1) == "on" else "false"})),
        (r"^(?:am i|are you able to see me) (?:at (?:my|the) desk|here|present)\??$|^presence status$|^how long have i been (?:here|at (?:my|the) (?:desk|computer)|working)$", lambda m: _tool("presence.status", {})),
        (r"^(?:handle|go through|sort out|deal with|take care of|clear out|triage|work through)\s+(?:all\s+)?(?:of\s+)?(?:my\s+)(?:unread\s+)?(inbox|e-?mails?|mail|messages)(?:\s+(?:in the background|for me))?$",
         lambda m: _tool("autopilot.start", {"goal": "Go through my unread email: triage it, summarise what matters, and DRAFT replies for anything that needs one (save drafts as notes or files). Do not send, delete or move anything - queue it for my approval."}, "Working on your inbox in the background")),
        (r"^autopilot\s*[:,]\s*(.{8,300})$|^(?:in the background|in the background please)[:,]?\s+(.{8,300})$|^((?:go through|sort|organi[sz]e|tidy|clean|research|summari[sz]e|review|triage|draft|compile|look into|investigate|collect|gather|prepare|plan|audit|scan|catalogue|categori[sz]e)\b.{4,280}?)\s+in the background$", lambda m: _tool("autopilot.start", {"goal": (m.group(1) or m.group(2) or m.group(3)).strip()}, "On it in the background")),
        (r"^(?:make|build|create|give)(?: me)? (?:a )?(?:better|smarter|improved) version of (?:yourself|pakman)(?: pakman)?$", lambda m: _tool("evolve.run", {})),
        (r"^(?:autopilot|background jobs?)(?: status)?$|^what(?:'s| is) (?:autopilot|the (?:background )?job|the autopilot) (?:doing|up to)$", lambda m: _tool("autopilot.status", {})),
        (r"^(?:show|list|what(?:'s| are| is)) (?:my |the )?(?:checkpoints?|(?:actions? )?(?:waiting|pending)(?: for (?:my )?(?:approval|ok))?|pending (?:approvals?|actions?))$|^what(?:'s| is) waiting for (?:my )?(?:approval|ok)$", lambda m: _tool("autopilot.checkpoints", {})),
        (r"^(?:cancel|stop) (?:the )?autopilot(?: job)?$", lambda m: _tool("autopilot.cancel", {})),
        # "message sam ON WHATSAPP saying hi": the app is how to send, not part of the message (it used to send "on whatsapp saying hi")
        (r"^(?:send\s+(?:an?\s+)?(?:text|sms|email|e-mail|whatsapp|message)\s+to|(?:text|sms|whatsapp|email|message|dm))\s+((?:my\s+)?(?!my\b|me\b|the\b)[\w'.-]+)\s+on\s+(whatsapp|telegram|signal|sms|text|email)\b\s*(?:saying|that|to say|:)?\s*(.+)$",
         lambda m: _tool("message.send", {"to": m.group(1), "text": m.group(3).strip(), "via": {"text": "sms"}.get(m.group(2), m.group(2))})),
        (r"^(?:send\s+(?:an?\s+)?(?:text|sms|email|e-mail|whatsapp|message)\s+to|(?:text|sms|whatsapp|email|message|dm))\s+((?:my\s+)?(?!my\b|me\b|the\b)[\w'.-]+)\s+(?:saying|that|to say|:)?\s*(.+)$",
         lambda m: _tool("message.send", {"to": m.group(1), "text": m.group(2).strip(), **({"via": _text_via(m.group(0).split(m.group(1))[0])} if _text_via(m.group(0).split(m.group(1))[0]) else {})})),
        (r"^(?:what am i (?:doing|working on)(?: right now)?|what window am i (?:in|on)|what(?:'s| is) (?:in )?front of me)$", lambda m: _tool("activity.now", {})),
        (r"^what (?:was i|did i|have i been)\s+(?:doing|working on|do|up to)(?:\s+(.+))?$", lambda m: _tool("activity.summary", {"when": (m.group(1) or "today").strip()})),
        (r"^(?:summari[sz]e|show|give me)\s+(?:my\s+)?(?:activity|screen time|day)(?:\s+(?:for\s+)?(.+))?$", lambda m: _tool("activity.summary", {"when": (m.group(1) or "today").strip()})),
        (r"^(?:show|give me)\s+(?:my\s+)?(?:activity )?timeline(?:\s+(?:for\s+)?(.+))?$", lambda m: _tool("activity.timeline", {"when": (m.group(1) or "today").strip()})),
        (r"^how (?:much time|long) (?:did|have) i (?:spend|spent|been)\s+(?:on|in|using)\s+(.+?)(?:\s+(today|yesterday|this week|this morning|this afternoon))?$", lambda m: _tool("activity.search", {"query": m.group(1).strip(), "when": m.group(2) or ""})),
        (r"^when (?:was|did) i (?:last )?(?:look(?:ing)? at|read(?:ing)?|open(?:ed)?|on|using|in|visit(?:ed)?)\s+(.+?)\??$", lambda m: _tool("activity.search", {"query": m.group(1).strip()})),
        (r"^(?:turn|switch)\s+(on|off)\s+(?:activity|screen) (?:tracking|timeline|logging)$|^(start|stop)\s+(?:tracking|logging)\s+(?:my\s+)?activity$", lambda m: _tool("activity.enable", {"on": "true" if (m.group(1) or m.group(2)) in ("on", "start") else "false"})),
        (r"^pause\s+(?:the\s+)?(?:activity|screen)(?: tracking)?(?:\s+for\s+(an?|\d+)\s*(minutes?|mins?|hours?|hrs?))?$", lambda m: _tool("activity.pause", {"minutes": 60 if not m.group(1) else (1 if m.group(1) in ("a", "an") else int(m.group(1))) * (60 if m.group(2).startswith(("hour", "hr")) else 1)})),
        (r"^(?:resume|unpause)\s+(?:the\s+)?activity(?: tracking)?$", lambda m: _tool("activity.pause", {"minutes": 0})),
        (r"^forget\s+(?:the\s+)?last\s+(\d+)\s*(minutes?|mins?|hours?|hrs?)\s+of\s+(?:my\s+)?activity$", lambda m: _tool("activity.forget", {"minutes": int(m.group(1)) * (60 if m.group(2).startswith(("hour", "hr")) else 1)})),
        (r"^(?:clear|delete|wipe)\s+(?:all\s+)?(?:of\s+)?my\s+activity(?: history| tracking)?$", lambda m: _tool("activity.clear", {})),
        (r"^(?:activity|screen)(?: tracking)? status$", lambda m: _tool("activity.status", {})),
        (r"^(?:look (?:this|that|it) up|search (?:for )?(?:this|that) (?:error|message))$|^(?:explain|what(?:'s| is| does)) (?:this|that) (?:error|message) (?:and )?(?:look it up|search it)$", lambda m: _tool("eyes.explain", {"lookup": "true"})),
        (r"^(?:explain|what(?:'s| is| does)) (?:this|that)(?: (?:error|message|dialog|warning|page|code|screen|output))?(?: (?:say|mean))?(?: on (?:my )?screen)?$|^what does (?:this|that) (?:mean|say)$|^help me with (?:this|that)(?: error)?$|^why (?:is|am i getting) (?:this|that)(?: error)?$", lambda m: _tool("eyes.explain", {})),
        (r"^(?:remember|learn|memori[sz]e)\s+(?:this|that|it)\s+(?:object\s+)?as\s+(?:an?\s+|my\s+|the\s+)?(.+?)(?:\s+(?:from|on|using)\s+(?:my\s+)?(camera|webcam|screen))?$|^(?:this|that) is (?:an?\s+|my\s+)(.+?)\s*,?\s*(?:remember|learn) (?:it|that)$", lambda m: _tool("objects.teach", {"label": (m.group(1) or m.group(3)).strip(), "source": "screen" if (m.group(2) or "") == "screen" else "camera"})),
        (r"^(?:what|which) (?:object|thing|item) (?:is this|am i (?:holding|showing)|is that)$|^what am i (?:holding|showing you)(?: up)?$|^(?:identify|recogni[sz]e) (?:this|that|what i(?:'m| am) holding)(?: object)?(?:\s+(?:with|on|using|from)\s+(?:my\s+)?(camera|webcam|screen))?$|^do you (?:recogni[sz]e|know) (?:this|that|what(?:'s| is) this)\??$", lambda m: _tool("objects.identify", {"source": "screen" if (m.group(1) or "") == "screen" else "camera"})),
        (r"^(?:no,?\s*)?(?:that(?:'s| is)|it(?:'s| is)) actually (?:an?\s+|my\s+|the\s+)?(.+)$|^you got (?:that|it) wrong,?\s*(?:it(?:'s| is)|that(?:'s| is))\s+(?:an?\s+|my\s+|the\s+)?(.+)$", lambda m: _tool("objects.correct", {"label": (m.group(1) or m.group(2)).strip()})),
        (r"^(?:what|which) objects (?:do you know|have i (?:taught|shown) you)$|^(?:list|show) (?:my |the )?(?:taught |known )?objects$", lambda m: _tool("objects.list", {})),
        (r"^forget (?:the )?object\s+(.+)$", lambda m: _tool("objects.forget", {"label": m.group(1).strip()})),
        (r"^(?:speed|latency|performance) (?:report|check|status)$|^(?:why|how come) (?:are you|is it|is pac ?man) (?:so )?(?:slow|laggy|taking so long)$|^how fast are you$|^are you slow$", lambda m: _tool("speed.report", {})),
        (r"^(?:(normal|developer|dev|research|operator|computer|sysadmin|system|learning|study|safe|read[- ]only|everyday|coding)\s+mode|(?:switch|go|change|enter|turn on)(?: to| into)?\s+(normal|developer|dev|research|operator|computer|sysadmin|system|learning|study|safe|read[- ]only|everyday|coding)(?:\s+mode)?)$", lambda m: _tool("mode.set", {"mode": m.group(1) or m.group(2)})),
        (r"^(?:who (?:should|do) i (?:follow up|follow-up|reach out|contact|call)(?: with| to)?(?: today| now| this week)?|follow[- ]?ups?(?: list)?|who needs (?:a )?follow[- ]?up)$", lambda m: _tool("crm.followups", {})),
        (r"^(?:how(?:'s| is| are) (?:my )?(?:business|deals|pipeline|sales)(?: doing| going)?|(?:show |what(?:'s| is) )?(?:my )?(?:sales )?pipeline|business (?:status|report|summary))$", lambda m: _tool("crm.pipeline", {})),
        (r"^(?:show|list|what are)(?: me)?(?: my| the)?\s*(open |won |lost |all )?deals$", lambda m: _tool("crm.deals", {"stage": (m.group(1) or "open").strip()})),
        (r"^(?:(?:give me |show me |read )?(?:my |the )?(?:weekly (?:summary|review|digest|report)|week in review)|how was my week)$", lambda m: _tool("digest.weekly", {})),
        (r"^(?:(?:tell me about|pull up|show me|what do i know about) (?:my )?(?:customer|client|contact|lead)|what(?:'s| is) the (?:status|story) (?:with|on)) ([\w'.-]+(?: [\w'.-]+)?)$", lambda m: _tool("crm.customer", {"who": m.group(1)})),
        (r"^(?:mark|move|set) (?:the )?(.+?) deal (?:as|to) (lead|contacted|quoted|negotiating|won|lost|closed|dead)$", lambda m: _tool("crm.deal_move", {"ref": m.group(1).strip(), "stage": m.group(2)})),
        (r"^log (?:a |an )?(call|email|meeting|message|text|visit|note) (?:with|to|for) ([\w'.-]+)(?:[:,]? (.+))?$", lambda m: _tool("crm.log", {"who": m.group(2), "kind": m.group(1), "note": m.group(3) or ""})),
        (r"^(?:back ?up|save a backup)(?: of)?(?: everything| my data| pacman| now| all)?(?: now)?$", lambda m: _tool("backup.auto_run", {"force": "true"})),
        (r"^(?:backup|backups) (?:status|list)$|^(?:when was|show)(?: the| my)? (?:last )?backups?(?: made| taken)?$", lambda m: _tool("backup.auto_status", {})),
        (r"^(?:learn that|make that instant|make that a shortcut|save that as a shortcut|learn that shortcut|remember that shortcut)$", lambda m: _tool("phrases.learn", {})),
        (r"^learn (?:the )?shortcut (.+)$", lambda m: _tool("phrases.learn", {"phrase": m.group(1).strip()})),
        (r"^(?:what|which) shortcuts? (?:could|can|should) (?:you|i) (?:learn|make)(?: instant)?$|^suggest (?:some )?shortcuts$", lambda m: _tool("phrases.suggest", {})),
        (r"^(?:list|show)(?: me)?(?: my| the)?(?: learned)? shortcuts$|^what shortcuts (?:do you know|have you learned)$", lambda m: _tool("phrases.list", {})),
        (r"^(?:forget|delete|remove) (?:the )?shortcut (.+)$", lambda m: _tool("phrases.forget", {"phrase": m.group(1).strip()})),
        (r"^(?:what|which) mode (?:are you|am i) in$|^(?:current )?mode(?: status)?$", lambda m: _tool("mode.status", {})),
        (r"^(?:can (?:my|this) (?:pc|computer|machine) run (?:you|this|it)|hardware (?:check|report)|check (?:my )?hardware|will (?:the|this|my) model run)(?: well)?$", lambda m: _tool("hardware.check", {})),
        (r"^(?:audit yourself|self[- ]?audit|what(?:'s| is) (?:wrong|weak|broken|missing) (?:with|in) (?:you|pac ?man)|check yourself(?: for problems)?|what needs fixing)$", lambda m: _tool("audit.self", {})),
        (r"^(?:self[- ]?train(?:ing)?|training)\s+(?:status|progress)$|^how(?:'s| is) (?:the )?self[- ]?train(?:ing)?(?: going)?$|^(?:are you|can you) (?:ready to )?(?:train|train yourself|self[- ]?train)\??$", lambda m: _tool("selftrain.status", {})),
        (r"^what (?:did|have) you (?:learn|learned) (?:this|last) (?:week|month)$|^weekly learning (?:report|summary)$|^what have you (?:picked up|learned) (?:lately|recently|this week)$", lambda m: _tool("selftrain.report", {})),
        (r"^(?:turn|switch) (on|off) (?:self[- ]?train(?:ing)?|self[- ]?learning|auto[- ]?train(?:ing)?)$|^(enable|disable) (?:self[- ]?train(?:ing)?|auto[- ]?train(?:ing)?)$", lambda m: _tool("selftrain.enable", {"on": "false" if (m.group(1) or m.group(2)) in ("off", "disable") else "true"})),
        (r"^(?:train|improve) yourself(?: now)?$|^(?:start|run) (?:a )?(?:self[- ]?train(?:ing)?|training|fine[- ]?tun(?:e|ing))(?: run)?(?: now)?$", lambda m: _tool("selftrain.run", {})),
        (r"^roll ?back (?:the |your )?(?:model|training|self[- ]?train(?:ing)?)$|^undo (?:the )?(?:self[- ]?train(?:ing)?|training|model update)$", lambda m: _tool("selftrain.rollback", {})),
        (r"^(?:how are you (?:improving|evolving)|what (?:have you|did you) (?:improved|fixed|taught yourself)(?: lately| recently| today)?|self[- ]?improvement (?:status|report)|what are you working on)\??$", lambda m: _tool("evolve.status", {})),
        (r"^(?:no,? )?(?:i'?m okay,? )?(?:just )?(?:fix|improve|upgrade|update|debug) (?:your ?self|your (?:own )?code)(?:,? (?:just )?make (?:your ?self|it) (?:a lot |way |much )?(?:smarter|better))?.*$|^(?:just )?make your ?self (?:a lot |way |much )?(?:smarter|better|faster)$|^(?:teach|train) your ?self(?: more)?$", lambda m: _tool("evolve.run", {})),
        (r"^(?:work on|fix|improve|upgrade) yourself(?: now)?$|^(?:run a )?self[- ]?improvement(?: cycle)?(?: now)?$", lambda m: _tool("evolve.run", {})),
        (r"^(?:approve|install) (?:the )?(?:improvement|fix|upgrade) (\w{8})$", lambda m: _tool("evolve.approve", {"id": m.group(1)})),
        (r"^undo (?:your )?(?:last )?(?:self[- ]?(?:change|improvement)|change)$", lambda m: _tool("evolve.undo", {})),
        (r"^(?:quit|exit|close|shut ?down|turn off|stop) (?:pac ?man|yourself|the assistant)$|^(?:goodbye|good bye|bye) pac ?man$", lambda m: _tool("pacman.quit", {})),
        (r"^scan\s+(?:this |the |that |my )?(?:barcode|bar code|qr(?: code)?)(?:\s+(?:with|on|using|from)\s+(?:my\s+)?(camera|webcam|screen))?$", lambda m: _tool("eyes.codes", {"source": "camera" if (m.group(1) or "") in ("camera", "webcam") else "screen"})),
        (r"^(?:research|look into|investigate|dig into|find out about)\s+(.+?)\s+(?:overnight|tonight|while i(?:'m| am)? (?:sleep|asleep|sleeping)|while i sleep)$|^(?:overnight|night)\s+research\s+(?:on|about|into)\s+(.+)$|^queue (?:research|a research job)\s+(?:on|about|for)\s+(.+?)(?:\s+(?:overnight|for tonight))?$", lambda m: _tool("overnight.queue", {"topic": (m.group(1) or m.group(2) or m.group(3)).strip()})),
        (r"^what did you (?:find|research|learn)(?: for me)? (?:overnight|last night|while i (?:slept|was asleep))$|^(?:any )?(?:overnight|night) (?:results|reports?|research)$|^(?:show|list) (?:my )?overnight (?:research|queue|reports|jobs)$", lambda m: _tool("overnight.list", {})),
        (r"^(?:show|read|open)\s+overnight\s+(?:report|research|job)\s+#?(\d+)$", lambda m: _tool("overnight.show", {"id": m.group(1)})),
        (r"^cancel\s+overnight\s+(?:report|research|job)\s+#?(\d+)$", lambda m: _tool("overnight.cancel", {"id": m.group(1)})),
        (r"^run\s+(?:the\s+)?overnight\s+(?:research|queue|jobs?)\s+now$", lambda m: _tool("overnight.run_now", {})),
        (r"^(?:learn|enroll|enrol|remember|train|teach (?:yourself|you)) (?:my|the owner'?s?) voice$|^(?:learn|recogni[sz]e) (?:who i am|me by (?:my )?voice)$", lambda m: _tool("voice.enroll", {})),
        (r"^(?:(?:turn|switch) (?:on|off) guest mode|(?:enable|disable|end|stop|start) guest mode|guest mode(?: (?:on|off))?)(?:\s+for\s+(?:an?|\d+)\s*(?:minutes?|mins?|hours?|hrs?))?$", lambda m: _tool("voice.guest", {"minutes": _guest_minutes(m.group(0))})),
        (r"^(?:i\s+)?(?:can(?:'|no)?t|cannot|can not|couldn't)\s+hear\s+(?:you|your voice|anything|a thing)(?:\s+(?:talk|speak|at all))?$|^(?:i\s+)?(?:don't|do not|didn't)\s+hear\s+(?:you|your voice|anything)$|^(?:there'?s\s+)?no\s+(?:sound|voice|audio)(?:\s+(?:from you|coming out))?$|^(?:fix|check|test)\s+(?:your|the)\s+(?:voice|sound|speakers?|audio)$|^voice\s+(?:doctor|test|check)$|^(?:speak|talk)\s+louder$|^you(?:'re|\s+are)\s+(?:too\s+)?(?:quiet|silent|muted)$", lambda m: _tool("voice.doctor", {})),
        (r"^(?:every|each)\s+(morning|day|weekday|evening|night)\s+(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?)\s*,?\s*(?:please\s+)?(?:can you\s+)?(?:and\s+)?(.{6,})$",
         lambda m: _tool("schedule.add", {"when": f"every {m.group(1)} at {m.group(2)}", "prompt": m.group(3)}, f"Scheduled for every {m.group(1)} at {m.group(2)}")),
        (r"^(?:start|begin|run)\s+my\s+(?:day|morning|morning routine)$|^morning routine$", lambda m: _tool("protocol.run", {"name": "morning"})),
        (r"^(?:find|search|look)(?: for)?\s+(?:all\s+)?(?:my|the|a)?\s*(?:files?|documents?|docs?|essays?|papers?|pdfs?|reports?|presentations?|spreadsheets?)\s+(?:about|on|called|named|for|with|mentioning)\s+(.+)$", lambda m: _tool("files.search", {"query": m.group(1)})),
        (r"^(?:find|where(?:'s| is)|locate|pull up)\s+my\s+(.+?)\s+(?:essay|paper|document|doc|pdf|report|file|presentation|spreadsheet)s?$", lambda m: _tool("files.search", {"query": m.group(1)})),
        (r"^(?:speaker|voice) (?:check|lock|id) status$|^who (?:can|will) you (?:listen|talk) to$|^whose voice do you (?:listen|respond) to$", lambda m: _tool("voice.speaker_status", {})),
        (r"^(?:why did (?:that|the last command|it|my last command) (?:fail|break|error(?: out)?)|what went wrong(?: with that)?|explain (?:that|the last|my last) (?:error|failure|command)|what'?s wrong with (?:that|my last command))$", lambda m: _tool("terminal.explain_last", {})),
        (r"^(?:show |list )?(?:my )?(?:recent|last) (?:terminal )?commands$", lambda m: _tool("terminal.recent", {})),
        (r"^(?:check|list|show) (?:my |the )?(?:watched )?(?:repos|repositories|git repos)$|^watched repos$", lambda m: _tool("repo.list", {})),
        (r"^(?:stop watching|unwatch)\s+(?:the\s+)?(?:repo|repository)\s+(.+)$", lambda m: _tool("repo.watch", {"path": m.group(1).strip(), "remove": "true"})),
        (r"^watch\s+(?:the\s+)?(?:repo|repository)\s+(.+)$", lambda m: _tool("repo.watch", {"path": m.group(1).strip()})),
        (r"^(?:check|how(?:'s| is)|status of)\s+(?:my |the )?(?:repo|git repo|repository)(?:\s+(?:at |in |for )?(.+))?$", lambda m: _tool("repo.check", {"path": (m.group(1) or "").strip()})),
        (r"^(?:record|start recording|please record)\s+(?:this |the |my |our )?(lecture|class|meeting|call|talk|seminar|session|discussion)(?:\s+(?:called|named|for|on|about)\s+(.+))?$", lambda m: _tool("lecture.start", {"title": (m.group(2) or "").strip() or m.group(1).title()}, "Starting the recording")),
        (r"^(?:stop|end|finish)\s+(?:the\s+|this\s+)?(?:recording|lecture(?: recording)?)$|^(?:that'?s|that is) (?:the end of )?(?:the )?(?:lecture|class|meeting)(?: (?:now|done))?$", lambda m: _tool("lecture.stop", {})),
        (r"^(?:am i|are you) recording$|^(?:recording|lecture) status$", lambda m: _tool("lecture.status", {})),
        (r"^(?:(?:list|show) )?(?:my )?(?:lectures|recordings)$", lambda m: _tool("lecture.list", {})),
        (r"^(?:show|open|read|get)\s+(?:me\s+)?(?:the\s+)?(notes|transcript|to-?dos?|deadlines)\s+(?:for|from|of)\s+(?:lecture\s+)?#?(\d+)$", lambda m: _tool("lecture.show", {"id": m.group(2), "part": {"notes": "notes", "transcript": "transcript"}.get(m.group(1), "todos")})),
        (r"^what did (?:the )?(?:professor|teacher|prof|instructor|speaker|they|he|she|we)\s+(?:say|talk|cover|go over)(?: about| on)?\s+(.+?)(?:\s+in lecture\s+#?(\d+))?\??$", lambda m: _tool("lecture.ask", {"question": m.group(1), **({"id": m.group(2)} if m.group(2) else {})})),
        (r"^transcribe\s+(\S.*\.(?:wav|mp3|m4a|ogg|flac|opus|mp4|mkv|webm|mov))$", lambda m: _tool("lecture.import", {"path": m.group(1)})),
        (r"^(?:process|redo|remake)\s+(?:the\s+)?(?:lecture|notes for lecture)\s+#?(\d+)$", lambda m: _tool("lecture.process", {"id": m.group(1)})),
        (r"^(?:add|turn|put)\s+(?:the\s+)?(?:lecture\s+)?#?(\d+)\s*(?:to-?dos?|deadlines|homework)\s+(?:into|to|as)\s+goals$", lambda m: _tool("lecture.goals", {"id": m.group(1)})),
        (r"^(?:find|search for|look for|what was|where(?:'s| is))\s+(?:that |the |my )?(.*?)\s*(?:(?:i|that i|which i)\s+(?:had\s+)?copied|from my clipboard)\s*(.*)$", lambda m: _tool("history.search", {"query": f"{m.group(1)} {m.group(2)}".strip() or "link", "kind": "clip"}, "Looking through what you copied")),
        (r"^(?:what|which)\s+(?:was|is)\s+(?:that|the)\s+(.*?)\s*(?:(?:i|that i)\s+(?:saw|was looking at|had open)(?: on (?:my )?screen)?|on my screen)\s*(.*)$", lambda m: _tool("history.search", {"query": f"{m.group(1)} {m.group(2)}".strip() or "screen", "kind": "screen"}, "Looking through what you had on screen")),
        (r"^(?:what|which)\s+(?:was|were)\s+(?:that|the|those)\s+(.*?)\s*(?:(?:i\s+)?(?:saw|had|was looking at)\s+)?((?:\d+|a|an|one|two|three|five|ten)\s+(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\s+ago)$|^what\s+(?:was|did i see)\s+on\s+(?:my\s+)?screen\s+(.*(?:ago|earlier|before))$",
         lambda m: _tool("history.search", {"query": f"{m.group(1) or ''} {m.group(2) or m.group(3)}".strip(), "kind": "screen"}, "Looking back through your screen")),
        (r"^(?:turn|switch)\s+(on|off)\s+(clipboard|screen)\s+history$", lambda m: _tool("history.enable", {m.group(2): m.group(1) == "on"})),
        (r"^(?:forget|delete|wipe)\s+(?:the\s+)?last\s+(\d+)\s*(?:min|mins|minutes?)(?:\s+of\s+(?:my\s+)?history)?$", lambda m: _tool("history.forget", {"minutes": m.group(1)})),
        (r"^(?:clear|delete|wipe|erase)\s+(?:all\s+)?(?:of\s+)?(?:my\s+)?(?:clipboard\s+|screen\s+)?history$", lambda m: _tool("history.clear", {})),
        (r"^(?:search|find|look)\s+(?:in |through |for )?(?:in )?my\s+(?:files|documents|docs|notes|folders)\s*(?:for|about)?\s+(.+)$", lambda m: _tool("files.search", {"query": m.group(1)})),
        (r"^(?:search|look in)\s+(?:the\s+)?([\w .-]+?)\s+pack\s+for\s+(.+)$", lambda m: _tool("files.search", {"query": m.group(2), "pack": m.group(1)})),
        (r"^(?:index|add)\s+(?:my\s+|the\s+)?(~?[\w./-]+(?: [\w.-]+)*?)\s+(?:folder|directory)$|^index\s+(?:my\s+)?(documents|downloads|desktop|notes|school|projects|pictures)$", lambda m: _tool("files.add_folder", {"folder": (m.group(1) or m.group(2)) if "/" in (m.group(1) or m.group(2)) or (m.group(1) or "").startswith("~") else "~/" + (m.group(1) or m.group(2)).strip().title()})),
        (r"^(?:what(?:'s| is| files are| is being)|which files are)\s+(?:been\s+)?indexed$|^index status$", lambda m: _tool("files.status", {})),
        (r"^(?:add|make|create)\s+(?:a\s+)?(?:knowledge\s+)?pack\s+(?:called\s+|named\s+)?([\w .-]+?)\s+from\s+(.+)$", lambda m: _tool("pack.add", {"name": m.group(1), "folder": m.group(2)})),
        (r"^(?:start |begin |enter |go into )?(?:a )?(focus|study)(?: mode| session| timer)(?: for (\d+)\s*(min(?:ute)?s?|hours?|hrs?))?(?: (?:on|for) (.+))?$", lambda m: _tool("focus.start", {"minutes": (int(m.group(2) or 25) * (60 if (m.group(3) or "").startswith("h") else 1)), "label": m.group(4) or "", "study": m.group(1) == "study"})),
        (r"^(focus|study) for (\d+)\s*(min(?:ute)?s?|hours?|hrs?)(?: (?:on|for) (.+))?$", lambda m: _tool("focus.start", {"minutes": int(m.group(2)) * (60 if m.group(3).startswith("h") else 1), "label": m.group(4) or "", "study": m.group(1) == "study"})),
        (r"^(?:stop|end|cancel|quit) (?:the |my )?(?:focus|study)(?: mode| session| timer)?$", lambda m: _tool("focus.stop", {})),
        (r"^(?:focus|study)(?: mode| session)? (?:status|time left)$|^how much (?:focus |study )?time (?:is )?left$", lambda m: _tool("focus.status", {})),
        (r"^(?:focus|study) stats$|^how (?:focused|much did i focus)(?: was i| have i been)?(?: this week)?$", lambda m: _tool("focus.stats", {})),
        (r"^(?:triage|sort|prioriti[sz]e|go through)\s+(?:my\s+)?(?:inbox|emails?|mail)$|^anything (?:important|urgent) in my (?:email|inbox|mail)$|^(?:are|is) (?:any|there any) (?:of )?my emails? (?:phishing|suspicious|scams?)$", lambda m: _tool("mail.triage", {}, "Going through your inbox (read-only)")),
        (r"^draft\s+(?:a\s+)?repl(?:y|ies)\s+to\s+(?:email\s+|message\s+|mail\s+)?#?(\d+)(?:[:,]?\s*(?:saying|say|that|and say|telling them)?\s*(.+))?$", lambda m: _tool("mail.draft", {"id": m.group(1), "instruction": m.group(2) or ""}, "Writing a draft (it won't be sent)")),
        (r"^(?:show |list )?(?:my )?(?:email |mail |reply )?drafts$", lambda m: _tool("mail.drafts", {})),
        (r"^show draft\s+#?(\d+)$", lambda m: _tool("mail.draft_show", {"id": m.group(1)})),
        (r"^(?:export|open|save) draft\s+#?(\d+)$", lambda m: _tool("mail.draft_export", {"id": m.group(1)})),
        (r"^(?:discard|delete|throw away) draft\s+#?(\d+)$", lambda m: _tool("mail.draft_drop", {"id": m.group(1)})),
        (r"^(?:run\s+)?(?:a\s+)?(?:security|safety)\s+(?:check|pass|audit)\s+(?:on|of)\s+(?:yourself|pacman)$|^check\s+(?:yourself|pacman)\s*(?:for security|for problems)?$|^are you (?:safe|secure)$", lambda m: _tool("security.check", {}, "Checking my own security")),
        (r"^(?:has|have)\s+(?:pacman|your files|anything)(?:'s files)?\s+(?:been\s+)?(?:changed|tampered(?: with)?|modified)$|^(?:check|verify)\s+(?:your|pacman'?s?)\s+(?:files|integrity)$", lambda m: _tool("security.integrity", {})),
        (r"^back\s?up\s+everything$|^export\s+(?:everything|all (?:my )?data)$|^(?:make|create)\s+a\s+full\s+backup$", lambda m: _tool("backup.export", {}, "Backing up everything")),
        (r"^(?:do you|does pacman)\s+(?:start|run|launch)\s+(?:automatically|at login|on startup|at boot)$|^autostart status$", lambda m: _tool("service.status", {})),
        (r"^(?:explain|what does|what(?:'s| is))\s+(?:this\s+|that\s+|the\s+)?error(?:\s+mean)?[:\s]+(.+)$", lambda m: _tool("error.explain", {"error": m.group(1)})),
        (r"^what(?:'s| is| are)(?: all)?(?: the)? (?:buttons|controls|clickable things|elements)(?: on| in) (?:the |my )?(?:screen|window|app)$|^(?:list|show) (?:the )?(?:buttons|clickable (?:things|elements))$", lambda m: _tool("ui.elements", {})),
        (r"^click (?:on |the )?(?:button |link )?[\"']?([\w .&-]{2,40}?)[\"']?(?: button| link)?$", lambda m: _tool("ui.click", {"name": m.group(1)}) if not re.match(r"^\d+\s*,", m.group(1)) and m.group(1).strip().lower() not in ("this", "that", "it", "there", "here", "this one", "that one") else None),
        (r"^(?:plan|make a plan)(?: to)?:?\s+(.+(?:\bthen\b|;|\band then\b).+)$", lambda m: _tool("plan.create", {"goal": m.group(1)}, "Making a plan")),
        (r"^plans?(?: status| progress)?(?:\s+#?(\d+))?$", lambda m: _tool("plan.status", {"id": m.group(1) or ""})),
        (r"^(pause|resume|cancel)\s+plan\s+#?(\d+)$", lambda m: _tool("plan." + m.group(1), {"id": m.group(2)})),
        (r"^(?:list|show|what are)\s+(?:my\s+)?(?:smart\s*home|home|smart)\s*(?:devices|lights|things)?$|^(?:list|show) my (?:smart )?(?:devices|lights)$", lambda m: _tool("home.list", {})),
        (r"^turn (on|off)\s+(?:the\s+)?(?=.*\b(?:light|lights|lamp|fan|switch|tv|heater|thermostat|plug|bedroom|kitchen|living|bathroom|porch|hallway|office)\b)(?!.*\b(?:screen|monitor|wifi|bluetooth|computer|pc|display|volume|sound|mic|camera|night light)\b)(.+?)(?:\s+lights?|\s+lamp)?$", lambda m: _tool("home.control", {"device": m.group(2), "action": "turn_" + m.group(1)})),
        (r"^set (?:the )?(?:thermostat|temperature|heat|ac)(?: to)?\s+(\d{2})(?:\s*(?:degrees|°|c|f))?$", lambda m: _tool("home.control", {"device": "thermostat", "action": "set_temperature", "data": json.dumps({"temperature": int(m.group(1))})})),
        (r"^(?:add|get|load)\s+(?:the\s+)?(spanish|french|german|japanese)\s+(?:starter\s+)?(?:cards|deck|flashcards|vocab(?:ulary)?)$", lambda m: _tool("deck.starter", {"language": m.group(1)})),
        (r"^(?:quiz me|flashcards?|review(?: my)? cards|study cards)(?:\s+(?:on|in|for|with)\s+(.+))?$", lambda m: _tool("deck.quiz", {"deck": m.group(1) or ""})),
        (r"^(?:answer|ans)[:\s]+(.+)$", lambda m: _tool("deck.answer", {"answer": m.group(1)})),
        (r"^(again|hard|good|easy)$", lambda m: _tool("deck.answer", {"answer": m.group(1)})),
        (r"^(?:my )?(?:card|flashcard) stats$|^how many cards (?:are )?due$", lambda m: _tool("deck.stats", {})),
        (r"^add cards? to ([\w ]+?):\s*(.+)$", lambda m: _tool("deck.add", {"deck": m.group(1), "cards": m.group(2)})),
        (r"^make (?:me )?(?:\d+ )?(?:flash)?cards (?:about|on|for)\s+(.+)$", lambda m: _tool("deck.generate", {"deck": m.group(1)[:30], "topic": m.group(1)})),
        (r"^translate\s+[\"']?(.+?)[\"']?\s+(?:to|into)\s+([a-z]+)$", lambda m: _tool("translate", {"text": m.group(1), "to": m.group(2)})),
        (r"^how (?:do you|do i|would you) say [\"']?(.+?)[\"']? in ([a-z]+)$", lambda m: _tool("translate", {"text": m.group(1), "to": m.group(2)})),
        (r"^what(?:'s| is) [\"']?([a-z ,.?']+?)[\"']? in (spanish|french|german|japanese|italian|portuguese|chinese|korean|russian|arabic)$", lambda m: _tool("translate", {"text": m.group(1), "to": m.group(2)})),
        (r"^correct my (spanish|french|german|japanese|italian|portuguese)[:\s]+(.+)$", lambda m: _tool("lang.correct", {"language": m.group(1), "text": m.group(2)})),
        (r"^(?:practice|practise|speak|chat) (spanish|french|german|japanese|italian|portuguese)(?: with me)?[:\s]*(.*)$", lambda m: _tool("lang.chat", {"language": m.group(1), "text": m.group(2) or "hello"})),
        (r"^(?:in parallel|at the same time|simultaneously)[:,]?\s+(.+;.+)$", lambda m: _tool("mission.start", {"goal": m.group(1), "parts": m.group(1)}, "Starting a parallel mission")),
        (r"^(?:mission|missions)(?: status| progress)?(?:\s+#?(\d+))?$|^how(?:'s| is) (?:the |my )?mission(?:\s+#?(\d+))? going$", lambda m: _tool("mission.status", {"id": m.group(1) or m.group(2) or ""})),
        (r"^(?:cancel|stop) mission\s+#?(\d+)$", lambda m: _tool("mission.cancel", {"id": m.group(1)})),
        (r"^(?:pc |computer |system )?health(?: report| forecast| check)?$|^(?:check|show me|give me) (?:my )?(?:pc|computer|system) health$|^(?:when will|will) my disk (?:fill|be full|run out)(?: up)?$|^(?:any|is there a?) memory leaks?$|^how(?:'s| is) my battery (?:health|wear)$", lambda m: _tool("health.report", {}, "Checking your PC's health trends")),
        (r"^(?:what are |show |list )?(?:my )?routines?$|^what (?:habits|routines) have you (?:noticed|learned)$|^what do i usually do$", lambda m: _tool("routines.list", {})),
        (r"^forget (?:the )?routine (?:for |about )?(.+)$", lambda m: _tool("routines.forget", {"name": m.group(1)})),
        (r"^(?:convert\s+|what(?:'s| is)\s+|how many\s+)?(\d[\d.,]*\s*[a-zA-Z°/²³]+(?:\s[a-zA-Z]+)?\s+(?:to|in|into)\s+[a-zA-Z°/²³]+)$", lambda m: _tool("math.convert", {"text": m.group(1)})),
        (r"^solve\s+(.+=.+;.+=.+)$", lambda m: _tool("math.system", {"equations": m.group(1)})),
        (r"^(?:solve|find x(?: in| for)?)\s+(.+=.+)$", lambda m: _tool("math.solve", {"equation": m.group(1)})),
        (r"^(?:calculate|calc|compute|what(?:'s| is)|how much is)\s+(?=.*\d)(?=.*(?:[-+*/^%×÷]|percent|sqrt|sin|cos|tan|log|ln\(|factorial|\bpi\b))(.+)$", lambda m: _tool("math.calc", {"expression": m.group(1)})),
        (r"^(?:stats|statistics|average|mean|median)\s+(?:of\s+)?([\d.,\s;-]+)$", lambda m: _tool("math.stats", {"numbers": m.group(1)})),
        (r"^(?:analy[sz]e|profile|summari[sz]e)\s+(?:the\s+)?(?:data\s+(?:in\s+)?|csv\s+|file\s+)?(\S+\.(?:csv|tsv|json))$", lambda m: _tool("data.analyze", {"path": m.group(1)}, "Analyzing the data")),
        (r"^(?:make|draw|plot|create)\s+(?:a\s+)?(bar|line|scatter|pie|hist(?:ogram)?)\s*(?:chart|graph|plot)?\s+of\s+(\w+)(?:\s+(?:by|vs|against|over)\s+(\w+))?\s+from\s+(\S+\.(?:csv|tsv|json))$",
         lambda m: _tool("data.chart", {"path": m.group(4), "kind": "hist" if m.group(1).lower().startswith("hist") else m.group(1).lower(),
                                        **({"x": m.group(2)} if (m.group(1).lower().startswith("hist") or not m.group(3)) else
                                           {"x": m.group(3), "y": m.group(2)} if m.group(1).lower() in ("bar", "pie") else {"x": m.group(3), "y": m.group(2)}), "open": "true"}, "Drawing the chart")),
        (r"^(?:design|make|create|model)\s+(?:me\s+)?(?:a|an)\s+(?:3d(?:-| )?(?:printed\s+)?)?(box|cylinder|sphere|block|phone stand|bracket|gear|keychain|enclosure|case|pi case|raspberry pi case|hinge)(?:\s+(?:named|called)\s+(\w+))?$",
         lambda m: _tool("cad.design", {"kind": {"case": "enclosure", "raspberry_pi_case": "pi_case"}.get(m.group(1).replace(" ", "_"), m.group(1).replace(" ", "_")), "name": m.group(2) or ""}, "Designing it")),
        (r"^(?:what can you design|list (?:my )?(?:3d )?designs)$", lambda m: _tool("cad.list", {})),
        (r"^(?:scan|check)\s+(?:my\s+)?downloads?(?:\s+folder)?(?:\s+for\s+(?:viruses|malware))?$", lambda m: _tool("security.scan_files", {"paths": "~/Downloads"}, "Scanning your downloads")),
        (r"^download\s+(?:images?|pictures?|photos?|pics?)\s+(?:of|for)\s+(.+)$", lambda m: _tool("image.find", {"query": m.group(1), "save": "true"}, "Finding free images to save")),
        (r"^(?:pull up|bring up|show me|find|get me|search)\s+(?:me\s+)?(?:some\s+)?(?:images?|pictures?|photos?|pics?)\s+(?:of|for)\s+(.+)$", lambda m: _tool("image.pullup", {"query": m.group(1)}, "Pulling up images")),
        (r"^(?:download|save|grab)\s+(https?://\S+)$", lambda m: _tool("file.download", {"url": m.group(1)})),
        (r"^(?:what|which) (?:files )?(?:have you|did you) download(?:ed)?$|^show (?:my )?downloads$", lambda m: _tool("download.list", {})),
        (r"^(?:what|which)\s+(?:cologne|perfume|fragrance|scent)(?:\s+(?:should|do) i (?:get|buy|wear))?(?:\s+for\s+(.+))?$|^(?:recommend|suggest|help me (?:pick|choose|find))\s+(?:me\s+)?(?:a\s+)?(?:cologne|perfume|fragrance|scent)(?:\s+for\s+(.+))?$",
         lambda m: _tool("advice.fragrance", {"occasion": (m.group(1) or m.group(2) or "")})),
        (r"^(?:log|record)\s+(?:my\s+)?mood\s+(?:as\s+|at\s+)?(\d{1,2})(?:\s*[,:-]?\s*(.*))?$", lambda m: _tool("mood.log", {"score": m.group(1), "note": m.group(2) or ""})),
        (r"^how (?:has|have) my mood (?:been|gone)(?:\s+lately)?$|^mood report$", lambda m: _tool("mood.report", {})),
        (r"^(?:give me|do|start|show me)\s+(?:a\s+)?(breathing|grounding|calming|sleep)\s+(?:exercise|routine|technique)$", lambda m: _tool("wellbeing.exercise", {"name": "breathing" if m.group(1) == "calming" else m.group(1)})),
        (r"^(?:price history|is it a good price|is (?:the |my )?(.+?) a good (?:price|deal))(?:\s+(?:for|of)\s+(.+))?$", lambda m: _tool("shop.history", {"item": m.group(1) or m.group(2) or ""})),
        (r"^open\s+(?:my\s+)?(downloads|documents|desktop|pictures|music|videos|home)(?:\s+folder)?$", lambda m: _tool("app.open_path", {"path": m.group(1)}, f"Opening {m.group(1)}")),
        # "open notepad and write hello" is open + type, not two apps: a part that starts with an action word isn't an app name
        (rf"^(?:open|launch|start)\s+(?!.*[./])(?!.*(?:,|\band\b|\bthen\b)\s*(?:and\s+|then\s+)*{_ACTION}\b)(.+?)\s*(?:,|\band\b)\s*(.+)$",
         lambda m: _tool("app.open_many", {"names": m.group(1) + ", " + m.group(2)}, "Opening those")),
        (r"^(maximi[sz]e|minimi[sz]e|restore|full ?screen)(?:\s+(?:this|the|it|window|this window|the window))?$", lambda m: _tool("window.arrange", {"action": m.group(1).replace("maximise", "maximize").replace("minimise", "minimize").replace(" ", "")})),
        (r"^snap\s+(?:this\s+|the\s+)?(?:window\s+)?(?:to\s+)?(?:the\s+)?(left|right|top|bottom|center)(?:\s+(?:side|half))?$", lambda m: _tool("window.arrange", {"action": m.group(1)})),
        (r"^(maximi[sz]e|minimi[sz]e)\s+(?!this\b|the\b|it\b|window\b)([a-z0-9][\w .+-]{1,30})$", lambda m: _tool("window.arrange", {"action": m.group(1).replace("maximise", "maximize").replace("minimise", "minimize"), "title": m.group(2).strip()})),
        (r"^snap\s+([a-z0-9][\w .+-]{1,30}?)\s+(?:to\s+)?(?:the\s+)?(left|right)(?:\s+(?:side|half))?$", lambda m: _tool("window.arrange", {"action": m.group(2), "title": m.group(1).strip()})),
        (r"^(?:what(?:'s| is)\s+(?:the\s+)?(?:current\s+)?volume|how loud is it|volume level)\??$", lambda m: _tool("system.volume", {"action": "get"})),
        (r"^(?:put|send)\s+(?:the\s+|my\s+)?(?:pc|computer|laptop|machine)\s+to\s+sleep$|^sleep mode$", lambda m: _tool("system.power", {"action": "suspend"})),
        (r"^(?:cancel|abort|stop)\s+(?:the\s+)?(?:shut ?down|restart|reboot)$", lambda m: _tool("system.cancel_shutdown", {})),
        (r"^(?:snap\s+(?:this\s+)?(?:window\s+)?|(?:put|move)\s+(?:this|it)(?:\s+window)?\s+(?:on\s+the\s+|to\s+the\s+)?)(left|right|top|bottom|center)(?:\s+(?:side|half))?$", lambda m: _tool("window.arrange", {"action": m.group(1)})),
        (r"^show\s+(?:the\s+)?desktop$", lambda m: _tool("window.show_desktop", {})),
        (r"^(?:switch|go)\s+to\s+(?:workspace|desktop)\s+(\d+)$", lambda m: _tool("window.workspace", {"n": m.group(1)})),
        (r"^(?:turn\s+)?brightness\s+(up|down)$|^make (?:it|the screen) (brighter|dimmer|darker)$", lambda m: _tool("system.brightness", {"action": "up" if (m.group(1) == "up" or m.group(2) == "brighter") else "down"})),
        (r"^(?:set\s+)?brightness\s+(?:to\s+)?(\d{1,3})\s*%?$", lambda m: _tool("system.brightness", {"action": "set", "level": m.group(1)})),
        (r"^turn\s+(on|off)\s+(?:the\s+|my\s+)?(wi-?fi|bluetooth)$|^(?:turn\s+)?(wi-?fi|bluetooth)\s+(on|off)$", lambda m: _tool("system.bluetooth" if "blue" in (m.group(2) or m.group(3)) else "system.wifi", {"state": m.group(1) or m.group(4)})),
        (r"^lock\s+(?:my\s+|the\s+)?(?:screen|computer|pc|laptop)$", lambda m: _tool("system.lock", {}, "Locking")),
        (r"^(?:turn off|sleep)\s+(?:my\s+|the\s+)?(?:screen|monitor|display)$", lambda m: _tool("system.screen_off", {})),
        (r"^(shut ?down|power off|restart|reboot)(?:\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|machine))?\s+in\s+(\d+|an?|one|half an?)\s*(hours?|hrs?|minutes?|mins?)$",
         lambda m: _tool("system.power", {"action": "reboot" if m.group(1).lower() in ("restart", "reboot") else "shutdown",
                                          "minutes": str((30 if m.group(2).startswith("half") else (1 if m.group(2) in ("a", "an", "one") else int(m.group(2))))
                                                         * (60 if m.group(3).startswith("h") and not m.group(2).startswith("half") else 1))})),
        (r"^(shut ?down|power off|restart|reboot|suspend|go to sleep|log ?out)(?:\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|machine))?$", lambda m: _tool("system.power", {"action": {"shutdown": "shutdown", "poweroff": "shutdown", "restart": "reboot", "reboot": "reboot", "suspend": "suspend", "gotosleep": "suspend", "logout": "logout"}[m.group(1).replace(" ", "")]})),
        (r"^(?:what.?s open|what am i (?:doing|working on)|what windows are open)$", lambda m: _tool("app.running", {})),
        (r"^(?:force quit|kill)\s+(?:the\s+)?([\w.+-]{2,40})$", lambda m: _tool("app.kill", {"name": m.group(1)})),
        (r"^(?:call\s+(\S+)\s+my|nickname\s+(\S+))\s+(\w[\w ]{1,30})$", lambda m: _tool("alias.set", {"alias": m.group(3), "app": m.group(1) or m.group(2)})),
        (r"^(?:research|look up|investigate|find out about)\s+(.+?)\s+(?:and|then)\s+(?:take|write|make|save|give me)\s+(?:me\s+)?(?:some\s+)?notes?(?:\s+on it)?$", lambda m: _tool("research.notes", {"topic": m.group(1)}, "Researching and writing notes - this takes a minute")),
        (r"^(?:take|write|make)\s+(?:me\s+)?(?:a\s+)?notes?\s*(?:on|about)\s+(.+)$", lambda m: _tool("research.notes", {"topic": m.group(1)}, "Researching and writing notes")),
        (r"^(?:take a note|note that|note this|remember this note|jot down|write down)\s*[:,-]?\s*(.+)$", lambda m: _tool("note.add", {"text": m.group(1)})),
        (r"^(?:show|list|what are)\s+(?:me\s+)?(?:all\s+)?(?:my\s+)?notes$", lambda m: _tool("note.list", {})),
        (r"^(?:find|search)\s+(?:my\s+)?notes?\s+(?:about|on|for)\s+(.+)$", lambda m: _tool("note.search", {"query": m.group(1)})),
        (r"^(?:pull up|bring up|show me)\s+(?:info|information|stuff|results|pages|articles)?\s*(?:on|about|for)?\s*(.{3,100})$", lambda m: _tool("browser.pullup", {"query": m.group(1)}, "Pulling that up")),
        (r"^(?:open\s+)?google(?!\s+(?:chrome|drive|docs|maps|calendar|mail|translate|earth)\b)(?:\s+search)?\s+(?:for\s+)?(.{2,100})$|^(?:google)\s+(.{2,100})$", lambda m: _tool("browser.google", {"query": m.group(1) or m.group(2)}, "Opening Google")),
        (r"^(?:learn|study) now$|^go study$", lambda m: _tool("learn.now", {}, "Starting a study session")),
        (r"^(?:learn about|study up on|research and remember|teach yourself(?: about)?|learn)\s+(?!now$)(?!.*\bprotocol$)(.{3,100})$", lambda m: _tool("learn.topic", {"topic": m.group(1), "now": "true"}, "Studying that now")),
        (r"^(?:what (?:have you|did you) (?:learn|learned|study|studied)(?: lately| recently| overnight)?|what.?s on your (?:learning|study) list)$", lambda m: _tool("learn.report" if "learn" in m.group(0) and "list" not in m.group(0) else "learn.agenda", {})),
        (r"^(?:how much (?:did i|have i) (?:spend|spent)(?: (?:this|last) month)?|(?:my )?(?:spending|budget|money) (?:report|summary)|where did my money go)$", lambda m: _tool("money.report", {"month": "last" if "last" in m.group(0) else "this"})),
        (r"^(?:find|show|list|detect)\s+(?:my\s+)?subscriptions?$|^what (?:am i|subscriptions am i) (?:paying|subscribed)", lambda m: _tool("money.subscriptions", {})),
        (r"^(?:check|update)\s+(?:my\s+)?(?:prices|wishlist|price watch)$", lambda m: _tool("shop.check", {}, "Checking prices")),
        (r"^(?:show|list|what.?s on)\s+(?:my\s+)?(?:wishlist|watchlist)$", lambda m: _tool("shop.list", {})),
        (r"^(?:find|scan for|look for)\s+(?:me\s+)?(?:work|gigs?|jobs?|freelance|ways to make money|opportunities)$", lambda m: _tool("opportunity.scan", {}, "Looking for leads")),
        (r"^(?:show|list)\s+(?:my\s+)?(?:leads|opportunities|invoices)$", lambda m: _tool("invoice.list" if "invoice" in m.group(0) else "opportunity.list", {})),
        (r"^(?:test|check|diagnose)\s+(?:everything|yourself|all systems|the system)$|^self-?test$|^run (?:a )?(?:self-?test|diagnostics?)$", lambda m: _tool("selftest.run", {}, "Running a full self-test")),
        (r"^(?:clean|tidy)\s*(?:up)?\s+(?:my\s+)?(?:pc|computer|system|disk|machine)$|^clean my pc$", lambda m: _tool("cleanup.run", {}, "Previewing what can be cleaned")),
        (r"^(?:run|do|apply)\s+(?:the\s+)?clean-?up(?:\s+for real)?$|^clean (?:it )?(?:up )?for real$", lambda m: _tool("cleanup.run", {"apply": "true"})),
        (r"^(?:run|start|activate|initiate|execute|engage)\s+(?:the\s+)?(.+?)\s+protocol$|^(?!what|how|why|explain|which|who|is|are|does|do|tell|define)(\w+(?:\s\w+){0,2})\s+protocol$", lambda m: _tool("protocol.run", {"name": m.group(1) or m.group(2)}, "Running the protocol")),
        (r"^(?:list|show|what are)\s+(?:my\s+)?protocols$", lambda m: _tool("protocol.list", {})),
        (r"^what(?:'s| is)\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda)(?:\s+(?:today|for today))?$|^(?:my\s+)?(?:calendar|schedule|agenda)(?:\s+today)?$|^what do i have (?:on )?today$", lambda m: _tool("calendar.today", {})),
        (r"^(?:what(?:'s| is)\s+)?(?:coming up|upcoming)(?:\s+this week)?$|^(?:my\s+)?(?:calendar|schedule)\s+(?:this|for the)\s+week$|^what(?:'s| is) on this week$", lambda m: _tool("calendar.upcoming", {"days": 7})),
        (r"^(?:check|read|any|show)\s+(?:my\s+)?(?:new\s+)?(?:e-?mails?|inbox|mail|unread)(?:\s+(?:messages|please))?$|^do i have (?:any )?(?:new )?(?:e-?mails?|mail)$", lambda m: _tool("mail.unread", {})),
        (r"^(?:read|show)\s+(?:me\s+)?(?:email|message|mail)\s+#?(\d+)$", lambda m: _tool("mail.read", {"id": m.group(1)})),
        (r"^(?:the\s+)?(?:news|headlines)(?:\s+(?:today|please))?$|^what(?:'s| is) (?:in )?the news$", lambda m: _tool("news.headlines", {}, "Fetching headlines")),
        (r"^(?:what(?:'s| is)\s+)?(?:using|eating|taking)\s+(?:up\s+)?(?:my\s+)?(?:disk|storage|space)|^(?:disk|storage)\s+(?:usage|space)$|^what(?:'s| is) (?:big|largest|biggest)", lambda m: _tool("disk.usage", {}, "Scanning your disk")),
        (r"^what can i (?:clean|delete|remove)(?:\s+up)?$|^clean ?up$|^free (?:up )?(?:disk )?space$", lambda m: _tool("system.cleanup_report", {}, "Looking for things to clean")),
        (r"^(?:take a (?:picture|photo|selfie)|look at me|what do you see(?: with the camera)?|use the camera)$", lambda m: _tool("camera.look", {})),
        (r"^(?:check|sync|update|refresh)\s+(?:my\s+)?(?:school|canvas|homework|assignments|classes)(?:\s+page)?$|^(?:what(?:'s| is)\s+)?due(?:\s+(?:today|this week|soon|tomorrow))?$|^(?:what|which)\s+(?:homework|assignments?)(?:\s+(?:do i have|is due|are due|do i need to do))?(?:\s+(?:due|today|this week|soon|tomorrow))?$|^(?:do i have|any)\s+(?:any\s+)?(?:homework|assignments)|^(?:my\s+)?(?:homework|assignments)$", lambda m: _tool("school.sync", {}, "Checking your school page")),
        (r"^(?:my\s+)?grades$|^what(?:'s| are) my grades", lambda m: _tool("school.grades", {})),
        (r"^(?:read|open|summari[sz]e)\s+(?:the\s+)?(?:document|doc|pdf|file)\s+(\S+)$", lambda m: _tool("doc.read", {"path": m.group(1)})),
        (r"^(?:read|what(?:'s| is) on)\s+(?:my\s+)?screen$|^what(?:'s| is) on screen", lambda m: _tool("screen.read", {}, "Reading the screen")),
        (r"^(?:where is|show)\s+(?:the\s+|my\s+)?(?:mouse|cursor)", lambda m: _tool("mouse.position", {})),
        (r"^(?:good\s+(?:morning|evening|afternoon)|morning|brief(?:ing)?(?:\s+me)?|(?:give me )?(?:a |the )?(?:daily )?(?:briefing|rundown)|what(?:'s| is) (?:on )?(?:my day|today|the plan)|catch me up)$", lambda m: _tool("briefing.run", {}, "Pulling your briefing")),
        (r"^(?:turn\s+)?(?:the\s+)?volume\s+(up|down)|^(?:turn it |make it )(up|down)|^(louder|quieter)$", lambda m: _tool("system.volume", {"action": {"louder": "up", "quieter": "down"}.get(m.group(3) or "", m.group(1) or m.group(2))})),
        (r"^(mute|unmute)(?:\s+(?:the\s+)?(?:sound|volume|audio|pc|computer))?$", lambda m: _tool("system.volume", {"action": m.group(1)})),
        (r"^(?:set\s+(?:the\s+)?)?volume\s+(?:to\s+)?(\d{1,3})\s*%?$", lambda m: _tool("system.volume", {"action": "set", "level": m.group(1)})),
        (r"^(?:set\s+(?:a\s+)?)?(?:timer|alarm)\s+(?:for\s+)?(.+)$", lambda m: _tool("reminder.add", {"when": f"in {re.sub(r'^in ', '', m.group(1))} to timer finished"}, "Timer set")),
        (r"^(?:(?:(?:can you |could you )?(?:please )?(?:tell|show|give) me |what(?:'s| is) |how(?:'s| is) )?(?:the )?)weather(?:\s+(?:like\s+)?(?:in|for|at)\s+(.+))?$|^(?:what(?:'s| is)|how(?:'s| is)) it(?: like)? (?:outside|out there)(?: in (.+))?$", lambda m: _tool("browser.fetch", {"url": "https://wttr.in/" + re.sub(r"[^A-Za-z0-9+,.-]", "", ((m.group(1) or m.lastindex and m.group(m.lastindex) or "")).strip().replace(" ", "+")) + "?format=4"}, "Checking the weather")),
        (r"^(?:(?:can|could) you |please )?(?:speak|talk|read|go) (faster|quicker|slower|more slowly)(?: please)?$|^(?:speed up|slow down)(?: your (?:voice|speech|talking))?$|^(?:you(?:'re| are) )?(?:talking|speaking) (?:too )?(slow|fast)(?:ly)?$", lambda m: _tool("voice.pace", {"change": (m.group(1) or {"slow": "faster", "fast": "slower"}.get(m.group(2) or "", "") or ("faster" if "speed" in m.group(0) else "slower"))})),
        (r"^(?:what(?:'s| is) )?(?:my )?(?:battery|ram|memory|cpu|disk|storage)(?: (?:level|usage|left|percentage|status))?$|^how much (?:ram|memory|cpu|disk|storage|battery)(?: (?:am i using|is (?:being )?used|do i have|is left))?(?: left)?$|^how(?:'s| is) (?:my )?(?:battery|ram|memory|cpu)$", lambda m: _tool("system.info", {})),
        # A named field: fill THAT control through UI Automation and read the value back (ui.act refuses password fields,
        # hidden/disabled or ambiguous controls). Before the plain "type ..." rule, which would type the whole sentence.
        (r"^(?:type|enter|put|write)\s+[\"']?(.+?)[\"']?\s+(?:in|into)\s+the\s+([\w .-]{1,40}?)\s+(?:box|field|bar|text box|search box)$",
         lambda m: _fill(m.group(2), m.group(1))),
        (r"^fill (?:in |out )?the\s+([\w .-]{1,40}?)\s+(?:field|box)\s+with\s+[\"']?(.+?)[\"']?$", lambda m: _fill(m.group(1), m.group(2))),
        (r"^set the\s+([\w .-]{1,40}?)\s+(?:field|box)\s+to\s+[\"']?(.+?)[\"']?$", lambda m: _fill(m.group(1), m.group(2))),
        (r"^(?:press|hit|tap|click on|push)\s+the\s+([\w .&'-]{1,40}?)\s+(button|link|tab|check ?box|menu item)$",
         lambda m: _tool("ui.act", {"action": "toggle" if "check" in m.group(2) else "invoke", "name": m.group(1).strip(),
                                    "role": m.group(2).replace("checkbox", "check box")})),
        (r"^select (?:all|everything)(?: (?:the |of the )?(?:text|of it))?$", lambda m: _tool("app.key", {"combo": "ctrl+a"})),
        (r"^paste (?:it|that|them)(?: here| in| there)?$", lambda m: _tool("app.key", {"combo": "ctrl+v"})),
        (r"^cut (?:it|that|them|this|the selection|the selected text)$", lambda m: _tool("app.key", {"combo": "ctrl+x"})),
        # editing keys in the app in front ('copy that' stays Pakman's own last reply - clipboard.copy_last)
        (r"^copy (?:this|the selection|the selected text|what'?s selected|what i(?:'ve| have) selected)$", lambda m: _tool("app.key", {"combo": "ctrl+c"})),
        (r"^paste$", lambda m: _tool("app.key", {"combo": "ctrl+v"})),
        (r"^redo(?: that| it)?$", lambda m: _tool("app.key", {"combo": "ctrl+y"})),
        (r"^(?:go|make (?:it|this|the window)|switch to) full ?screen(?: mode)?$", lambda m: _tool("window.arrange", {"action": "fullscreen"})),
        (r"^(?:exit|leave|get out of|close) full ?screen(?: mode)?$", lambda m: _tool("window.arrange", {"action": "restore"})),
        (r"^(?:reopen|re-open|bring back|restore) (?:the |that |my )?(?:last )?closed tab$|^undo close tab$", lambda m: _tool("app.key", {"combo": "ctrl+shift+t"})),
        (r"^(?:bookmark|favou?rite) (?:this|the) (?:page|site|tab)$|^add (?:this|the) (?:page|site) to (?:my )?(?:bookmarks|favou?rites)$",
         lambda m: _tool("app.key", {"combo": "ctrl+d"})),
        (r"^(?:what'?s|what is|how'?s|how is) (?:my |the )?battery(?: at| level| percentage| doing)?\??$|^battery(?: level| percentage)?\??$",
         lambda m: _tool("battery.check", {})),
        (r"^how long (?:has|have) (?:my |this |the )?(?:pc|computer|laptop|system) been (?:on|up|running)\??$|^(?:what'?s|show) (?:my )?uptime\??$",
         lambda m: _tool("system.info", {})),
        (r"^how much (?:space|room|storage) (?:is |do i have )?(?:left|free)(?: on (?:my |the )?(?:[a-z]:?|[a-z] drive|drives?|disk|ssd|hard drive|pc|computer))?\??$",
         lambda m: _tool("storage.drives", {})),
        (r"^save (?:it|this|this file|the file|my work|the document|this document)(?: now)?$", lambda m: _tool("app.key", {"combo": "ctrl+s"})),
        (r"^(?:print (?:this|it|the page|this page|the document)|open the print (?:dialog|window))$", lambda m: _tool("app.key", {"combo": "ctrl+p"})),
        (r"^(?:save|export|download|turn|make) (?:this|the|that)(?: web)? page (?:as|to|into) (?:a )?pdf$|^(?:save|print) (?:this|it|the page) (?:as|to) (?:a )?pdf$",
         lambda m: _tool("browser.save_pdf", {})),
        (r"^(?:find|look for|search for|is there(?: an?| the)?|do you see(?: an?| the)?|where(?:'s| is)(?: the)?) ['\"]?(.{1,80}?)['\"]? (?:on|in) (?:this|the|my) (?:page|screen|window|document)\??$|"
         r"^(?:find|search) (?:on|in) (?:this|the) (?:page|window|document) for ['\"]?(.{1,80}?)['\"]?$",
         lambda m: _tool("screen.find_text", {"text": re.sub(r"^(?:the )?(?:words?|phrase|text) ", "", (m.group(1) or m.group(2)).strip())})),
        (r"^(?:find|search) (?:on|in) (?:this |the )?page$|^find in page$|^open (?:the )?find (?:bar|box)$",
         lambda m: _tool("app.key", {"combo": "ctrl+f"})),
        (r"^(?:type|write out|enter)\s+(.+)\s+(?:in|into|in to)\s+(.+?)$", _type_in_app),
        (r"^(?:write|put)\s+([\"'].+[\"'])\s+(?:in|into|in to)\s+(.+?)$", _type_in_app),
        (r"^(?:type|write out)\s+(.+)$", lambda m: _tool("app.type", {"text": m.group(1)})),
        (r"^(?:press|hit)\s+(.+)$", lambda m: _tool("app.key", {"combo": m.group(1).replace(" ", "+").replace("control", "ctrl")})),
        (r"^(?:switch to|focus|go to)\s+(?:the\s+)?(.+?)(?:\s+window)?$", lambda m: _tool("app.focus", {"title": m.group(1)})),
        # "close all my windows" is not a window called "all my windows": no fuzzy close on it (the model/you decide what)
        (r"^close\s+(?:the\s+)?(?!all\b|every|everything\b)(.+?)(?:\s+window)?$", lambda m: _tool("app.close", {"title": m.group(1)})),
        (r"^(?:what(?:'s| is) )?(?:running|using (?:the )?(?:cpu|memory|ram)|top processes)", lambda m: _tool("system.processes", {})),
        (r"^(?:show|list|any)\s+(?:the\s+)?(?:security\s+)?alerts$|^alerts$", lambda m: _tool("security.alerts", {})),
        (r"^(?:ack|acknowledge|clear|dismiss)\s+(?:all\s+)?(?:the\s+)?alerts$", lambda m: _tool("security.ack", {})),
        (r"^(?:what(?:'s| is) my |show my )?(?:ip(?: address)?|network address)$", lambda m: _tool("net.ip", {})),       # (was a Linux command)
        (r"^(?:list|show|what are)\s+(?:my\s+)?reminders$|^reminders$", lambda m: _tool("reminder.list", {})),
        (r"^(?:cancel|delete)\s+reminder\s+#?(\d+)", lambda m: _tool("reminder.cancel", {"id": m.group(1)})),
        (r"^(?:mark\s+)?(?:complete|finish|done)\s+goal\s+#?(\d+)|^goal\s+#?(\d+)\s+(?:is\s+)?done", lambda m: _tool("goal.done", {"id": m.group(1) or m.group(2)})),
        (r"^(?:copy|put)\s+(.+?)\s+(?:to|on|onto)\s+(?:the\s+)?clipboard$",
         lambda m: None if re.match(r"(?:the |my )?[\w-]+(?: [\w-]+)? from |(?:this|that|it|the selection|the selected text)$", m.group(1)) else _tool("clipboard.set", {"text": m.group(1)})),   # 'the link from edge' / 'that' is not literal text
        (r"^lock\s+(?:the\s+)?(?:screen|computer|pc|session)(?!.*\b(?:in|after|at)\s+\d)", lambda m: _tool("system.lock", {}, "Locking the screen")),   # 'in 5 minutes' is not now
        # "open the first result / the next link" is about the page, not an app called "first result"
        (rf"^(?:open|launch|start)\s+(?!(?:the\s+)?(?:first|second|third|next|last|top)\s+(?:result|link|one)s?$)(?!.*\b(?:and|then)\s+(?:then\s+)?{_ACTION}\b)(?:the\s+)?(?:app\s+|application\s+)?(.+)$",
         lambda m: _tool("app.open", {"name": m.group(1)}, f"Opening {m.group(1)}")),
        (r"^(?:take|grab|capture) (?:a )?screenshot(?: of (?:my |the )?screen)?,? (?:and|then|and then) (?:copy|put) (?:it|that) (?:to|on|onto|in|into) (?:my |the )?clipboard$|"
         r"^(?:copy|put) (?:a )?screenshot (?:to|on|onto|in) (?:my |the )?clipboard$",
         lambda m: _tool("screen.capture", {"copy": "true"}, "Screenshot to the clipboard")),
        (r"^(?:take\s+a\s+|capture\s+(?:a\s+|the\s+)?)?screenshot", lambda m: _tool("screen.capture", {}, "Capturing the screen")),
        (r"(?:system|pc|computer|machine)\s+(?:status|info|stats|health)|how(?:'s| is) my (?:pc|computer|system|machine)", lambda m: _tool("system.info", {})),
        (r"^(?:run\s+(?:a\s+)?|do\s+(?:a\s+)?|start\s+(?:a\s+)?)?(?:quick\s+)?(?:security\s+)?(?:scan|audit)$|^security\s+(?:scan|audit|check)", lambda m: _tool("security.scan", {}, "Running a security audit")),
        (r"^security\s+status|^guardian\s+status", lambda m: _tool("security.status", {})),
        # 'remind me what I asked you' is a question about the conversation, not a reminder to set
        (r"^remind me (?:what|who|which|where|how|why|of what) (?:i|we|you) (?:asked|said|told|talked about|were talking about|discussed|did)(?: (?:you|me))?(?: (?:earlier|before|yesterday|today|last time))?\??$",
         lambda m: _tool("chat.recall", {"when": "yesterday" if "yesterday" in m.group(0) else "today",
                                         **({"who": "you"} if re.search(r"\bi (?:asked|said|told)\b", m.group(0)) else {})})),
        (r"^remind me\s+(.+)$", lambda m: _tool("reminder.add", {"when": m.group(1)})),
        (r"^(?:add|new|create)\s+(?:a\s+)?goal[:\s]+(.+)$", lambda m: _tool("goal.add", {"title": m.group(1)})),
        (r"^(?:list|show|what are)\s+(?:my\s+)?goals", lambda m: _tool("goal.list", {})),
        (r"^remember\s+(?:that\s+)?(.+)$", lambda m: _tool("memory.add", {"text": m.group(1)})),
        (r"^(?:fix|debug|explain|what(?:'s| is)|why (?:is|am i getting))\s+(?:this|that|the|my)\s+(?:error|exception|bug|crash)(?:\s+(?:on|in) (?:my |the )?(?:screen|terminal|console))?\??$|^(?:what(?:'s| is) )?wrong (?:on|with) my screen$", lambda m: _tool("dev.fix_screen", {})),
        (r"^(?:make|build|create|code)\s+(?:me\s+)?(?:a|an)\s+(?:\w+\s+)?(?:website|web ?site|web page|landing page|site)\s*(?:for|about|that|to)?\s*(.*)$", lambda m: _tool("site.build", {"spec": m.group(1) or "a simple personal website", "name": (m.group(1) or "my-site")[:30]})),
        (r"^(?:what (?:else |all |other things |more )?(?:can|all can) you do(?: for me)?(?: now)?|what are your (?:abilities|powers|skills|features)|what do you do|list (?:your )?(?:abilities|skills|tools|commands)|help me|help)\??$", lambda m: _tool("abilities.list", {})),
        (r"^(?:test|check|diagnose) (?:all )?(?:your |the )?(?:tools|abilities|skills)$", lambda m: _tool("tools.selftest", {})),
        (r"^copy (?:your |the )?(?:last |previous )?(?:answer|reply|response|message)(?: to (?:the )?clipboard)?$|^copy (?:that|it)$", lambda m: _tool("clipboard.copy_last", {})),
        (r"^(?:quiet mode(?: on)?|go quiet|(?:answer|reply|respond|type|write) (?:to me )?(?:on screen|silently|in text)(?: only)?|(?:stop|don't|do not) (?:talking|speaking|speak) (?:out loud|to me)?(?: from now on)?)$", lambda m: _tool("voice.quiet", {"on": "true"})),
        (r"^(?:quiet mode off|(?:talk|speak) (?:to me )?(?:again|out loud)|you can (?:talk|speak) (?:again|now)|unmute yourself|(?:start|resume) (?:talking|speaking))$", lambda m: _tool("voice.quiet", {"on": "false"})),
        (r"^(?:what do you (?:remember|know) about me|what have you learned about me|show (?:me )?(?:my )?memor(?:y|ies))\??$", lambda m: _tool("memory.about_me", {})),
        (r"^(?:what do you (?:remember|know) about|recall|search memory for)\s+(.+)$", lambda m: _tool("memory.search", {"query": m.group(1)})),
        (r"^(?:research|investigate|look up)\s+(.+)$", lambda m: _tool("research.run", {"topic": m.group(1)}, "Researching - this takes a minute")),
        (r"^(?:now\s+)?(?:search|google|find|look up|look for)\s+(?:me\s+)?(?:the\s+web\s+|online\s+)?(?:for\s+)?(.+)$", lambda m: _tool("browser.search", {"query": _search_q(m.group(1))})),
        # "run a self test / run the backup / run my routine" is a REQUEST, not a command line ("run a self test" ran the command "a self test")
        (r"^(?:run|execute|\$)\s+(?!(?:a|an|the|my|some|me|your|our|this|that)\b)(.+)$", lambda m: _tool("terminal.run", {"command": m.group(1)})),
        (r"^(?:read|show|cat|open file)\s+(?:the\s+)?(?:file\s+)?(\S+)$", lambda m: _tool("fs.read", {"path": m.group(1)})),
        (r"^(?:list|ls)(?:\s+files)?(?:\s+in)?\s*(\S*)$", lambda m: _tool("fs.list", {"path": m.group(1) or "."})),
        (r"clipboard", lambda m: _tool("clipboard.get", {})),
        (r"^(?:what(?:'s| is) )?the\s+(?:time|date)|^(?:what time is it|time|date)$", lambda m: _tool("system.time", {})),
        (r"^(?:make a |create a |take a )?backup", lambda m: _tool("backup.create", {"label": "manual"})),
        (r"^git\s+status", lambda m: _tool("git.run", {"args": "status", "path": "."})),
        (r"^(?:play|put on)\s+(.+)$", lambda m: _tool("service.go", {"action": "play", "query": m.group(1)})),
        (r"^(pause|resume|next|skip|previous|stop)(?:\s+(?:the\s+)?(?:music|song|track))?$", lambda m: _tool("media.control", {"action": m.group(1)})),
        (r"^(?:scan|analy[sz]e)\s+(?:the\s+)?(?:project|folder|directory|repo)\s+(\S+)", lambda m: _tool("dev.scan_project", {"path": m.group(1)})),
        (r"^(?:emergency stop|estop|stop everything)", lambda m: _tool("estop.trigger", {"reason": "voice/text command"})),
        (r"^(?:verify|check)\s+audit", lambda m: _tool("audit.verify", {})),
        (r"^(?:strategy|stats)\s*(?:report)?$", lambda m: _tool("strategy.report", {})),
        (r"^(?:mistakes?|what went wrong)", lambda m: _tool("mistakes.report", {})),
        # Last resort, after every specific "what's my battery/ip/..." rule above: a personal fact -> search what I remember
        # Only PERSONAL facts: "what's my homework / disk space / gpu" must keep reaching their own tools or the model.
        (r"^what(?:'s| is| was) my (name|birthday|age|(?:home )?address|favou?rite [a-z ]{2,20}|school|job|blood type|shoe size|"
         r"locker (?:code|number|combination)|(?:wife|husband|partner|girlfriend|boyfriend|mom|mum|dad|mother|father|sister|brother|"
         r"son|daughter|dog|cat|pet|teacher|boss|best friend)(?:'s (?:name|birthday|number))?)\??$",
         lambda m: _tool("memory.search", {"query": "my " + m.group(1)})),
        # 'forget my locker code' - after every specific 'forget my mood data' style rule
        # 'forget my X' is memory; 'delete my latest download' is a FILE (files.latest_act) - only 'forget' (or an explicit
        # 'the memory about') reaches memory
        (r"^forget (?:what i told you about |the memory about |that )?(my .{2,80}?)$|^(?:delete|remove) (?:what i told you about |the memory about )(my .{2,80}?)$",
         lambda m: _tool("memory.forget_about", {"text": m.group(1) or m.group(2)})),
        # your lists (intel/lists.py) - LAST, so specific lists (scan list, reading list of a project...) keep their own rules
        (r"^(?:add|put) (.{1,300}?) (?:to|on|onto) (?:my |the )?(?:([a-z][\w' -]{0,30}?) )?list(?: (?:for|by|due|due on|before|on) ([a-z0-9][\w /-]{1,20}))?$",
         lambda m: _tool("lists.add", {"list": m.group(2) or "to-do", "items": m.group(1), **({"due": m.group(3)} if m.group(3) else {})})),
        (r"^what'?s due on my (?:to ?do |to-do )?lists?(?: (today|tomorrow|this week|in the next (\d{1,2}) days))?\??$|^what do i (?:have|need) to do (today|this week)\??$",
         lambda m: _tool("lists.due", {"days": 7 if "week" in (m.group(1) or m.group(3) or "") else 1 if (m.group(1) == "tomorrow") else int(m.group(2)) if m.group(2) else 0})),
        (r"^(?:what'?s|what is|show(?: me)?|read(?: me)?|open) (?:(?:left|still|remaining) )?(?:on )?(?:my |the )?(?:([a-z][\w' -]{0,30}?) )?list\??$|^what'?s (?:left |still |remaining )?on (?:my |the )?(?:([a-z][\w' -]{0,30}?) )?list\??$",
         lambda m: _list_show(m.group(1) or m.group(2) or "")),
        (r"^(?:what|which) lists? (?:do i have|have i got)\??$|^show (?:me )?(?:all )?my lists$", lambda m: _tool("lists.all", {})),
        (r"^(?:cross off|tick off|check off|mark off|mark) (.{1,120}?)(?: as done| done)?(?: (?:on|from) (?:my |the )?(?:([a-z][\w' -]{0,30}?) )?list)?$",
         lambda m: _tool("lists.done", {"item": m.group(1), **({"list": m.group(2)} if m.group(2) else {})})),
        (r"^(?:remove|take|delete) (.{1,120}?) (?:from|off) (?:my |the )?(?:([a-z][\w' -]{0,30}?) )?list$",
         lambda m: _tool("lists.remove", {"item": m.group(1), "list": m.group(2) or "to-do"})),
        (r"^(?:clear|empty|wipe) (?:my |the )?(?:([a-z][\w' -]{0,30}?) )?list$", lambda m: _tool("lists.clear", {"list": m.group(1) or "to-do"})),
        # 'undo that' with nothing more specific: the LAST change Pakman made, from the audit log (core/undolast.py)
        (r"^(?:please )?(?:undo|reverse|revert|take back) (?:that|it|this|the last (?:thing|change|action)|what you (?:just )?did|your last (?:change|action))$|^take (?:that|it) back$",
         lambda m: _tool("undo.last", {})),
        (r"^(?:is|why is) (?:my |the |this )?(?:pc|computer|laptop|system|machine)(?: running| being| so| really)* (?:slow|sluggish|laggy|lagging)(?: today| right now| lately)?\??$|"
         r"^why (?:is|does) (?:my |the |this )?(?:pc|computer|laptop) (?:so |running )?(?:slow|lag(?:gy)?|freezing)\??$|^(?:my |the )?(?:pc|computer|laptop) (?:is|feels) (?:so |really )?(?:slow|sluggish|laggy)$|"
         r"^what(?:'s| is) slowing (?:down )?(?:my |the )?(?:pc|computer|laptop)(?: down)?\??$|^speed up my (?:pc|computer|laptop)$",
         lambda m: _tool("pc.slow", {}, "Measuring what's slowing your PC")),
        # chance: a real random pick (the secrets module), never a model's 'random'
        (r"^(?:flip|toss) (?:a |the )?coin$|^heads or tails\??$", lambda m: _tool("random.pick", {"what": "coin"})),
        (r"^roll (?:a |the |(\d{1,2}) )?(?:dice|die)$", lambda m: _tool("random.pick", {"what": "dice", "count": m.group(1) or "1"})),
        (r"^(?:pick|choose|give me) a (?:random )?number (?:between|from) (-?\d{1,9}) (?:and|to) (-?\d{1,9})$",
         lambda m: _tool("random.pick", {"what": "number", "low": m.group(1), "high": m.group(2)})),
        (r"^(?:where(?:'s| is| are)|find where) (?:my |the )?(.{2,50}?)(?: file| document)?\??$",
         lambda m: None if re.search(r"\b(?:i|you|we|it|nearest|closest|near|weather|phone|car|keys|mouse|cursor|pakman|downloads?|documents|desktop|pictures|music|videos)\b|folder$|\\b(?:button|setting|settings|icon|menu|link|option|tab|project)\\b", m.group(1)) or len(m.group(1).split()) > 4
         else _tool("files.where", {"name": m.group(1)})),
        (r"^(?:set|make|add|create) (?:a |an )?reminder (?:for|at) (.{1,30}?) (?:called|named|saying|that says|to) (.{2,120})$",
         lambda m: _tool("reminder.add", {"when": ("at " if not re.match(r"(?:in|at|on|tomorrow|today|next)\b", m.group(1)) else "") + m.group(1).strip(),
                                          "text": m.group(2).strip()})),
        (r"^when(?:'s| is) (?:my |our )?([a-z][\w' -]{1,40}?)(?:'s|s') birthday\??$", lambda m: _tool("person.birthdays", {"days": 366})),
        (r"^forget (?:everything|all) (?:about|you know about) (.{2,60})$", lambda m: _tool("memory.forget_about", {"text": m.group(1).strip()})),
    ]
    try:
        from .style import parse_request as _style_req
        sr = _style_req(low)
    except Exception:  # noqa: BLE001
        sr = None
    if sr:
        return _tool("style.reset", {}) if sr[0] == "reset" else _tool("style.set", {"trait": sr[0], "direction": sr[1]})
    for pat, build in rules:
        rx = _RULE_RX.get(pat)
        if rx is None:                           # 460+ rules: more than re's shared cache holds, so it recompiled them all per request
            rx = _RULE_RX[pat] = re.compile(pat, re.I)
        m = rx.search(low)
        if m:
            # re-match against the original-case text so paths/queries keep their capitalisation
            m2 = rx.search(t.rstrip("?!. "))
            r = build(m2 or m)
            if r is not None:                    # a rule may decline ("text me the score" is not a team): later rules get their turn
                return r
    if re.match(r"^(hi|hello|hey|yo|sup)\b", low):
        return {"final": f"At your service, {ADDRESS}. I'm running without a language model, so I take direct commands - say 'help' for the list."}
    if re.match(r"^(thanks|thank you|cheers|nice|good job|well done)", low):
        return {"final": f"My pleasure, {ADDRESS}."}
    if re.match(r"^(who are you|what are you|what is your name|introduce yourself)", low):
        return {"final": f"I'm Pakman, {ADDRESS} - your personal assistant. I run on this machine and can operate it for you."}
    if re.match(r"^how are you|^how(?:'s| is) it going", low):
        return {"final": f"Fully operational, {ADDRESS}."}
    if re.match(r"^(?:tell me )?(?:a )?joke", low):
        return {"final": "I'd tell you a UDP joke, but you might not get it."}
    if low in ("help", "what can you do", "commands"):
        return {"final": HELP}
    return None


class OfflineBackend(Backend):
    name = "offline"
    kind = "offline"

    def available(self) -> bool:
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False) -> str:
        last = messages[-1]["content"] if messages else ""
        if last.startswith("[tool_result"):
            head, _, body = last.partition("\n")
            ok = "ok=True" in head
            body = re.sub(r"</?untrusted_content>|\(Treat the above.*$", "", body, flags=re.S).strip()
            read, self._read = getattr(self, "_read", ""), ""
            pre = f'(I read that as "{read}".)\n' if read else ""          # blueprint 25: the typo-fixed reading it acted on
            return json.dumps({"final": pre + (body[:3500] if ok else f"That didn't work:\n{body[:1500]}")})
        act = intent(last)
        self._read = (act or {}).get("normalized", "")
        if act is None:
            return json.dumps({"final": "I didn't catch that - I'm offline (no AI model connected).\n\n" + HELP})
        return json.dumps(act)
