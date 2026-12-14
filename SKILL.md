---
name: voice
description: "Gemini Live voice talk for OpenCode CLI/Desktop workflows: realtime native audio STT+TTS with tool calling. Activates with F3 (talk start/stop), F4 mute. Automatically finds/saves Gemini API key from local config/env (OpenCode/Claude/Codex/Gemini) or asks once and stores it locally."
---

# Voice Talk (OpenCode CLI) — Gemini Live

Realtime voice bridge for OpenCode:
- Gemini Live WebSocket realtime (`gemini-2.5-flash-native-audio-latest`)
- Mic in: PCM16 16kHz
- Audio out: PCM 24kHz
- Tool calling: Gemini can call OpenCode tools (list/read/send/wait/interrupt etc.)

## Quick start

```powershell
cd C:\Users\user\.claude\skills\voice
python bridge.py talk
```

First run:
- checks local `config.json` for a Gemini API key
- checks env vars (`GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_GENERATIVE_AI_API_KEY`)
- checks common local configs (Gemini/OpenCode/Claude/Codex) for an existing Gemini key
- if no valid key is found, asks once, validates it, saves it locally in `config.json`

## Hotkeys

- `F3` = START/STOP talk (connect/disconnect Gemini Live)
- `F4` = MUTE/UNMUTE microphone
- `Ctrl+C` = exit

## Other commands

```powershell
python C:\Users\user\.claude\skills\voice\bridge.py status
python C:\Users\user\.claude\skills\voice\bridge.py activate-ptt
python C:\Users\user\.claude\skills\voice\bridge.py listen --mode ptt
python C:\Users\user\.claude\skills\voice\bridge.py listen --mode vad
python C:\Users\user\.claude\skills\voice\bridge.py ask "your text"
```

## Config / API key

- Local config: `config.json` (same folder as `bridge.py`)
- Keys are stored locally in:
  - `stt.gemini.api_key`
  - `tts.gemini_api_key`
- The script never prints the full key (masked only).
- No personal key is included in this package.

## Requirements

- Windows + Python 3.10+ recommended
- Microphone + speakers
- OpenCode running locally for tool/session actions (`opencode serve` / desktop)
- Gemini API key (free tier works for testing)

Install deps:

```powershell
python -m pip install --upgrade sounddevice webrtcvad-wheels edge-tts faster-whisper piper-tts keyboard websockets
```

## Files

- `bridge.py` - main entrypoint (talk / listen / activate-ptt / status)
- `gemini_live.py` - Gemini Live realtime transport
- `voice_spec.py` - model + instructions + tool declarations
- `voice_tools.py` - OpenCode tool execution
- `occlient.py` - OpenCode local API client
- `stt.py` / `tts.py` / `textfix.py` - STT/TTS/fix helpers
- `config.json` - local config (no key included)
