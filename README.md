# Voice Skill for OpenCode (Gemini Live)

Hands-free voice control for [OpenCode](https://opencode.ai): talk to your coding session using **Google Gemini Live** (native audio, realtime).

Instead of only transcribing speech, this skill connects your microphone and speakers to Gemini Live and can **trigger actions in the active OpenCode session** (tool calling) — so you can drive real work by voice.

**Website:** https://digitalcreationlab.eu  
**Download / support page:** https://payhip.com/b/gczCD (RO) · https://payhip.com/b/VrENy (EN)  
**Source:** https://github.com/digitalcreationlabeu/opencode-voice-skill

> **Status:** active development. It may still have occasional bugs. Issues are fixed as they come up, and because the files are local, advanced users can also tweak or fix things themselves.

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

## How it works (short)

`bridge.py` starts the voice loop → `gemini_live.py` handles realtime audio with Gemini Live → `voice_tools.py` / `occlient.py` expose actions that can control the active OpenCode session.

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

## Demo / updates

- YouTube: https://www.youtube.com/@digitalcreationlabeu
- Site: https://digitalcreationlab.eu

## License

See [LICENSE](./LICENSE).
