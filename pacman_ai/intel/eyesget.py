""""Give yourself eyes": download a free vision model through Ollama (no account, no API key) so "what am I looking at"
understands pictures, not just the text on screen. Runs in the background; the result is posted to the chat."""
from __future__ import annotations

import json
import threading
import urllib.request

from ..core import models as _models


def pick(vram_gb: float, ram_gb: float) -> str:
    """Qwen3-VL (free on Ollama). Sized to fit next to the main model on this PC."""
    if vram_gb >= 7.5:
        return "qwen3-vl:8b"
    if vram_gb >= 3.5 or ram_gb >= 16:
        return "qwen3-vl:4b"
    return "qwen3-vl:2b"


class EyesGetter:
    def __init__(self, app, opener=urllib.request.urlopen, hw=None, installed=None):
        self.app, self.opener = app, opener
        self.hw = hw
        self.installed = installed
        self.state = {"model": "", "pct": 0, "status": "", "done": True, "error": ""}

    def _url(self) -> str:
        return (self.app.cfg.get("brain.ollama_url") or "http://127.0.0.1:11434").rstrip("/")

    def _installed(self) -> list[str] | None:
        if self.installed is not None:
            return self.installed()
        try:
            with self.opener(self._url() + "/api/tags", timeout=3) as r:
                return [m.get("name", "") for m in json.loads(r.read().decode("utf-8", "replace")).get("models", [])]
        except Exception:  # noqa: BLE001
            return None

    def start(self) -> str:
        have = self._installed()
        if have is None:
            return "My AI engine (Ollama) isn't running, so I can't download eyes right now. Start it from the AI model page and ask again."
        vis = [m for m in have if _models.profile(m).vision]
        if vis:
            return f"I already have eyes ({vis[0]}). Ask \"what am I looking at\" and I'll look at the picture, not just the text."
        if not self.state["done"]:
            return f"Already downloading my eyes ({self.state['model']}, {self.state['pct']}%)."
        if self.hw is None:
            from ..core import hardware
            h = hardware.detect()
            vram, ram = h.vram_gb, h.ram_gb
        else:
            vram, ram = self.hw
        model = pick(vram, ram)
        self.state = {"model": model, "pct": 0, "status": "starting", "done": False, "error": ""}
        threading.Thread(target=self._pull, args=(model,), daemon=True, name="pakman-eyes").start()
        return (f"Downloading free eyes for me ({model}, a few GB, no account or key needed). "
                "I'll tell you when it's ready - keep using me meanwhile.")

    def _pull(self, model: str) -> None:
        ok = False
        try:
            req = urllib.request.Request(self._url() + "/api/pull", data=json.dumps({"name": model, "stream": True}).encode(),
                                         headers={"Content-Type": "application/json"})
            with self.opener(req, timeout=7200) as r:
                for line in r:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    self.state["status"] = str(d.get("status", ""))[:60]
                    if d.get("total"):
                        self.state["pct"] = int(100 * d.get("completed", 0) / d["total"])
            self.app.cfg.set("brain.ollama_vision_model", model)
            self.state.update(pct=100, status="ready")
            ok = True
        except Exception as e:  # noqa: BLE001
            self.state["error"] = str(e)[:200]
        finally:
            self.state["done"] = True
        try:
            self.app.audit.log("eyes_download", model=model, ok=ok)
            self.app.bus.publish("background_done", id=f"eyes-{model}", status="done" if ok else "failed", prompt="Giving myself eyes",
                                 result=("My eyes are ready. Ask \"what am I looking at\" and I'll really look." if ok
                                         else f"The eyes download didn't finish ({self.state['error'] or 'unknown error'}). Say \"give yourself eyes\" to try again."))
        except Exception:  # noqa: BLE001
            pass
