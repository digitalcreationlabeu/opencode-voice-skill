# Voice Skill for OpenCode (Gemini Live)

Hands-free voice control for [OpenCode](https://opencode.ai): talk to your coding session using **Google Gemini Live** (native audio, realtime).

Instead of only transcribing speech, this skill connects your microphone and speakers to Gemini Live and can **trigger actions in the active OpenCode session** (tool calling) — so you can drive real work by voice.

**Website:** https://digitalcreationlab.eu  
**Download / info:** https://digitalcreationlab.eu  
**Source:** https://github.com/digitalcreationlabeu/opencode-voice-skill

> **Status:** active development. It may still have occasional bugs. Issues are fixed as they come up, and because the files are local, advanced users can also tweak or fix things themselves.

## Why

Typing every prompt breaks flow. This skill lets you keep your hands on the keyboard/mouse (or away from them) and still drive OpenCode by voice.

## Quick demo flow

1. Start OpenCode.
2. Press **F3** to talk.
3. Say what you want done (e.g. “run tests”, “open the config”, “explain this error”).
4. Press **F4** to mute when needed.


## What it does


- **Realtime voice control** for an OpenCode terminal session (push-to-talk / live talk).
- **Gemini Live native audio**: microphone in, spoken responses out.
- **Tool calling into OpenCode**: can send commands/messages to the active OpenCode session (not just chat).
- **Bilingual**: Romanian and English (replies follow the spoken language).
- **Local Windows scripts** included (`.cmd` / `.vbs` / PowerShell setup).


## Hotkeys


- **F3** — start/stop Gemini Live talk
- **F4** — mute/unmute microphone
- **Ctrl+C** — exit


## Requirements


- Windows + Python 3.10+
- [OpenCode](https://opencode.ai) running locally
- A Google Gemini API key (Gemini Live) — **you use your own key**
- Microphone + speakers


Python packages (see `setup.ps1`): `websockets`, `sounddevice`, `numpy`, `keyboard` (plus project deps used by the skill).


## Quick setup (Windows)


1. Clone/download this repo.
2. Copy config:
   ```bat
   copy config.example.json config.json
   ```
3. Edit `config.json` and set your Gemini API key (and audio/model settings if needed).
4. Install dependencies:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1

## Notes / limitations

- Uses your own Gemini API key (Gemini Live). Free tier usage depends on Google's limits.
- Realtime voice depends on your mic/audio setup and network latency.
- Voice is assistive: confirm before destructive actions; use **F4** to mute quickly.

## Support the project

This is a free community tool. If it helps you, a GitHub star helps others discover it:
https://github.com/digitalcreationlabeu/opencode-voice-skill
