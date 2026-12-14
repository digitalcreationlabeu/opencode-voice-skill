# Voice Skill for OpenCode (Gemini Live)

A voice skill for [OpenCode](https://opencode.ai) that lets you control your coding session by voice using **Google Gemini Live** (native audio).

> **Status:** active development. The skill may still have occasional bugs. Issues are fixed as they come up, and because the files are local, advanced users can also tweak or fix things themselves.

## What it does

- **Push-to-talk / live voice control** for OpenCode from your terminal.
- Uses **Gemini Live native audio** (microphone in, spoken responses out).
- Can **send commands to the active OpenCode session** (tool calling) instead of just chatting.
- Supports Romanian and English voice interaction (reply follows the user's spoken language).
- Includes local helper scripts for Windows (`.cmd` / `.vbs` / PowerShell setup).

## Hotkeys

- **F3** — start/stop Gemini Live talk
- **F4** — mute/unmute microphone
- **Ctrl+C** — exit

## Requirements

- Windows + Python 3.10+ (tested with local Python install)
- OpenCode running locally
- A Google Gemini API key (Gemini Live). You use **your own** key.
- Audio devices (microphone + speakers)

Python packages (see `setup.ps1`): `websockets`, `sounddevice`, `numpy`, `keyboard` (and project deps used by the skill).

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
   ```
5. Start:
   ```bat
   python bridge.py talk
   ```

## Configuration

- `config.example.json` — safe template (no secrets)
- `config.json` — your local config (**do not commit this**)

Important fields:
- `stt.gemini.api_key` / `tts.gemini_api_key` / `gemini_live` settings (depending on your setup)
- `opencode.session_id` — use `"latest"` to target the latest session
- `opencode.model` — leave empty to avoid forcing a model

## Files

- `bridge.py` — main entry point
- `gemini_live.py` — Gemini Live realtime audio + tool-call handling
- `voice_tools.py` — OpenCode/tool actions exposed to voice
- `occlient.py` — OpenCode API client
- `voice_spec.py` — model instructions and tool declarations
- `SKILL.md` — skill instructions/metadata

## Notes / safety

- No API key is included.
- `config.json` is gitignored; keep your keys local.
- This project can control an OpenCode session by sending commands/messages — review behavior before using on sensitive projects.

## License

Choose a license before publishing (MIT is a common default). If you want, add a `LICENSE` file.
