# Voice Bridge — comandă vocală către OpenCode

Status: **implementat, măsurat, instalat ca skill**.
Scop: **dai comenzi vocale, OpenCode le execută** cu uneltele lui (shell, fișiere, git) și îți raportează vorbit
rezultatul. Nu e partener de discuție — e un canal de comandă către agent.
Cost: 0 (free-tier Gemini + edge-tts), funcționează și offline (faster-whisper + Piper).

---

## 1. Cerințe → soluție

| Cerință | Cum e îndeplinită | Dovadă |
|---|---|---|
| „Dau comenzi, nu discut” | textul transcris intră ca prompt în sesiunea OpenCode; agentul cheamă uneltele și raportează. Permisiunile primesc răspuns automat (`opencode.auto_approve`) | `bench/e2e.py`: comandă vorbită → fișier creat prin uneltele `write`/`shell` |
| „Înțeles aproape perfect” | 3 straturi: prompt/hotwords la STT + lexic de termeni + corecție deterministă/fuzzy post-ASR | **6–9% WER** (Gemini Flash Lite), **0% WER** pe turul TTS→STT |
| Orice model OpenCode | bridge-ul trimite text; modelul e cel al sesiunii (`config.json → opencode.model`) | `bridge.py selftest` → răspuns de la `opencode/big-pickle` |
| Zero cost | Gemini free-tier (AI Studio key), `edge-tts`, local faster-whisper + Piper | toate apelurile de mai sus |
| „Ca Gemini Live nativ” | pipeline-ul dă 6,2% WER la ~2 s. Varianta audio-to-audio nativă există în OpenCode, dar **modelele live nu sunt expuse cheii actuale** (vezi §7) | `probe_live_tts.py`: listă live goală în v1alpha și v1beta |

---

## 2. Arhitectură

```
microfon 16 kHz
   │  PTT (Enter start/stop)  |  VAD (webrtcvad, 800 ms tăcere)
   ▼
STT chain (auto):  gemini-3.5-flash-lite   ← 1,4–4 s, 6,2% WER   (cheie AI Studio, free tier)
                   ├─ omniroute /v1/audio/transcriptions (când e sănătos, 7,4% WER)
                   └─ faster-whisper base int8 local (offline, 30% WER, lent)
   ▼
textfix:  „stream control punct py” → stream_ctl.py, „voice underscore test” → voice_test,
          „open code” → opencode, fuzzy ≥0.84 pe termeni cunoscuți
   ▼
OpenCode v2 API:  sesiune persistentă „voice-live” → POST /prompt → SSE `session.text.delta`
                  + auto-approve pentru cererile de permisiune (shell/write)
   ▼
Speaker:  propoziție cu propoziție → edge-tts (ro-RO-EmilNeural) → ffplay
          ├─ fără rețea → Piper ro_RO-mihai (offline, neural)
          └─ ultimă variantă → SAPI (fără voce RO pe acest PC: doar en-US → nu se folosește implicit)
```

Module:
- `occlient.py` — client HTTP fără dependențe: descoperă serviciul din `~/.local/state/opencode/service.json`,
  sesiuni, prompt, SSE (query `?types=a&types=b`), așteptare idle, auto-approve permisiuni.
- `stt.py` — lanț STT: `gemini` / `omniroute` / `local`, normalizare audio cu ffmpeg, ordine din `config.stt.order`.
- `textfix.py` — lexic + corecție; generează `initial_prompt` și hotwords pentru Whisper.
- `tts.py` — edge-tts → Piper → Gemini TTS → SAPI, filtru „speakable” (scoate cod/markdown, 6 propoziții max).
- `bridge.py` — CLI `status|listen|ask|transcribe|selftest`, PTT/VAD, streaming pe propoziții.
- `bench/` — `make_dataset.py` (set RO de test), `bench_stt.py`, `bench_cloud.py`, `tts_roundtrip.py`, `e2e.py`.

---

## 3. Rezultate măsurate (acest PC: A8-8650B, 2C/4T, 22,9 GB)

Set de test: 8 propoziții tehnice RO (`bench/data`, voce `ro-RO-EmilNeural`, 16 kHz), WER normalizat
(diacritice și punctuație ignorate).

### STT

| Engine | Model | WER mediu | Timp / propoziție (4,5 s audio) | Observații |
|---|---|---|---|---|
| **gemini** (implicit) | `gemini-3.5-flash-lite` | **6,2–8,6%** (2 rulări) | 1,4–5,1 s (tipic ~2,7 s) | free tier AI Studio; `maxOutputTokens=2048`, altfel tăia fraza |
| gemini | `gemini-3.5-flash` | ~6% | ~3,0 s | mai lent, fără câștig |
| gemini | `gemini-3.5-transcribe` | ~8% | ~10 s | model dedicat, dar prea lent pentru live |
| omniroute | `gemini/gemini-3.5-transcribe-live` | 7,4% | 2,2–2,6 s | a funcționat; acum 429 (cheia lor Gemini e invalidă) |
| local | `faster-whisper base` int8 | 30,5% | 3,4–8,5 s | offline, fără hotwords nu ține termenii tehnici |
| local | `faster-whisper small` int8 | 22,0% | 13–18 s | prea lent pentru conversație |
| local | `faster-whisper tiny` int8 | 43,9% | 1,8–2,5 s | rapid, dar inutilizabil pe RO |

### TTS (round-trip: sintetizez → transcriu → WER față de textul sursă)

| Engine | WER round-trip | Timp sinteză | Rețea | Rol |
|---|---|---|---|---|
| **edge-tts** `ro-RO-EmilNeural` | **0,0%** | 2,3 s | da | implicit |
| **Piper** `ro_RO-mihai-medium` | 5,6% | 4,7 s (offline, CPU) | nu | fallback offline |
| Gemini `gemini-3.8-flash-tts` | 11,1% | 6,0 s | da | opțional (`--engine gemini`) |
| Windows SAPI | 72,2% | 0,8 s | nu | ultimă variantă; nu are voce RO pe acest PC |

### End-to-end (`bench/e2e.py`)

Comandă rostită: „Creează fișierul voice_test punct txt în folderul voice cu textul salut din bridge.”
→ STT 3,98 s (gemini) → textfix → agent → **fișier creat** prin uneltele `write`/`shell`, tur agent 2,4 s.
`E2E_OK`.

---

## 4. Buget de latență (real)

| Etapă | Real |
|---|---|
| captură + oprire VAD | 0,8 s |
| STT Gemini Flash Lite | 1,4–5 s (tipic 2,7 s) |
| primul token OpenCode | 1,2–2,5 s (model `opencode/big-pickle`, local) |
| execuție unelte + răspuns final | +0,5–2 s |
| TTS prima propoziție | 0,8–1,7 s |
| **total tur vocal** | **~5–7 s** |

Comparație: Gemini Live nativ ≈ 0,3–1 s, dar nu are unelte și (pe această cheie) nu e disponibil.

---

## 5. Utilizare

```powershell
cd C:\Users\user\voice
python bridge.py status                 # diagnostic: server opencode, STT, TTS, microfoane
python bridge.py listen                 # PTT: Enter start / Enter stop / Ctrl+C
python bridge.py listen --mode vad      # hands-free
python bridge.py ask "ruleaza testele"  # fără microfon (text direct)
python bridge.py transcribe rec.wav --engine gemini|omniroute|local
python bridge.py selftest               # STT→textfix→OpenCode→TTS, cu raport JSON
python bench\e2e.py                     # dovada: comandă vorbită → unelte → fișier creat
```

Setări utile în `config.json`:
- `stt.order` — ordinea motoarelor (`["gemini","local"]`); adaugă `"omniroute"` când OmniRoute e sănătos.
- `stt.gemini.api_key` / `stt.gemini.model` — cheia AI Studio și modelul de transcriere.
- `opencode.model` — modelul agentului (`{"id":"big-pickle","providerID":"opencode"}` sau orice altul).
- `opencode.auto_approve` — `once` (implicit) / `always` / `reject` / `null` (cerere manuală).
- `tts.voice`, `tts.rate`, `tts.max_sentences`, `tts.piper_model`.

---

## 6. Instalare

```powershell
cd C:\Users\user\voice
powershell -ExecutionPolicy Bypass -File setup.ps1     # dependențe + modele + skill
```
`setup.ps1` instalează `sounddevice`, `webrtcvad-wheels`, `edge-tts`, `faster-whisper`, `piper-tts`, descarcă
`faster-whisper small` și vocea Piper `ro_RO-mihai-medium`, apoi copiază skill-ul în
`~/.config/opencode/skills/voice` și `~/.claude/skills/voice`.

---

## 7. Varianta nativă „Gemini Live” — stare reală

- OpenCode expune `/api/experimental/voice/models` (`gemini-4-live`, `gemini-3.8-live`, `gpt-realtime-2.1`, …),
  dar toate cu `available:false`: nu există provider audio configurat.
- Cheia AI Studio actuală **nu are acces la modelele live**: `GET /v1alpha|v1beta/models` întoarce listă goală
  pentru `*live*` (doar TTS standard e disponibil).
- Consecință: calea audio-to-audio (≈300 ms, fără unelte) rămâne documentată, nu implicită.
  Pipeline-ul de față dă calitate apropiată la comprehensie (6,2% WER) și **poate executa comenzi**.

---

## 8. Criterii de acceptanță

- [x] `bridge.py status` vede serverul OpenCode, motoarele STT, vocile TTS, microfoanele.
- [x] STT funcțional pe 3 backend-uri, comutabile din configurație.
- [x] WER ≤ 10% pe setul propriu RO (6,2–8,6% cu Gemini Flash Lite).
- [x] `textfix` normalizează dictarea de cod (`stream control punct py` → `stream_ctl.py`).
- [x] Tur complet OpenCode prin API v2, sesiune persistentă, streaming SSE, auto-approve.
- [x] Comandă vorbită executată de agent (fișier creat), dovadă în `bench/e2e.py`.
- [x] TTS inteligibil: 0% WER round-trip (edge-tts), 5,6% offline (Piper).

---

## 9. Riscuri și limitări

- Free-tier-urile se pot rate-limita → lanțul `auto` cade pe faster-whisper local (30% WER, lent) sau OmniRoute.
- Modelul local `small` e prea lent pe 2 nuclee; `base` e compromisul offline.
- SAPI nu are voce RO pe acest PC → nu se folosește decât dacă apare o voce RO instalată în Windows.
- Piper e mai lent decât edge-tts (CPU) — folosit doar fără rețea.
- Numele de fișiere dictate cu `_` sunt citite „underscore” de TTS; `textfix` le reconectează, dar dictează
  mai clar cu „punct py”, „linie jos”.
- Prompt injection vocal: comenzile vocale nu au privilegii speciale; regulile agentului rămân valide.

---

## 10. Roadmap

1. Barge-in (oprește TTS când utilizatorul vorbește).
2. Wake-word local (`openWakeWord`) în loc de PTT.
3. Streaming STT pe bucăți (reducere ~1 s din latență).
4. Confirmare vocală înainte de comenzi destructive.
5. Varianta C completă, dacă apare acces la modelele live + punte către unelte.
