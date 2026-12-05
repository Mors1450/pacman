"""Model capability profiles: what each installed model can do, so PacMan picks the right one instead of "the first".

Works from the model NAME only (no downloads, no guessing at hardware): parameter size, vision, native tool calling,
reasoning/coder specialisation and a rough quality tier. Unknown models get conservative defaults."""
from __future__ import annotations

import re
from dataclasses import dataclass

VISION_HINTS = ("llava", "vision", "moondream", "minicpm-v", "qwen2.5vl", "qwen2-vl", "qwen3-vl", "gemma3", "llama3.2-vision",
                "bakllava", "granite3.2-vision", "mistral-small3")
TOOL_HINTS = ("llama3.1", "llama3.2", "llama3.3", "llama4", "qwen2.5", "qwen3", "mistral-nemo", "mistral-small", "mistral:",
              "command-r", "firefunction", "hermes3", "granite3", "gpt-oss", "smollm3", "devstral", "magistral")
CODER_HINTS = ("coder", "codellama", "deepseek-coder", "starcoder", "codegemma", "devstral", "granite-code")
REASON_HINTS = ("deepseek-r1", "qwq", "qwen3", "magistral", "gpt-oss", "phi4-reasoning", "-r1")
EMBED_HINTS = ("embed", "bge-", "minilm", "nomic", "mxbai", "snowflake-arctic-embed", "gte-")


@dataclass
class ModelInfo:
    name: str
    size_b: float          # billions of parameters (0 = unknown)
    vision: bool
    tools: bool            # supports native tool calling in Ollama
    coder: bool
    reasoning: bool
    embedding: bool

    @property
    def tier(self) -> int:
        """1 (tiny) .. 5 (large). Unknown size -> 2."""
        s = self.size_b
        if not s:
            return 2
        return 1 if s < 3 else 2 if s < 9 else 3 if s < 20 else 4 if s < 45 else 5


def _size(name: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*([bm])\b", name.lower().replace(":", " ").replace("-", " ").replace("_", " "))
    if m:
        v = float(m.group(1))
        return v if m.group(2) == "b" else v / 1000
    return 0.0


def profile(name: str) -> ModelInfo:
    low = name.lower()
    return ModelInfo(name=name, size_b=_size(low),
                     vision=any(h in low for h in VISION_HINTS),
                     tools=any(h in low for h in TOOL_HINTS) and not any(h in low for h in EMBED_HINTS),
                     coder=any(h in low for h in CODER_HINTS),
                     reasoning=any(h in low for h in REASON_HINTS),
                     embedding=any(h in low for h in EMBED_HINTS))


def choose(models: list[str], complexity: str = "normal", domain: str = "general", need_vision: bool = False,
           preferred: str = "") -> str | None:
    """Pick the best installed chat model for the job.

    simple  -> smallest decent model (fast, light)      hard -> biggest model (reasoning/coder bonus by domain)
    The configured `preferred` model wins ties so the user's own choice is respected."""
    infos = [profile(m) for m in models]
    infos = [i for i in infos if not i.embedding]
    if need_vision:
        infos = [i for i in infos if i.vision]
    if not infos:
        return None
    pref = preferred.split(":")[0].lower()

    def score(i: ModelInfo) -> float:
        s = 0.0
        if complexity == "simple":
            s += -abs(i.tier - 2) * 1.0          # aim for tier 2 (7-8B): quick but sensible
            s += 0.5 if i.tier >= 2 else -1.0    # but tiny models are too dumb to be trusted with tools
        elif complexity == "hard":
            s += i.tier * 1.0
            s += 0.8 if i.reasoning else 0.0
        else:
            s += min(i.tier, 3) * 0.8 - max(0, i.tier - 3) * 0.3
        if domain == "code" and i.coder:
            s += 1.2
        elif i.coder and domain != "code":
            s -= 0.9                             # coder models are worse at general chat / tool use
        if domain in ("math", "code") and i.reasoning and complexity != "simple":
            s += 0.5
        if i.tools:
            s += 0.6                             # native tool calling = fewer format failures
        if pref and i.name.lower().split(":")[0] == pref:
            s += 0.7
        return s

    return max(infos, key=score).name
