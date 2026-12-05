"""Where did the time go? A small ring of per-request timings so slowness can be diagnosed instead of guessed at.

Each request records: how it was answered (fast path / model / direct), time building the prompt, time inside the model
(and how many calls), time running tools, and the prompt size. `report()` turns the recent ones into plain advice."""
from __future__ import annotations

import statistics
import threading
from collections import deque


class Latency:
    def __init__(self, size: int = 200):
        self._rows: deque = deque(maxlen=size)
        self._lock = threading.Lock()

    def add(self, **row) -> None:
        with self._lock:
            self._rows.append(row)

    def rows(self) -> list[dict]:
        with self._lock:
            return list(self._rows)

    @staticmethod
    def _pct(vals: list[float], p: float) -> float:
        if not vals:
            return 0.0
        vals = sorted(vals)
        return vals[min(len(vals) - 1, int(round(p * (len(vals) - 1))))]

    def summary(self) -> dict:
        rows = self.rows()
        out: dict = {"requests": len(rows)}
        if not rows:
            return out
        tot = [r.get("total", 0.0) for r in rows]
        out.update(p50=round(statistics.median(tot), 2), p95=round(self._pct(tot, 0.95), 2), worst=round(max(tot), 2))
        by: dict[str, list[float]] = {}
        for r in rows:
            by.setdefault(r.get("path", "model"), []).append(r.get("total", 0.0))
        out["paths"] = {k: {"n": len(v), "median": round(statistics.median(v), 2)} for k, v in by.items()}
        model = [r for r in rows if r.get("path") == "model"]
        if model:
            out["avg_calls"] = round(sum(r.get("calls", 0) for r in model) / len(model), 1)
            out["avg_prompt_chars"] = int(sum(r.get("prompt_chars", 0) for r in model) / len(model))
            out["avg_llm_secs"] = round(sum(r.get("llm", 0.0) for r in model) / len(model), 1)
            out["avg_build_secs"] = round(sum(r.get("build", 0.0) for r in model) / len(model), 2)
            out["slowest_call"] = round(max(r.get("slowest_call", 0.0) for r in model), 1)
        return out

    def advice(self) -> list[str]:
        s = self.summary()
        tips: list[str] = []
        if not s.get("requests"):
            return ["No requests recorded yet - ask me something, then ask again."]
        if s.get("avg_llm_secs", 0) > 20:
            tips.append("The model itself is the slow part. Use a smaller model (3B-8B), keep it loaded, and run `ollama ps` to check it "
                        "is on the GPU. A 14B+ model on CPU will take minutes per answer.")
        if s.get("slowest_call", 0) > 45:
            tips.append("One model call took very long - usually a cold model load. Prewarm is on by default; if your RAM is tight the model gets "
                        "unloaded - close other heavy apps or pick a smaller model.")
        if s.get("avg_calls", 0) > 2.5:
            tips.append("Requests need several model round-trips. Simple commands skip the model entirely; phrase them plainly "
                        "(\"volume 40\", \"what time is it\").")
        if s.get("avg_build_secs", 0) > 1.5:
            tips.append("Building the prompt is slow (memory/knowledge search). Shrink the knowledge base or turn off embeddings.")
        if s.get("avg_prompt_chars", 0) > 14000:
            tips.append("Prompts are large. Lower brain.context_chars and brain.max_tools.")
        return tips or ["Nothing stands out - timings look healthy."]

    def text(self) -> str:
        s = self.summary()
        if not s.get("requests"):
            return self.advice()[0]
        lines = [f"{s['requests']} requests - typical {s['p50']}s, slow ones {s['p95']}s, worst {s['worst']}s."]
        for k, v in s.get("paths", {}).items():
            lines.append(f"  {k}: {v['n']} requests, typically {v['median']}s")
        if "avg_calls" in s:
            lines.append(f"  model requests: {s['avg_calls']} model calls each, {s['avg_llm_secs']}s in the model, {s['avg_prompt_chars']} prompt chars")
        lines += ["Advice:"] + [f"  - {t}" for t in self.advice()]
        return "\n".join(lines)
