# Voice Skill (OpenCode / Claude Code / Codex) — Gemini Live

Skill gratuit de voce pentru a vorbi cu agentul tău de coding (microfon + răspuns vocal).

Pachetul include:
- **mod Gemini Live talk** (realtime, F3 start/stop, F4 mute)
- **mod PTT/VAD listen** (push-to-talk sau detecție voce)
- integrare cu uneltele locale OpenCode (send/read/list/wait/interrupt session)

## Ce face

- Conectează microfonul la Gemini Live audio.
- Redă răspunsurile audio Gemini.
- Poate apela unelte OpenCode locale, ca să controlezi sesiunea de coding prin voce.
- Găsește automat cheia Gemini API din config-uri/env locale sau o cere o singură dată și o salvează local.

## Important (confidențialitate / cheie API)

- **Nu este inclusă nicio cheie API personală.**
- La prima rulare, scriptul verifică dacă există deja o cheie Gemini în:
  - `config.json` local (din acest folder)
  - variabile de mediu: `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_GENERATIVE_AI_API_KEY`
  - fișiere locale comune de configurare (dacă există): Gemini CLI (`~/.gemini/...`), OpenCode (`~/.config/opencode/...`), Claude (`~/.claude*`), Codex (`~/.codex/...`)
- Dacă nu găsește o cheie validă, îți cere să lipești cheia Gemini API.
- Cheia este validată, apoi salvată **local** în `config.json`:
  - `stt.gemini.api_key`
  - `tts.gemini_api_key`
- Cheia este mascată în output/loguri (nu este afișată complet).

## Cerințe

- Windows 10/11 (recomandat)
- Python 3.10+ instalat (`python` în PATH)
- Microfon + boxe/căști funcționale
- OpenCode instalat/rulat local pentru acțiuni pe sesiune
- O cheie Gemini API (Google AI Studio)

## Instalare (pas cu pas)

1. **Dezarhivează** pachetul într-un folder, de exemplu:
   `C:\tools\voice`
2. Deschide **PowerShell** în acel folder.
3. (Recomandat) rulează setup:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   Instalează dependențele Python și încearcă să descarce modele locale opționale.
4. Instalare manuală (alternativă):
   ```powershell
   python -m pip install --upgrade sounddevice webrtcvad-wheels edge-tts faster-whisper piper-tts keyboard websockets
   ```

## Utilizare (Gemini Live talk)

1. Pornește OpenCode (Desktop sau `opencode serve`) dacă vrei control vocal pe sesiunea OpenCode.
2. În folderul skill-ului rulează:
   ```powershell
   python bridge.py talk
   ```
3. Dacă este nevoie, lipește cheia Gemini API când ți se cere (o singură dată).
4. Taste:
   - `F3` = START/STOP talk
   - `F4` = MUTE/UNMUTE microfon
   - `Ctrl+C` = ieșire

## Utilizare (PTT / listen)

```powershell
python bridge.py activate-ptt
```
sau
```powershell
python bridge.py listen --mode ptt
```

## Comenzi utile

```powershell
python bridge.py status
python bridge.py ask "raspunde scurt"
python bridge.py transcribe cale\fisier.wav
```

## Config

Editează `config.json` dacă e nevoie:
- `opencode.session_id`: `"latest"` (recomandat) sau un ID de sesiune
- `opencode.directory`: folderul proiectului (opțional)
- `bridge.input_device`: index microfon (opțional)
- `stt.language` / `tts.lang`: setări limbă

## Depanare

- **Nu găsește cheia / cheie invalidă**: rulează `python bridge.py talk` și lipește o cheie Gemini validă.
- **Nu se aude microfonul/audio**: verifică setările Windows de input/output și închide aplicațiile care folosesc microfonul.
- **F3 nu pornește**: verifică `logs\voice.log`.
- **Acțiunile OpenCode eșuează**: verifică dacă OpenCode rulează local.
- **Lipsesc dependențe**: rulează din nou `setup.ps1` sau comanda pip.

## Fișiere

- `bridge.py` (principal)
- `gemini_live.py` (Gemini Live realtime)
- `voice_tools.py` (unelte OpenCode)
- `config.json` (config local, fără cheie)
- `setup.ps1` (instalare/ajutor)

## Notă

Folosește propria cheie Gemini API și respectă termenii serviciilor Google/OpenCode/Claude/Codex pe care le conectezi.
