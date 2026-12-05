"""PacMan's face: the full-screen, no-typing view.

Black screen. "PacMan" and "Made By ISF Intel Sonic Framework" in green, and under them one green triangle tipped to point 75 degrees
off vertical. It breathes while idle and moves while PacMan talks. That's all - everything else happens by voice.

`FaceState` turns what PacMan is doing (events on the bus) into one of a few moods the page draws:
    idle       slow breathing
    listening  you said the wake word / PacMan is hearing you: brighter, steadier glow
    thinking   working on it (also while tools run): a slow shimmer
    speaking   talking: the triangle pulses and sways with a speech-like rhythm
    asking     waiting for your yes/no (an approval is pending): the caption says what to answer
    stopped    emergency stop is on: the whole thing turns red
The page only ever sees the mood + an optional one-line caption, never anything from your files. (There is no microphone level or TTS
amplitude to read from the speech engine, so "moves when it talks" is a speech-like animation, not a real waveform.)"""
from __future__ import annotations

import threading
import time

from ..util import redact, short

TITLE = "PacMan"
CREDIT = "Made By ISF Intel Sonic Framework"
ANGLE_DEFAULT = 75
LISTEN_SECS = 9.0           # how long "listening" lasts after the wake word if nothing else happens
THINK_SECS = 90.0           # give up showing "thinking" after this long (a crash must not leave it spinning)
SPEAK_SECS = 120.0          # same for "speaking"


class FaceState:
    def __init__(self, now=time.time):
        self.now = now
        self._lock = threading.Lock()
        self._speaking = False
        self._speak_t = 0.0
        self._listen_until = 0.0
        self._think_until = 0.0
        self._pending: set = set()
        self._stopped = False
        self._tools = 0
        self._caption = ""
        self._caption_until = 0.0
        self.notice = ""                 # a standing message (e.g. "no microphone found") shown until fixed

    # ---- events from the bus
    def feed(self, ev: dict) -> None:
        k = ev.get("kind")
        t = self.now()
        with self._lock:
            if k == "speaking":
                self._speaking = bool(ev.get("on"))
                self._speak_t = t
                if self._speaking:
                    self._think_until = 0.0
                    self._listen_until = 0.0
            elif k == "voice_wake":
                self._listen_until = t + LISTEN_SECS
            elif k == "voice_heard":
                self._listen_until = 0.0
                self._think_until = t + THINK_SECS
            elif k in ("tool_start", "task_step"):
                if k == "tool_start":
                    self._tools += 1
                self._think_until = t + THINK_SECS
            elif k == "tool_end":
                self._tools = max(0, self._tools - 1)
            elif k in ("answer", "task") and (k == "answer" or ev.get("status") in ("done", "failed")):
                if self._tools <= 0:
                    self._think_until = 0.0
            elif k == "approval_request":
                self._pending.add(ev.get("id"))
                self._caption = short(redact(f"say YES or NO:  {ev.get('summary', '')}"), 90)
                self._caption_until = 0.0
            elif k == "approval_done":
                self._pending.discard(ev.get("id"))
            elif k == "estop":
                self._stopped = True
            elif k == "resume":
                self._stopped = False

    def say_caption(self, text: str, secs: float = 6.0) -> None:
        with self._lock:
            self._caption = short(redact(text), 90)
            self._caption_until = self.now() + secs

    # ---- what the page draws
    def mood(self) -> str:
        t = self.now()
        with self._lock:
            if self._stopped:
                return "stopped"
            if self._pending:
                return "asking"
            if self._speaking and t - self._speak_t < SPEAK_SECS:
                return "speaking"
            if t < self._think_until:
                return "thinking"
            if t < self._listen_until:
                return "listening"
            return "idle"

    def snapshot(self, captions: str = "alerts") -> dict:
        """captions: 'off' | 'alerts' (only questions, emergency stop and problems) | 'all' (also the last thing said)."""
        mood = self.mood()
        t = self.now()
        cap = ""
        with self._lock:
            if mood == "asking":
                cap = self._caption
            elif mood == "stopped":
                cap = "EMERGENCY STOP - to resume, run: pacman-ai resume"
            elif self.notice:
                cap = self.notice
            elif captions == "all" and self._caption and (self._caption_until == 0.0 or t < self._caption_until):
                cap = self._caption
        if captions == "off" and mood not in ("asking", "stopped"):
            cap = ""
        return {"mood": mood, "caption": cap}


# ---------------------------------------------------------------------------- the page (external files only: the HUD's CSP forbids inline scripts)
PAGE = ("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PacMan</title><link rel="stylesheet" href="/face.css"></head><body>
<canvas id="c"></canvas><div id="cap"></div><script src="/face.js"></script></body></html>""").encode()

CSS = b"""
html,body{margin:0;height:100%;background:#000;overflow:hidden;cursor:none;user-select:none}
canvas{position:fixed;inset:0;width:100%;height:100%;display:block}
#cap{position:fixed;left:0;right:0;bottom:6vh;text-align:center;color:#00ff55;opacity:.0;transition:opacity .5s;
 font:600 clamp(14px,2.2vmin,26px)/1.3 ui-monospace,"DejaVu Sans Mono",Menlo,Consolas,monospace;letter-spacing:.08em;padding:0 6vw}
#cap.on{opacity:.85}#cap.red{color:#ff3b3b}
"""

# angle, title and credit are filled in from /api/face so they can be changed in config without touching the page
JS = b"""
'use strict';
const cv=document.getElementById('c'),g=cv.getContext('2d'),cap=document.getElementById('cap');
let W=0,H=0,DPR=1,face={mood:'idle',caption:'',angle:75,title:'PacMan',credit:'Made By ISF Intel Sonic Framework'};
let energy=0,glow=0.35,sway=0,seed=Math.random()*100,red=0;
function size(){DPR=Math.min(2,window.devicePixelRatio||1);W=innerWidth;H=innerHeight;cv.width=W*DPR;cv.height=H*DPR;g.setTransform(DPR,0,0,DPR,0,0)}
addEventListener('resize',size);size();
addEventListener('dblclick',()=>{if(!document.fullscreenElement)document.documentElement.requestFullscreen&&document.documentElement.requestFullscreen()});
async function poll(){try{const r=await fetch('/api/face',{cache:'no-store'});if(r.ok){face=Object.assign(face,await r.json())}}catch(e){}setTimeout(poll,120)}
poll();
function speech(t){ // a syllable-like rhythm: ~4 beats a second, uneven, with short pauses between phrases
 const beat=Math.pow(Math.abs(Math.sin(t*2*Math.PI*2.1+Math.sin(t*1.3)*2)),0.8);
 const word=0.55+0.45*Math.sin(t*2*Math.PI*0.6+seed);const pause=Math.sin(t*2*Math.PI*0.23+seed*2)>0.82?0.15:1;
 return Math.min(1,beat*word*pause*1.15)}
function frame(ms){const t=ms/1000,m=face.mood;
 let tE=0,tG=0.35,wob=0;
 if(m==='idle'){tE=0.04+0.03*Math.sin(t*0.9);tG=0.30+0.08*Math.sin(t*0.9)}
 else if(m==='listening'){tE=0.10+0.02*Math.sin(t*3);tG=0.85}
 else if(m==='thinking'){tE=0.08+0.05*Math.sin(t*2.2);tG=0.55+0.25*Math.sin(t*2.2+1);wob=Math.sin(t*1.4)*1.2}
 else if(m==='speaking'){const s=speech(t);tE=0.10+0.55*s;tG=0.55+0.45*s;wob=Math.sin(t*5.2)*3.2*s+Math.sin(t*2.3)*1.2}
 else if(m==='asking'){tE=0.10+0.08*Math.sin(t*3.6);tG=0.6+0.4*Math.abs(Math.sin(t*1.8))}
 else if(m==='stopped'){tE=0.02;tG=0.5}
 const k=m==='speaking'?0.35:0.08;energy+=(tE-energy)*k;glow+=(tG-glow)*0.12;sway+=(wob-sway)*0.2;red+=(((m==='stopped')?1:0)-red)*0.1;
 const col=(a)=>{const r=Math.round(0+255*red),gr=Math.round(255-(255-59)*red),b=Math.round(85-(85-59)*red);return 'rgba('+r+','+gr+','+b+','+a+')'};
 g.clearRect(0,0,W,H);g.fillStyle='#000';g.fillRect(0,0,W,H);
 const u=Math.min(W,H),cx=W/2;
 g.textAlign='center';g.textBaseline='alphabetic';g.fillStyle=col(1);g.shadowColor=col(0.9);g.shadowBlur=u*0.03*(0.5+glow);
 g.font='700 '+Math.round(u*0.10)+'px ui-monospace,"DejaVu Sans Mono",Menlo,Consolas,monospace';
 const ty=H*0.19;g.fillText(face.title,cx,ty);
 g.shadowBlur=u*0.008;g.fillStyle=col(0.85);g.font='500 '+Math.round(u*0.028)+'px ui-monospace,"DejaVu Sans Mono",Menlo,Consolas,monospace';
 g.fillText(face.credit,cx,ty+u*0.07);
 // the triangle: isosceles, apex tipped `angle` degrees clockwise from straight up
 const R=u*0.24*(1+energy*0.35),cy=H*0.60;
 g.save();g.translate(cx,cy);g.rotate(((face.angle+sway)*Math.PI)/180);
 g.beginPath();g.moveTo(0,-R);g.lineTo(R*0.72,R*0.62);g.lineTo(-R*0.72,R*0.62);g.closePath();
 g.shadowColor=col(0.95);g.shadowBlur=u*(0.02+0.07*glow);g.fillStyle=col(0.92);g.fill();
 g.shadowBlur=0;g.lineWidth=Math.max(1,u*0.004);g.strokeStyle=col(1);g.lineJoin='miter';g.stroke();
 g.restore();
 const on=!!face.caption;if(cap.textContent!==face.caption)cap.textContent=face.caption||cap.textContent;
 cap.className=(on?'on':'')+(red>0.5?' red':'');
 requestAnimationFrame(frame)}
requestAnimationFrame(frame);
"""
