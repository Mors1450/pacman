"""Sample code skill: reads its parameters from the JSON file Pakman hands over, prints a JSON result. No network, no files written."""
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as f:
    params = json.load(f)
text = str(params.get("text", ""))
words = re.findall(r"\b[\w'-]+\b", text)
result = {
    "words": len(words),
    "lines": len(text.splitlines()) if text else 0,
    "characters": len(text),
    "sentences": len([s for s in re.split(r"[.!?]+", text) if s.strip()]),
    "reading_minutes": round(len(words) / 230, 1),
}
print(json.dumps(result))
