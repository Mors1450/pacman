---
name: voice-development
description: Use when touching mic, STT, TTS, wake word, barge-in or audio devices.
---

Pipeline: mic -> VAD/AEC -> Vosk -> intent -> orchestrator -> Piper/SAPI -> speaker. Interruption must cut TTS and drop queued speech at once.
Logic is unit-testable here; real hardware is not. Never claim voice works from Linux tests. Ship diagnostics changes first (`mic.autoconfig`, `Find my microphone`, `Copy diagnostics`), ask the user for the bundle, then tune.
Helper process: `Pakman.exe --pm-helper record|play|probe|devices|tone|scan`. Keep stages separable like Home Assistant's Wyoming services.
