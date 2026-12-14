# Voice Skill (OpenCode / Claude Code / Codex) — Gemini Live

Free voice skill for talking to your coding agent with microphone + spoken replies.

This package includes:
- **Gemini Live talk mode** (realtime, F3 start/stop, F4 mute)
- **PTT/VAD listen mode** (push-to-talk or voice activity)
- Local OpenCode tool integration (send/read/list/wait/interrupt session)

## What it does

- Connects your microphone to Gemini Live audio.
- Plays Gemini audio responses.
- Can call local OpenCode tools so you can control your coding session by voice.
- Automatically finds a Gemini API key from local configs/env, or asks you once and saves it locally.

## Important (privacy / key)

- **No personal API key is included.**
- On first run, the script checks for an existing Gemini key in:
  - local `config.json` (this folder)
  - environment variables: `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_GENERATIVE_AI_API_KEY`
  - common local config files (if present): Gemini CLI (`~/.gemini/...`), OpenCode (`~/.config/opencode/...`), Claude (`~/.claude*`), Codex (`~/.codex/...`)
- If no valid key is found, it asks you to paste your Gemini API key.
- The key is validated, then saved **locally** in `config.json`:
  - `stt.gemini.api_key`
  - `tts.gemini_api_key`
- The key is masked in logs/output (not printed in full).

## Requirements

- Windows 10/11 (recommended)
- Python 3.10+ installed (`python` in PATH)
- Working microphone and speakers/headphones
- OpenCode installed/running locally for session tool actions
- A Gemini API key (Google AI Studio)

## Install (step by step)

1. **Unzip** the package to a folder, for example:
   `C:\tools\voice`
2. Open **PowerShell** in that folder.
3. (Recommended) run setup:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   This installs Python dependencies and tries to download optional local models.
4. If you prefer manual install:
   ```powershell
   python -m pip install --upgrade sounddevice webrtcvad-wheels edge-tts faster-whisper piper-tts keyboard websockets
   ```

## Use (Gemini Live talk)

1. Start OpenCode (Desktop or `opencode serve`) if you want voice to control OpenCode sessions.
2. In the skill folder run:
   ```powershell
   python bridge.py talk
   ```
3. If needed, paste your Gemini API key when prompted (only once).
4. Controls:
   - `F3` = START/STOP talk
   - `F4` = MUTE/UNMUTE microphone
   - `Ctrl+C` = exit

## Use (PTT / listen mode)

```powershell
python bridge.py activate-ptt
```
or
```powershell
python bridge.py listen --mode ptt
```

## Useful commands

```powershell
python bridge.py status
python bridge.py ask "reply with one short sentence"
python bridge.py transcribe path\to\file.wav
```

## Config

Edit `config.json` if needed:
- `opencode.session_id`: `"latest"` (recommended) or a specific session id
- `opencode.directory`: project directory (optional)
- `bridge.input_device`: microphone device index (optional)
- `stt.language` / `tts.lang`: language settings

## Troubleshooting

- **No key found / invalid key**: run `python bridge.py talk` and paste a valid Gemini API key.
- **No mic/audio device**: check Windows sound input/output and close apps using the mic.
- **F3 does nothing**: run terminal as normal user, check `logs\voice.log`.
- **OpenCode tool actions fail**: make sure OpenCode is running locally.
- **Dependencies missing**: rerun `setup.ps1` or the pip install command.

## Files

- `bridge.py` (main)
- `gemini_live.py` (Gemini Live realtime)
- `voice_tools.py` (OpenCode tools)
- `config.json` (local config, no key included)
- `setup.ps1` (installer/helper)

## License / note

Use your own Gemini API key and follow Google/OpenCode/Claude/Codex terms for the services you connect.
