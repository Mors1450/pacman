"""Starter vocabulary decks (everyday words and phrases). Kept small and common on purpose: they are for offline word lookup
and a first week of spaced repetition. Format: (english, translation)."""

DECKS = {
    "spanish": [
        ("hello", "hola"), ("goodbye", "adiós"), ("please", "por favor"), ("thank you", "gracias"), ("you're welcome", "de nada"),
        ("yes", "sí"), ("no", "no"), ("excuse me", "perdón"), ("sorry", "lo siento"), ("good morning", "buenos días"),
        ("good night", "buenas noches"), ("how are you?", "¿cómo estás?"), ("water", "agua"), ("food", "comida"), ("house", "casa"),
        ("friend", "amigo"), ("today", "hoy"), ("tomorrow", "mañana"), ("yesterday", "ayer"), ("big", "grande"),
        ("small", "pequeño"), ("good", "bueno"), ("bad", "malo"), ("where is the bathroom?", "¿dónde está el baño?"),
        ("I don't understand", "no entiendo"), ("how much does it cost?", "¿cuánto cuesta?"), ("I want", "quiero"),
        ("one", "uno"), ("two", "dos"), ("three", "tres"), ("book", "libro"), ("time", "tiempo"), ("work", "trabajo"),
    ],
    "french": [
        ("hello", "bonjour"), ("goodbye", "au revoir"), ("please", "s'il vous plaît"), ("thank you", "merci"), ("you're welcome", "de rien"),
        ("yes", "oui"), ("no", "non"), ("excuse me", "excusez-moi"), ("sorry", "désolé"), ("good evening", "bonsoir"),
        ("good night", "bonne nuit"), ("how are you?", "comment allez-vous ?"), ("water", "eau"), ("food", "nourriture"), ("house", "maison"),
        ("friend", "ami"), ("today", "aujourd'hui"), ("tomorrow", "demain"), ("yesterday", "hier"), ("big", "grand"),
        ("small", "petit"), ("good", "bon"), ("bad", "mauvais"), ("where is the bathroom?", "où sont les toilettes ?"),
        ("I don't understand", "je ne comprends pas"), ("how much does it cost?", "combien ça coûte ?"), ("I want", "je veux"),
        ("one", "un"), ("two", "deux"), ("three", "trois"), ("book", "livre"), ("time", "temps"), ("work", "travail"),
    ],
    "german": [
        ("hello", "hallo"), ("goodbye", "auf Wiedersehen"), ("please", "bitte"), ("thank you", "danke"), ("you're welcome", "gern geschehen"),
        ("yes", "ja"), ("no", "nein"), ("excuse me", "entschuldigung"), ("sorry", "es tut mir leid"), ("good morning", "guten Morgen"),
        ("good night", "gute Nacht"), ("how are you?", "wie geht es dir?"), ("water", "Wasser"), ("food", "Essen"), ("house", "Haus"),
        ("friend", "Freund"), ("today", "heute"), ("tomorrow", "morgen"), ("yesterday", "gestern"), ("big", "groß"),
        ("small", "klein"), ("good", "gut"), ("bad", "schlecht"), ("where is the bathroom?", "wo ist die Toilette?"),
        ("I don't understand", "ich verstehe nicht"), ("how much does it cost?", "wie viel kostet das?"), ("I want", "ich möchte"),
        ("one", "eins"), ("two", "zwei"), ("three", "drei"), ("book", "Buch"), ("time", "Zeit"), ("work", "Arbeit"),
    ],
    "japanese": [
        ("hello", "konnichiwa (こんにちは)"), ("goodbye", "sayonara (さようなら)"), ("please", "onegaishimasu (お願いします)"),
        ("thank you", "arigatou (ありがとう)"), ("yes", "hai (はい)"), ("no", "iie (いいえ)"), ("excuse me", "sumimasen (すみません)"),
        ("good morning", "ohayou (おはよう)"), ("good night", "oyasumi (おやすみ)"), ("water", "mizu (水)"), ("friend", "tomodachi (友達)"),
        ("today", "kyou (今日)"), ("tomorrow", "ashita (明日)"), ("I don't understand", "wakarimasen (わかりません)"),
        ("one", "ichi (一)"), ("two", "ni (二)"), ("three", "san (三)"), ("book", "hon (本)"),
    ],
}
LANG_CODES = {"es": "spanish", "fr": "french", "de": "german", "ja": "japanese", "jp": "japanese"}


def lookup(word: str, language: str | None = None) -> list[tuple[str, str, str]]:
    """Offline dictionary lookup in both directions. Returns [(language, english, translation)]."""
    w = word.strip().lower().rstrip("?!. ")
    out = []
    for lang, pairs in DECKS.items():
        if language and lang != language:
            continue
        for en, tr in pairs:
            if w == en.lower().rstrip("?!. ") or w == tr.lower().split(" (")[0].rstrip("?!. ").strip():
                out.append((lang, en, tr))
    return out
