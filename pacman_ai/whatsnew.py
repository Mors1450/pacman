"""'What's new?' / 'What changes have you made to yourself?' - in plain words, newest first. Updated with every release."""
from __future__ import annotations

from . import __version__

CHANGES = [
    "When a smarter free AI model fits your PC, the main screen offers it once (\"Get it\" / \"Not now\") with a progress bar.",
    "I remember things you mention in passing (\"I live in Toronto\", \"call me Caleb\", \"my favourite artist is Drake\") - see and edit them on the Memory page.",
    "\"What's playing\" works for any app (YouTube in Chrome or Edge, Spotify, VLC...), not just Spotify.",
    "Sports scores with no account: \"did the Leafs win last night\", \"who won the game\" (after \"my team is the ...\"), live scores and the next game.",
    "Live prices with no account: \"what's Bitcoin at\", \"how's Tesla stock doing\", \"price of Ethereum in CAD\".",
    "Window control: \"put Chrome on the left and Discord on the right\", \"move this to my other monitor\", \"minimize everything\", \"make Chrome full screen\", \"close this window\".",
    "I notice new versions of myself by myself and show \"Install now / Later\" (your settings and memory are kept; the download is checked before it runs).",
    "\"Turn on dark mode\" / \"light mode\" switches Windows; \"make it louder\" works.",
    "Much better hearing: every request is re-heard by Whisper (built in, offline, free), so far fewer \"An air drops.\" mishearings.",
    "A full 9-step audio check (Voice page, or say \"check my audio\"): every step is tested for real - mic, sound captured, level, speech heard, speakers, sound played, voice made, interruption speed.",
    "Say several things at once: \"play Drake and pull up the weather\" does both.",
    "\"What am I looking at\" really reads your screen and explains it. Say \"give yourself eyes\" for a free picture-understanding model (no API key).",
    "I never tell you to get an API key or type a command. If my AI gets stuck repeating itself I retry it differently.",
    "\"Make yourself smarter\" tells you in plain words what I improved.",
    "If you can't hear me, I ask \"Can you hear me?\" with Yes/No buttons and try the Windows voice and each of your speakers until you can.",
    "If my nicer voice ever makes no sound, I switch to the Windows voice by myself instead of going silent.",
    "The microphone no longer switches itself off for good after \"find my mic\" or a settings change.",
    "\"Pull up ___\" opens the one best page and tells you in one line, instead of three tabs and a list of links.",
    "Spotify starts faster: I press play after 2 seconds instead of 8, and songs you asked for before play with no search.",
    "The Pakman screen and my voice give you just the answer: no tool names, file paths, links or code.",
    "Pull up real photos: say \"pull up a photo of ...\" and it shows one on the screen.",
    "I ignore background noise and half-heard scraps instead of acting on them, and I never run computer commands, write, delete or "
    "move things unless you actually asked for that.",
    "I recommend a smarter brain for your graphics card (Qwen 3.5, what OpenJarvis uses) and answer without slow 'thinking'.",
    "The morning briefing is short and plain: weather, your day, reminders - no security jargon or self-study notes.",
    "Weather for your city with umbrella and jacket tips; \"good night\" gives you tomorrow.",
    "AI phone calls to businesses (Phone page), pictures from a description, the glowing memory map, the particle-sphere look.",
    "Spotify on Windows plays what you ask and checks it really started; \"stop the music\" never starts music.",
]


def summary(app=None) -> str:
    lines = [f"I'm Pakman v{__version__}. Recent changes to me:"] + [f"- {c}" for c in CHANGES[:6]]
    try:
        learned = app.db.one("SELECT COUNT(*) n FROM memories WHERE kind='lesson' AND superseded_by IS NULL")["n"] if app else 0
        if learned:
            lines.append(f"- I've also kept {learned} lessons from our conversations (things to do differently).")
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(lines)
