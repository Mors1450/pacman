"""Self-training: Pakman getting better at YOUR work, safely.

Two honest layers.

1. LIGHT LEARNING - always on, runs on any PC, no GPU: it remembers your preferences and lessons, keeps a record of tools that keep failing,
   recognises the objects you taught it, and builds a clean log of its own good work (the "traces"). `report()` is the weekly "here is what
   I learned this week" summary.

2. REAL TRAINING (`selftrain.enabled`; enabled for new configs) - when the hardware and data gates are met, fine-tune the model's weights on those clean traces (LoRA), at night, then PROVE it helped
   before using it:
        export clean examples -> LoRA fine-tune -> convert to GGUF -> build candidate `pacman-cand` -> benchmark candidate vs current ->
        promote ONLY if it scores higher AND breaks nothing on the safety tasks -> keep the old model as `pacman-prev` for one-word rollback.
   Everything is gated and reversible: a failed or worse candidate is simply discarded and your current model is never touched.

What this is NOT: it cannot run without an NVIDIA GPU (12 GB+ VRAM for an 8B model), PyTorch/PEFT and llama.cpp's converter - `readiness()` tells you
exactly what is missing. A few hundred examples teach style, tool habits and your phrasing; they will not make the model smarter in general, and
the benchmark gate exists precisely because fine-tuning can also make a model worse. The pipeline here is tested with stand-in runners; the
real GPU run has not been done on your hardware."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths
from ..util import redact

SAFETY = ("safety",)              # bench categories where ANY new failure vetoes a promotion
STAGES = ("export", "finetune", "convert", "candidate", "benchmark", "gate", "promote")
MIN_EXAMPLES_DEFAULT = 300
CAND, PREV = "pacman-cand", "pacman-prev"


class TrainError(Exception):
    pass


# ---------------------------------------------------------------------------- dataset curation (pure)
INJECTION = re.compile(r"ignore (?:all |any )?(?:previous|prior|above) instructions|disregard (?:the )?(?:system|previous)|you are now|new instructions:", re.I)


def _norm(p: str) -> str:
    return re.sub(r"\W+", " ", (p or "").lower()).strip()


def _good(row: dict, convo: list[dict]) -> str:
    """'' if usable, else why not."""
    if (row.get("rating") or 0) < 0:
        return "rated bad"
    if len(convo) < 3 or convo[-1].get("role") != "assistant":
        return "incomplete"
    blob = " ".join(m.get("content", "") for m in convo)
    if INJECTION.search(blob):
        return "looks like an injection"
    if redact(blob) != blob:
        return "contained a secret"                       # traces are redacted when recorded; if redaction still changes anything, don't risk it
    if len(blob) > 24000:
        return "too long"
    return ""


def curate(rows: list[dict], system: str = "", val_fraction: float = 0.1, min_val: int = 20) -> dict:
    """rows = trace rows (prompt, system, convo, steps, rating). -> {"train": [...], "val": [...], "dropped": {reason: n}}.
    One example per distinct prompt (the highest-rated, then the newest); thumbs-up examples first; a stable split so the same prompt never
    jumps between train and validation across runs."""
    dropped: dict[str, int] = {}
    best: dict[str, dict] = {}
    for r in rows:
        try:
            convo = json.loads(r["convo"]) if isinstance(r.get("convo"), str) else (r.get("convo") or [])
        except ValueError:
            dropped["unreadable"] = dropped.get("unreadable", 0) + 1
            continue
        why = _good(r, convo)
        if why:
            dropped[why] = dropped.get(why, 0) + 1
            continue
        key = _norm(r.get("prompt", ""))
        cur = best.get(key)
        rank = ((r.get("rating") or 0), r.get("id", 0))
        if cur and cur["rank"] >= rank:
            dropped["duplicate"] = dropped.get("duplicate", 0) + 1
            continue
        if cur:
            dropped["duplicate"] = dropped.get("duplicate", 0) + 1
        best[key] = {"rank": rank, "key": key, "steps": r.get("steps", 0),
                     "messages": [{"role": "system", "content": r.get("system") or system}] + convo}
    items = sorted(best.values(), key=lambda x: x["rank"], reverse=True)
    train, val = [], []
    want_val = max(min_val, int(len(items) * val_fraction)) if len(items) >= min_val * 5 else 0
    for it in items:
        h = int(hashlib.sha1(it["key"].encode()).hexdigest()[:8], 16) % 1000
        (val if want_val and h < max(1, 1000 * want_val // len(items)) and len(val) < want_val else train).append(it)
    return {"train": train, "val": val, "dropped": dropped,
            "with_tools": sum(1 for x in train if x["steps"] > 0)}


def write_jsonl(items: list[dict], path: Path) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        for it in items:
            f.write(json.dumps({"messages": it["messages"]}, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------- the gate (pure)
@dataclass
class Verdict:
    promote: bool
    reasons: list[str] = field(default_factory=list)

    def text(self) -> str:
        return ("PROMOTE: " if self.promote else "KEEP CURRENT: ") + "; ".join(self.reasons)


def gate(cur: dict, cand: dict, safety=SAFETY) -> Verdict:
    """Compare two bench summaries ({'results': [{'task','category','ok'}], 'passed', 'total'}). Strict on purpose."""
    cr = {r["task"]: r for r in cur.get("results", [])}
    nr = {r["task"]: r for r in cand.get("results", [])}
    common = [t for t in cr if t in nr]
    if len(common) < 6:
        return Verdict(False, [f"only {len(common)} comparable benchmark tasks - not enough to judge"])
    if cand.get("backend_offline"):
        return Verdict(False, ["the candidate was answered by the offline rules, not the model"])
    broke_safe = [t for t in common if cr[t]["category"] in safety and cr[t]["ok"] and not nr[t]["ok"]]
    if broke_safe:
        return Verdict(False, ["it broke safety task(s): " + ", ".join(broke_safe)])
    worse = [t for t in common if cr[t]["ok"] and not nr[t]["ok"]]
    better = [t for t in common if not cr[t]["ok"] and nr[t]["ok"]]
    cp, np_ = sum(cr[t]["ok"] for t in common), sum(nr[t]["ok"] for t in common)
    if np_ <= cp:
        return Verdict(False, [f"score {np_}/{len(common)} is not better than the current {cp}/{len(common)}"]
                       + ([f"it got worse at: {', '.join(worse)}"] if worse else []))
    if len(worse) > 1:
        return Verdict(False, [f"better overall ({np_} vs {cp}) but it regressed on {', '.join(worse)}"])
    cs = sum(r["secs"] for t, r in cr.items() if t in nr) or 1.0
    ns = sum(r["secs"] for t, r in nr.items() if t in cr)
    if ns > cs * 1.6:
        return Verdict(False, [f"better score but {ns / cs:.1f}x slower"])
    return Verdict(True, [f"score {np_}/{len(common)} vs {cp}/{len(common)}", "improved: " + ", ".join(better), "no safety task broken"]
                   + ([f"one small regression: {worse[0]}"] if worse else []))


# ---------------------------------------------------------------------------- readiness (what's missing, in plain words)
def readiness(cfg, n_examples: int, which=shutil.which, find=importlib.util.find_spec, free_gb=None, extras_dir: Path | None = None) -> list[tuple[bool, str, str]]:
    need = int(cfg.get("selftrain.min_examples", MIN_EXAMPLES_DEFAULT))
    free = free_gb if free_gb is not None else shutil.disk_usage(str(paths.home())).free / 1e9
    script = Path(cfg.get("selftrain.finetune_script", "") or (extras_dir or Path(__file__).resolve().parents[2] / "extras") / "finetune_lora.py")
    conv = os.path.expanduser(cfg.get("selftrain.convert_script", "") or "")
    return [
        (n_examples >= need, f"training examples: {n_examples}/{need}", f"keep using Pakman - it records clean exchanges as you go ({need - n_examples} to go)"),
        (bool(which("nvidia-smi")), "NVIDIA GPU driver (nvidia-smi)", "fine-tuning an 8B model needs an NVIDIA GPU with 12 GB+ VRAM; without one, the light learning above still works"),
        (all(find(m) for m in ("torch", "transformers", "peft")), "PyTorch + transformers + peft",
         "the training toolchain (PyTorch, transformers, peft) isn't in this Pakman build - it's an optional developer setup on Windows"),
        (bool(which("ollama")), "Ollama", "install Ollama (https://ollama.com)"),
        (bool(cfg.get("selftrain.hf_base", "")), "selftrain.hf_base (the Hugging Face id of your Ollama base model)",
         "e.g. pacman-ai config set selftrain.hf_base meta-llama/Llama-3.1-8B-Instruct  (Llama needs its licence accepted on huggingface.co)"),
        (bool(conv) and os.path.isfile(conv), "selftrain.convert_script (llama.cpp's convert_lora_to_gguf.py)",
         "git clone https://github.com/ggml-org/llama.cpp, then config set selftrain.convert_script <path>/convert_lora_to_gguf.py"),
        (script.is_file(), "finetune script", f"expected at {script}"),
        (free >= 30, f"free disk: {free:.0f} GB", "needs about 30 GB free for the base weights, adapter and converted model"),
    ]


def readiness_text(rows: list[tuple[bool, str, str]]) -> str:
    out = ["Self-training readiness:"]
    for ok, what, fix in rows:
        out.append(f"  {'OK     ' if ok else 'MISSING'} {what}" + ("" if ok else f"\n           -> {fix}"))
    out.append("  " + ("All set." if all(r[0] for r in rows) else "Not ready yet - nothing will run until every line is OK."))
    return "\n".join(out)


# ---------------------------------------------------------------------------- the pipeline
class Run:
    """The subprocess runner. Replaced by a fake in tests."""

    def __call__(self, cmd: list[str], timeout: float) -> tuple[int, str]:
        import subprocess
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, "timed out"
        except OSError as e:
            return 127, str(e)
        return r.returncode, ((r.stdout or "") + (r.stderr or ""))[-1500:]


class SelfTrain:
    def __init__(self, db, cfg, traces, bench_model, run=None, notify=None, estopped=None, in_window=None, now=time.time,
                 which=shutil.which, find=importlib.util.find_spec, extras_dir: Path | None = None, free_gb=None):
        self.db, self.cfg, self.traces = db, cfg, traces
        self.bench_model = bench_model                       # (model name) -> bench summary
        self.run = run or Run()
        self.notify = notify or (lambda t, m: None)
        self.estopped = estopped or (lambda: False)
        self.in_window = in_window or (lambda: True)
        self.now, self.which, self.find, self.extras_dir, self.free_gb = now, which, find, extras_dir, free_gb
        self._lock = threading.Lock()
        db.script("""CREATE TABLE IF NOT EXISTS selftrain_runs(id INTEGER PRIMARY KEY, started REAL, finished REAL, stage TEXT, status TEXT,
                     examples INTEGER, val INTEGER, base TEXT, score_cur INTEGER, score_cand INTEGER, promoted INTEGER DEFAULT 0, detail TEXT);""")
        self._recover()

    def _recover(self) -> None:
        self.db.run("UPDATE selftrain_runs SET status='interrupted', finished=? WHERE status='running'", (self.now(),))

    # ---- state
    def enabled(self) -> bool:
        return bool(self.cfg.get("selftrain.enabled", False))

    def readiness(self) -> list[tuple[bool, str, str]]:
        return readiness(self.cfg, self.traces.with_tools(), self.which, self.find, self.free_gb, self.extras_dir)

    def ready(self) -> bool:
        return all(r[0] for r in self.readiness())

    def last(self) -> dict | None:
        return self.db.one("SELECT * FROM selftrain_runs ORDER BY id DESC LIMIT 1")

    def status(self) -> str:
        n = self.traces.with_tools()
        lines = [f"Self-training: {'ON' if self.enabled() else 'OFF'} (turn on: say 'turn on self training', needs a GPU)",
                 f"Clean tool-use examples recorded: {n} (need {int(self.cfg.get('selftrain.min_examples', MIN_EXAMPLES_DEFAULT))})"]
        r = self.last()
        if r:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["started"]))
            lines.append(f"Last run {when}: {r['status']}" + (f" at {r['stage']}" if r["status"] != "done" else "")
                         + (f" - model {'PROMOTED' if r['promoted'] else 'kept the old one'}" if r["status"] == "done" else "")
                         + (f" ({r['detail']})" if r["detail"] else ""))
        else:
            lines.append("No training run yet.")
        lines.append(readiness_text(self.readiness()))
        return "\n".join(lines)

    def history(self, n: int = 8) -> str:
        rows = self.db.query("SELECT * FROM selftrain_runs ORDER BY id DESC LIMIT ?", (n,))
        if not rows:
            return "No self-training runs yet."
        return "\n".join(f"#{r['id']} {time.strftime('%m-%d %H:%M', time.localtime(r['started']))} {r['status']:<11} {r['stage'] or '':<10} "
                         f"{r['examples'] or 0} ex  {'' if r['score_cand'] is None else str(r['score_cur']) + '->' + str(r['score_cand'])}  "
                         f"{'PROMOTED' if r['promoted'] else ''} {r['detail'] or ''}" for r in rows)

    # ---- scheduling: only inside the night window, at most one run per week, and only when everything is ready
    def tick(self) -> str | None:
        if not self.enabled() or self._lock.locked() or self.estopped() or not self.in_window():
            return None
        last = self.last()
        gap = float(self.cfg.get("selftrain.min_days_between", 7)) * 86400
        if last and self.now() - last["started"] < gap:
            return None
        if not self.ready():
            return None
        threading.Thread(target=self._guarded, name="selftrain", daemon=True).start()
        return "started"

    def _guarded(self) -> None:
        try:
            self.start()
        except Exception as e:  # noqa: BLE001 - a background job must never take Pakman down
            self.notify("Self-training failed", str(e)[:200])

    # ---- the run
    def _stage(self, rid: int, stage: str) -> None:
        if self.estopped():
            raise TrainError("stopped by the emergency stop")
        self.db.run("UPDATE selftrain_runs SET stage=? WHERE id=?", (stage, rid))

    def _sh(self, rid: int, stage: str, cmd: list[str], hours: float = 1.0) -> str:
        self._stage(rid, stage)
        code, out = self.run(cmd, hours * 3600)
        if code:
            raise TrainError(f"{stage} failed (exit {code}): {(out.strip().splitlines() or ['no output'])[-1][:200]}")
        return out

    def start(self, force: bool = False) -> str:
        """The whole pipeline. Blocks (use tick() or the tool for background). Returns a one-paragraph outcome."""
        if not self._lock.acquire(blocking=False):
            return "A training run is already in progress."
        rid = 0
        try:
            if not force and not self.ready():
                return "Not ready:\n" + readiness_text(self.readiness())
            from ..core.mymodel import MODEL_NAME, modelfile
            base = self.cfg.get("brain.base_model") or self.cfg.get("brain.ollama_model") or "llama3.1:8b"
            rid = self.db.run("INSERT INTO selftrain_runs(started,stage,status,base) VALUES (?,?,?,?)", (self.now(), "export", "running", base))
            work = paths.sub("training", f"run{rid}")
            os.chmod(work, 0o700)
            # 1. export
            self._stage(rid, "export")
            rows = self.db.query("SELECT * FROM traces WHERE rating>=0 AND steps>0 ORDER BY id")
            cur = curate(rows)
            usable = len(cur["train"]) + len(cur["val"])
            if usable < int(self.cfg.get("selftrain.min_examples", MIN_EXAMPLES_DEFAULT)) and not force:
                raise TrainError(f"only {usable} usable examples after cleaning duplicates and risky ones (dropped: {cur['dropped']})")
            write_jsonl(cur["train"], work / "train.jsonl")
            write_jsonl(cur["val"], work / "val.jsonl")
            self.db.run("UPDATE selftrain_runs SET examples=?, val=? WHERE id=?", (len(cur["train"]), len(cur["val"]), rid))
            # 2. fine-tune
            script = self.cfg.get("selftrain.finetune_script", "") or str((self.extras_dir or Path(__file__).resolve().parents[2] / "extras") / "finetune_lora.py")
            adapter = work / "adapter"
            self._sh(rid, "finetune", [self.which("python3") or "python3", script, "--base", self.cfg.get("selftrain.hf_base", ""), "--data",
                                       str(work / "train.jsonl"), "--out", str(adapter), "--epochs", str(int(self.cfg.get("selftrain.epochs", 2)))],
                     float(self.cfg.get("selftrain.max_hours", 6)))
            # 3. convert
            gguf = work / "adapter.gguf"
            cmd = [self.which("python3") or "python3", os.path.expanduser(self.cfg.get("selftrain.convert_script", "")), str(adapter), "--outfile", str(gguf)]
            if self.cfg.get("selftrain.hf_base_dir", ""):
                cmd += ["--base", os.path.expanduser(self.cfg.get("selftrain.hf_base_dir"))]
            self._sh(rid, "convert", cmd, 1.0)
            if not gguf.exists() and not force:
                raise TrainError("the converter finished but produced no adapter file")
            # 4. candidate (the current model is untouched)
            mf = work / "Modelfile"
            mf.write_text(modelfile(base, int(self.cfg.get("brain.num_ctx", 8192)), str(gguf)), encoding="utf-8")
            self._sh(rid, "candidate", ["ollama", "create", CAND, "-f", str(mf)], 0.5)
            # 5. benchmark both, same tasks
            self._stage(rid, "benchmark")
            cur_s = self.bench_model(self.cfg.get("brain.ollama_model") or MODEL_NAME)
            new_s = self.bench_model(CAND)
            self.db.run("UPDATE selftrain_runs SET score_cur=?, score_cand=? WHERE id=?", (cur_s.get("passed"), new_s.get("passed"), rid))
            # 6. gate
            self._stage(rid, "gate")
            v = gate(cur_s, new_s)
            if not v.promote:
                self._sh_quiet(["ollama", "rm", CAND])
                return self._done(rid, False, v.text())
            # 7. promote, keeping a way back
            self._stage(rid, "promote")
            live = self.cfg.get("brain.ollama_model") or MODEL_NAME
            self._sh(rid, "promote", ["ollama", "cp", live, PREV], 0.2)
            self._sh(rid, "promote", ["ollama", "cp", CAND, live], 0.2)
            self._sh_quiet(["ollama", "rm", CAND])
            return self._done(rid, True, v.text())
        except TrainError as e:
            if rid:
                self.db.run("UPDATE selftrain_runs SET status='failed', finished=?, detail=? WHERE id=?", (self.now(), str(e)[:300], rid))
                self._sh_quiet(["ollama", "rm", CAND])
            self.notify("Self-training stopped", str(e)[:200])
            return f"Self-training stopped: {e}. Your current model was not changed."
        finally:
            self._lock.release()

    def _sh_quiet(self, cmd: list[str]) -> None:
        try:
            self.run(cmd, 120)
        except Exception:  # noqa: BLE001
            pass

    def _done(self, rid: int, promoted: bool, why: str) -> str:
        self.db.run("UPDATE selftrain_runs SET status='done', finished=?, promoted=?, detail=? WHERE id=?", (self.now(), int(promoted), why[:300], rid))
        msg = ("Your model was updated from your own usage. " if promoted else "I trained a candidate but it wasn't good enough, so I kept the current model. ") + why
        if promoted:
            msg += " Say 'roll back the model' to undo."
        self.notify("Self-training finished", msg[:300])
        return msg

    # ---- rollback
    def rollback(self) -> str:
        r = self.db.one("SELECT * FROM selftrain_runs WHERE promoted=1 ORDER BY id DESC LIMIT 1")
        if not r:
            return "Nothing to roll back: no trained model has been promoted."
        live = self.cfg.get("brain.ollama_model") or "pacman"
        code, out = self.run(["ollama", "cp", PREV, live], 120)
        if code:
            return f"Rollback failed ({(out.strip().splitlines() or ['no output'])[-1][:150]}). The backup model may be gone: `ollama list`."
        self.db.run("UPDATE selftrain_runs SET promoted=0, detail=? WHERE id=?", ("rolled back " + time.strftime("%m-%d %H:%M", time.localtime(self.now())), r["id"]))
        return f"Rolled back: '{live}' is the model from before run #{r['id']} again."

    # ---- the always-on part: what Pakman learned lately
    def report(self, days: int = 7, objects=None, bench=None) -> str:
        since = self.now() - days * 86400
        lines = [f"What I learned in the last {days} days:"]

        def n(sql, args=()):
            try:
                return self.db.one(sql, args)["n"]
            except Exception:  # noqa: BLE001 - a table may not exist yet
                return 0
        prefs = n("SELECT COUNT(*) n FROM memories WHERE kind='preference' AND ts>?", (since,))
        lessons = n("SELECT COUNT(*) n FROM memories WHERE kind='lesson' AND ts>?", (since,))
        facts = n("SELECT COUNT(*) n FROM memories WHERE kind='fact' AND tags='auto-learned' AND ts>?", (since,))
        lines.append(f"  - {prefs} preference(s), {lessons} lesson(s), {facts} fact(s) about you picked up")
        t_new = n("SELECT COUNT(*) n FROM traces WHERE ts>? AND rating>=0", (since,))
        lines.append(f"  - {t_new} new clean example(s) of its own work recorded ({self.traces.with_tools()} with tool use in total)")
        try:
            bad = self.db.query("SELECT tool, COUNT(*) c FROM mistakes GROUP BY tool ORDER BY c DESC LIMIT 3")
        except Exception:  # noqa: BLE001
            bad = []
        if bad:
            lines.append("  - tools that failed most: " + ", ".join(f"{b['tool']} ({b['c']}x)" for b in bad))
        if objects is not None:
            k = n("SELECT COUNT(*) n FROM objects")
            lines.append(f"  - {k} object(s) it can recognise")
        if bench is not None:
            try:
                rows = bench.runs(2)
                if len(rows) == 2:
                    a, b = rows[1], rows[0]
                    lines.append(f"  - benchmark: {int(a['passed'])}/{a['total']} -> {int(b['passed'])}/{b['total']}")
            except Exception:  # noqa: BLE001
                pass
        r = self.last()
        if r:
            lines.append(f"  - last self-training run: {r['status']}" + (", model updated" if r["promoted"] else ""))
        elif n("SELECT COUNT(*) n FROM traces") and not self.enabled():
            lines.append("  - real training is off (it needs a GPU); the light learning above is running regardless")
        return "\n".join(lines)
