#!/usr/bin/env python
"""voice bridge - talk to OpenCode with your voice, get a spoken answer.

Pipeline:  mic -> VAD/PTT -> STT (OmniRoute free cloud or local faster-whisper)
           -> lexicon repair -> OpenCode session -> streamed reply -> TTS

Commands:
  python bridge.py status
  python bridge.py listen [--mode ptt|vad]
  python bridge.py ask "text liber"
  python bridge.py transcribe file.wav
  python bridge.py selftest
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import wave

# Make stdout/stderr resilient on Windows consoles with legacy code pages.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import occlient  # noqa: E402
import stt  # noqa: E402
import textfix  # noqa: E402
import tts  # noqa: E402

CFG_PATH = os.path.join(HERE, "config.json")
LOG_DIR = os.path.join(HERE, "logs")


# --------------------------------------------------------------------------- cfg
def load_cfg(path: str = CFG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_cfg(cfg: dict, path: str = CFG_PATH) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


TRANSCRIPT_PATH = os.path.join(LOG_DIR, "live_transcript.txt")


def log(msg: str) -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(LOG_DIR, "voice.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def log_transcript(role: str, text: str) -> None:
    """Write a clean transcript line (shown in this window / tailed live)."""
    os.makedirs(LOG_DIR, exist_ok=True)
    line = f"[{time.strftime('%H:%M:%S')}] {role}: {text}"
    print(line, flush=True)
    with open(TRANSCRIPT_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ------------------------------------------------------------------------ speak
class Speaker:
    """Serialized, interruptible TTS worker (one short sentence at a time)."""

    def __init__(self, cfg: dict, play_audio: bool = True):
        self.cfg, self.play_audio = cfg, play_audio
        self.q: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.stopped = False

    def push(self, text: str) -> None:
        if text.strip():
            self.q.put(text.strip())

    def _run(self) -> None:
        while True:
            item = self.q.get()
            if item is None:
                self.q.task_done()
                return
            try:
                out = tts.say(item, self.cfg, play_audio=self.play_audio)
                OWN_SPOKEN.append(item)
                log(f"TTS vorbit [{out.get('engine')}]: {item[:80]}")
                print("\nSPUN:\n" + item + "\n", flush=True)
            except Exception as e:  # noqa: BLE001
                log(f"TTS error: {e}")
            finally:
                self.q.task_done()

    def wait(self) -> None:
        self.q.join()

    def close(self) -> None:
        self.q.put(None)


# ignorate în live-ul VAD: fillere și zgomot scurt, ca să nu declanșăm comenzi pe nimic
FILLERS = {"ok", "okay", "mhm", "a", "e", "eh", "hm", "da", "nu", "pa", "stai", "ascult", "salut",
           "mersi", "mulțumesc", "multumesc", "bye", "hopa", "hop", "mh", "aha"}


def _is_filler(text: str) -> bool:
    t = text.strip().lower().strip(".,!?;:… ")
    if not t:
        return True
    words = [w.strip(".,!?;:… ") for w in t.split()]
    return len(t) < 3 or (len(words) == 1 and words[0] in FILLERS)


def _norm_words(s: str) -> set:
    import re as _re
    s = _re.sub(r"[^\w\s]", " ", s.lower())
    return {w for w in s.split() if len(w) > 2}


OWN_SPOKEN: list[str] = []


def _echoes(text: str, threshold: float = 0.5) -> bool:
    """Skip what the agent itself just said (speaker -> mic echo)."""
    tw = _norm_words(text)
    if not tw:
        return True
    for own in OWN_SPOKEN[-4:]:
        ow = _norm_words(own)
        if not ow:
            continue
        if len(tw & ow) / len(tw) >= threshold or len(tw & ow) / max(1, len(ow)) >= threshold:
            return True
    return False


def _drain_mic(rate: int = 16000, seconds: float = 0.4, device=None) -> None:
    try:
        import sounddevice as sd
        with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                               blocksize=int(rate * seconds), device=device):
            pass
    except Exception:
        pass


def split_sentences(buf: str):
    """Yield (complete_sentences, rest) using punctuation and size heuristics."""
    parts = re.split(r"(?<=[.!?])\s+", buf)
    done = parts[:-1]
    return done, parts[-1]


# -------------------------------------------------------------------------- mic
def _wav_write(frames: list[bytes], path: str, rate: int = 16000) -> str:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(frames))
    return path


class _GlobalHotkey:
    """Global hotkey (works even when another app/browser has focus).

    Uses the `keyboard` package (low-level OS hook, no admin needed on Windows).
    Falls back to reading the key from this console if the global hook can't install.
    """

    def __init__(self, key: str = "left ctrl"):
        self.key = key
        self._event = threading.Event()
        self._hook = None
        self._hooked = False
        self._armed = False

    def start(self) -> bool:
        try:
            import keyboard
            self._hook = keyboard.on_press_key(self.key, self._cb, suppress=False)
            self._hooked = True
        except Exception as e:  # noqa: BLE001
            log(f"global hotkey indisponibil ({e}); folosesc tasta din consola ({self.key})")
            self._hooked = False
        return self._hooked

    def _cb(self, _event) -> None:
        # only react while armed inside wait_press; ignore keypresses during
        # recording/turn/TTS and debounce auto-repeat so they can't re-trigger
        if self._armed and not self._event.is_set():
            self._event.set()

    def wait_press(self, timeout: float | None = None) -> bool:
        if self._hooked:
            self._event.clear()
            self._armed = True
            try:
                return self._event.wait(timeout)
            finally:
                self._armed = False
                self._event.clear()
        # console fallback: read until key press (LEFT CTRL)
        try:
            import msvcrt
            deadline = None if timeout is None else time.time() + timeout
            while True:
                if msvcrt.kbhit():
                    ch = msvcrt.getch()
                    if ch in (b"\x00", b"\xe0"):  # extended key: read scan code
                        scan = msvcrt.getch()
                        if scan == b"\x1d":       # LEFT CTRL scan code
                            return True
                    elif ch == b" ":
                        return True
                if deadline is not None and time.time() > deadline:
                    return False
                time.sleep(0.01)
        except Exception:  # noqa: BLE001
            # last resort: line input
            input()
            return True

    def close(self) -> None:
        if self._hook is not None:
            try:
                import keyboard
                keyboard.unhook(self._hook)
            except Exception:  # noqa: BLE001
                pass
        self._hook = None
        self._hooked = False


def record_ptt(cfg: dict, prompt_msg: str | None = None) -> str | None:
    import sounddevice as sd
    rate = int(cfg["stt"].get("sample_rate", 16000))
    max_s = float(cfg["bridge"].get("max_record_seconds", 30))
    frames: list[bytes] = []
    stop = threading.Event()

    def cb(indata, _frames, _time, status):
        if status:
            pass
        frames.append(bytes(indata))

    ptt_key = str(cfg.get("bridge", {}).get("ptt_key", "right alt"))
    if prompt_msg is None:
        prompt_msg = f"{ptt_key} = start / stop"
    hotkey = _GlobalHotkey(key=ptt_key)
    hotkey.start()
    try:
        print(prompt_msg + "  >>> ", flush=True)
        hotkey.wait_press()                       # key press #1 -> start (global)
        log("recording...")
        with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", callback=cb,
                               blocksize=int(rate * 0.05), device=cfg["bridge"].get("input_device")):
            print(f"... vorbeste, apasa {ptt_key} ca sa opresti  >>> ", flush=True)
            hotkey.wait_press()                   # key press #2 -> stop (global)
            stop.set()
    finally:
        hotkey.close()
    if len(frames) * 0.05 > max_s:
        frames = frames[: int(max_s / 0.05)]
    # energy gate: drop non-speech (silence/noise) so STT can't hallucinate on it
    import array
    samples = array.array("h", b"".join(frames))
    rms = (sum(x * x for x in samples) / max(1, len(samples))) ** 0.5 if samples else 0.0
    energy_threshold = float(cfg.get("bridge", {}).get("vad", {}).get("energy_threshold", 120))
    dur = len(frames) * 0.05
    log(f"recorded {dur:.1f}s rms={rms:.1f} -> ...")
    if dur < 0.3 or rms < energy_threshold:
        log(f"fara vorbire (rms={rms:.1f} < {energy_threshold}) - ignorat")
        return None
    path = _wav_write(frames, tempfile.mktemp(suffix=".wav"), rate)
    log(f"recorded {dur:.1f}s rms={rms:.1f} -> {path}")
    return path


def record_vad(cfg: dict, timeout_s: float = 120.0) -> str | None:
    """Utterance segmentation with WebRTC VAD (fallback: energy gate)."""
    import sounddevice as sd

    vcfg = cfg["bridge"]["vad"]
    rate = int(cfg["stt"].get("sample_rate", 16000))
    block_ms = 30
    frame_len = int(rate * block_ms / 1000)
    silence_frames = int(vcfg.get("silence_ms", 800) / block_ms)
    min_speech = int(vcfg.get("min_speech_ms", 300) / block_ms)
    max_frames = int(vcfg.get("max_utterance_seconds", 25) * 1000 / block_ms)

    try:
        import webrtcvad
        vad = webrtcvad.Vad(int(vcfg.get("aggressiveness", 1)))
        th = int(vcfg.get("energy_threshold", 120))

        def is_speech(b):
            import array
            a = array.array("h", b)
            rms = (sum(x * x for x in a) / max(1, len(a))) ** 0.5
            # require BOTH webrtcvad speech AND actual energy -> filters room noise
            return vad.is_speech(b, rate) and rms > th
    except Exception:
        th = int(vcfg.get("energy_threshold", 120))

        def is_speech(b):
            import array
            a = array.array("h", b)
            return (sum(abs(x) for x in a) / max(1, len(a))) > th

    frames: list[bytes] = []
    voiced = 0
    silent = 0
    started = False
    t0 = time.time()
    warmup_frames = int(vcfg.get("warmup_ms", 800) / block_ms)
    elapsed = 0
    log("VAD: astept comanda...")
    with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                           blocksize=frame_len, device=cfg["bridge"].get("input_device")) as stream:
        while time.time() - t0 < timeout_s:
            data, _ = stream.read(frame_len)
            b = bytes(data)
            elapsed += 1
            if elapsed <= warmup_frames:
                # discard frames right after a prompt/TTS or at stream start
                voiced = 0
                silent = 0
                continue
            sp = is_speech(b)
            if sp:
                voiced += 1
                silent = 0
            else:
                silent += 1
            if not started and voiced >= min_speech:
                started = True
                frames = frames[-min_speech:] if frames else []
                log("VAD: vorbire detectata")
            if started:
                frames.append(b)
                if silent >= silence_frames or len(frames) >= max_frames:
                    break
    if not started or len(frames) < min_speech * 2:
        return None
    return _wav_write(frames, tempfile.mktemp(suffix=".wav"), rate)


# ------------------------------------------------------------------------ turns
def run_turn(cfg: dict, text: str, speak: bool = True, new_session: bool = False) -> str:
    ocfg = cfg["opencode"]
    client = occlient.OpenCodeClient(
        os.path.expanduser(ocfg["state_file"]),
        timeout=float(ocfg.get("timeout_seconds", 300)))
    model = ocfg.get("model") or None
    configured_session = None if new_session else ocfg.get("session_id")
    sess = client.ensure_session(
        title=ocfg.get("session_title", "voice-live"),
        directory=ocfg.get("directory"),
        session_id=configured_session,
        model=model, agent=ocfg.get("agent"))
    # persist resolved session id, but keep "latest"/"current" sentinel
    if configured_session not in ("latest", "current"):
        cfg["opencode"]["session_id"] = sess["id"]
    # persist session id but never persist runtime-only mic override (--device)
    _missing = object()
    runtime_mic = cfg.get("bridge", {}).pop("input_device", _missing)
    try:
        save_cfg(cfg)
    finally:
        if runtime_mic is not _missing:
            cfg.setdefault("bridge", {})["input_device"] = runtime_mic
    log(f"session {sess['id']} title={sess.get('title')} model={sess.get('model')}")

    buf = ""
    t_first = [None]

    def on_delta(d: str) -> None:
        nonlocal buf
        if t_first[0] is None:
            t_first[0] = time.time()
        buf += d

    t0 = time.time()
    log(f"[OPENCODE] trimit in sesiunea {sess['id']}: {text[:120]}")
    final = client.ask(sess["id"], text, on_delta=on_delta,
                       timeout=float(ocfg.get("timeout_seconds", 300)),
                       auto_approve=ocfg.get("auto_approve", "once"))
    if speak:
        source = (final or buf).strip()
        if source:
            try:
                out = tts.say(source, cfg["tts"], play_audio=True)
                spoken = (out.get("spoken") or "").strip()
                if spoken:
                    OWN_SPOKEN.append(spoken)
                log(f"TTS vorbit [{out.get('engine')}]: {spoken[:80]}")
                print("\nSPUN:\n" + spoken + "\n", flush=True)
            except Exception as e:  # noqa: BLE001
                log(f"TTS error: {e}")
    log(f"[OPENCODE] raspuns gata in {time.time() - t0:.1f}s (first token "
        f"{'-' if not t_first[0] else round(t_first[0] - t0, 1)}s)")
    print("\n[AGENT]\n" + (final or "(gol)") + "\n")
    return final


# ----------------------------------------------------------------------- status
def status(cfg: dict) -> dict:
    rep: dict = {"opencode": {}, "stt": {}, "tts": {}}
    try:
        c = occlient.OpenCodeClient(os.path.expanduser(cfg["opencode"]["state_file"]))
        rep["opencode"] = {"url": c.url, "healthy": c.health(),
                           "default_model": c.default_model()}
    except Exception as e:  # noqa: BLE001
        rep["opencode"] = {"healthy": False, "error": str(e)}
    ocfg = cfg["stt"].get("omniroute", {})
    rep["stt"]["omniroute"] = {"url": ocfg.get("base_url"),
                               "up": stt.omniroute_available(ocfg)}
    rep["stt"]["local_model"] = cfg["stt"].get("model")
    rep["stt"]["engine"] = cfg["stt"].get("engine")
    rep["tts"]["engine"] = cfg["tts"].get("engine")
    rep["tts"]["voice"] = cfg["tts"].get("voice")
    rep["tts"]["sapi_voices"] = _sapi_voices()
    rep["devices"] = _input_devices()
    return rep


def _sapi_voices() -> list[str]:
    try:
        import subprocess
        ps = ("Add-Type -AssemblyName System.Speech;"
              "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()"
              "|%{$_.VoiceInfo.Name+'|'+$_.VoiceInfo.Culture}")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=20).stdout
        return [l.strip() for l in out.splitlines() if "|" in l]
    except Exception:
        return []


def _input_devices() -> list[str]:
    try:
        import sounddevice as sd
        return [f"{i}:{d['name']}" for i, d in enumerate(sd.query_devices())
                if d["max_input_channels"] > 0]
    except Exception:
        return []


# ---------------------------------------------------------------------- selftest
def selftest(cfg: dict, audio: str | None = None) -> dict:
    rep: dict = {}
    lex = textfix.load_lexicon()
    if not audio:
        data = os.path.join(HERE, "bench", "data", "s01.wav")
        if not os.path.exists(data):
            import subprocess
            subprocess.run([sys.executable, os.path.join(HERE, "bench", "make_dataset.py")],
                           check=True)
        audio = data
    ref = "Deschide fisierul stream control punct py si ruleaza status."
    rep["audio"] = audio

    for engine in cfg["stt"].get("order") or ["gemini", "omniroute", "local"]:
        try:
            t0 = time.time()
            r = stt.transcribe(audio, cfg["stt"], prompt=textfix.initial_prompt(lex),
                               engine=engine)
            r["wall_seconds"] = round(time.time() - t0, 2)
            r["fixed"] = textfix.fix(r["text"], lex)
            rep[f"stt_{engine}"] = r
        except Exception as e:  # noqa: BLE001
            rep[f"stt_{engine}"] = {"error": str(e)}

    fixed = next((rep[k]["fixed"] for k in ("stt_gemini", "stt_omniroute", "stt_local")
                  if rep.get(k, {}).get("fixed")), "")
    rep["repair_example"] = {"in": "stream control punct py", "out": textfix.fix("stream control punct py")}

    try:
        t0 = time.time()
        out = tts.say("Salut, sunt voice bridge, test audio.", cfg["tts"], play_audio=False)
        rep["tts"] = {"engine": out["engine"], "file": out["file"],
                      "seconds": round(time.time() - t0, 2)}
    except Exception as e:  # noqa: BLE001
        rep["tts"] = {"error": str(e)}

    try:
        t0 = time.time()
        final = run_turn(cfg, "Raspunde in maxim 10 cuvinte: ce esti?", speak=False, new_session=True)
        rep["opencode_turn"] = {"seconds": round(time.time() - t0, 1), "reply": final[:400]}
    except Exception as e:  # noqa: BLE001
        rep["opencode_turn"] = {"error": str(e)}

    rep["ok"] = all(("error" not in rep.get(k, {})) for k in
                    ("stt_gemini", "tts", "opencode_turn"))
    return rep


def _acquire_listen_lock():
    """One live listener per PC. OS releases the lock if the process exits."""
    import atexit
    import msvcrt
    path = os.path.join(LOG_DIR, "voice_listen.lock")
    os.makedirs(LOG_DIR, exist_ok=True)
    f = open(path, "a+", encoding="utf-8")
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()

    def release():
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        try:
            f.close()
        except OSError:
            pass

    atexit.register(release)
    return f


# -------------------------------------------------------------------------- main
def _mask_key(k: str) -> str:
    k = (k or "").strip()
    if len(k) <= 10:
        return "***"
    return f"{k[:6]}...{k[-4:]}"


def _discover_gemini_api_key() -> tuple[str, str]:
    """Return (key, source) from env/common config files, or ('',''). Never prints secrets."""
    import os, json as _json
    from pathlib import Path as _P

    def _add_candidate(val, source, out):
        if isinstance(val, str):
            v = val.strip().strip('"').strip("'")
            if v and len(v) >= 20 and v not in out:
                out.append((v, source))

    def _scan_json_obj(obj, source, out, depth=0):
        if depth > 6:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                lk = str(k).lower()
                if isinstance(v, str) and lk in ("gemini_api_key", "google_api_key", "geminiapikey", "googleapikey", "api_key", "apikey"):
                    # only accept api_key-like fields when context hints gemini/google
                    if lk in ("gemini_api_key", "google_api_key", "geminiapikey", "googleapikey") or "gemini" in source.lower() or "google" in source.lower():
                        _add_candidate(v, source, out)
                if isinstance(v, str) and ("generativelanguage.googleapis.com" in v or "aistudio" in v.lower()):
                    pass
                # provider blocks
                if lk in ("gemini", "google", "google-ai", "google_generative_ai", "generative-ai", "google-generative-ai") and isinstance(v, dict):
                    for kk, vv in v.items():
                        if str(kk).lower() in ("api_key", "apikey", "key", "token") and isinstance(vv, str):
                            _add_candidate(vv, source + ":" + str(k), out)
                _scan_json_obj(v, source, out, depth + 1)
        elif isinstance(obj, list):
            for it in obj[:50]:
                _scan_json_obj(it, source, out, depth + 1)

    candidates = []
    # 1) env vars
    for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY"):
        _add_candidate(os.environ.get(env_name), f"env:{env_name}", candidates)

    home = _P.home()
    # 2) .env style files
    for p in [home/".gemini/.env", home/".config/gemini/.env", home/".env"]:
        try:
            if p.exists():
                for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line=line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k,v = line.split("=",1)
                    k=k.strip().upper(); v=v.strip().strip('"').strip("'")
                    if k in ("GEMINI_API_KEY","GOOGLE_API_KEY","GOOGLE_GENERATIVE_AI_API_KEY","API_KEY"):
                        _add_candidate(v, str(p), candidates)
        except Exception:
            pass

    # 3) JSON configs
    json_paths = [
        home/".gemini/settings.json",
        home/".config/opencode/opencode.json",
        home/".config/opencode/config.json",
        home/".local/share/opencode/auth.json",
        home/".local/share/opencode/opencode.json",
        home/".opencode/config.json",
        home/".claude/settings.json",
        home/".claude.json",
        home/".codex/config.json",
        home/".codex/auth.json",
        home/"AppData/Roaming/opencode/opencode.json",
        home/"AppData/Local/opencode/config.json",
    ]
    for p in json_paths:
        try:
            if not p.exists() or p.stat().st_size > 2_000_000:
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            try:
                obj = _json.loads(txt)
            except Exception:
                # try to extract simple "api_key": "..." near gemini
                continue
            _scan_json_obj(obj, str(p), candidates)
        except Exception:
            pass

    # 4) TOML (simple scan)
    for p in [home/".codex/config.toml", home/".config/codex/config.toml"]:
        try:
            if p.exists():
                for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                    sline = line.strip()
                    if not sline or sline.startswith("#") or "=" not in sline:
                        continue
                    k,v = sline.split("=",1)
                    if k.strip().upper() in ("GEMINI_API_KEY","GOOGLE_API_KEY","GOOGLE_GENERATIVE_AI_API_KEY"):
                        _add_candidate(v, str(p), candidates)
        except Exception:
            pass

    # de-dup preserve order
    seen = set(); uniq = []
    for v,src in candidates:
        if v in seen: continue
        seen.add(v); uniq.append((v,src))
    return (uniq[0] if uniq else ("",""))


def _ensure_gemini_api_key(cfg: dict, key_arg: str | None = None) -> str:
    import urllib.request as _u
    import json as _json

    def _valid_key(k: str) -> bool:
        k = (k or "").strip()
        if not k:
            return False
        # Validate key itself (not a specific model name): 401/403 = invalid key.
        try:
            req = _u.Request(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"x-goog-api-key": k},
            )
            with _u.urlopen(req, timeout=15) as r:
                return r.status == 200
        except _u.HTTPError as e:
            # 401/403 invalid key; 4xx like 400/404 can be project/model quirks - treat as invalid auth only.
            return e.code not in (401, 403)
        except Exception:
            # network issue: don't falsely reject an existing key; allow and let live connect report
            return True

    key = (key_arg or "").strip()
    existing = (cfg.get("stt", {}).get("gemini", {}).get("api_key") or "").strip()
    # 1) existing in own config
    if existing and _valid_key(existing):
        print(f"Gemini API key deja configurata si valida ({_mask_key(existing)}).", flush=True)
        key = existing
    elif existing and not key:
        print("Cheia Gemini din config nu este valida. Caut alta cheie...", flush=True)
        existing = ""
    # 2) env / Claude / OpenCode / Codex / Gemini config files
    if not key:
        found, source = _discover_gemini_api_key()
        if found and _valid_key(found):
            print(f"Am gasit o cheie Gemini existenta in: {source} ({_mask_key(found)}). O folosesc.", flush=True)
            key = found
        elif found:
            print(f"Am gasit o cheie Gemini in {source}, dar nu pare valida.", flush=True)
    # 3) ask user
    if not key:
        print("Nu am gasit nicio cheie Gemini configurata (config local / env / OpenCode / Claude / Codex / Gemini).", flush=True)
        try:
            import getpass
            key = getpass.getpass("Lipeste Gemini API key (se salveaza local in config.json): ").strip()
        except Exception:
            key = input("Lipeste Gemini API key (se salveaza local in config.json): ").strip()
    while not _valid_key(key):
        print("Cheia Gemini nu este valida sau nu raspunde. Introdu o alta cheie.", flush=True)
        try:
            key = getpass.getpass("Gemini API key: ").strip()
        except Exception:
            key = input("Gemini API key: ").strip()
        if not key:
            raise SystemExit("Eroare: nu ai dat nicio cheie API.")
    if key != existing:
        cfg.setdefault("stt", {}).setdefault("gemini", {})["api_key"] = key
        cfg.setdefault("tts", {})["gemini_api_key"] = key
        cfg.setdefault("stt", {}).setdefault("gemini", {})["model"] = cfg.get("stt", {}).get("gemini", {}).get("model") or "gemini-3.5-flash-lite"
        save_cfg(cfg)
        print("OK: cheia Gemini a fost salvata in config.json (local). Nu va mai fi ceruta.", flush=True)
    return key


def cmd_talk(cfg: dict, key_arg: str | None = None) -> int:
    """Gemini Live talk mode (same technique as OpenCode Desktop).

    F3 = start/stop talk (conecteaza/deconecteaza Gemini Live)
    F4 = mute/unmute microfon
    Ctrl+C = iesire
    """
    key = _ensure_gemini_api_key(cfg, key_arg)
    if _acquire_listen_lock() is None:
        log("voice listen deja ruleaza; o singura instanta permisa")
        return 0

    try:
        import keyboard  # type: ignore
    except Exception as e:
        print(f"Eroare: pachetul 'keyboard' lipseste ({e}).", flush=True)
        return 1

    from gemini_live import GeminiLiveTalk
    from voice_tools import VoiceTools
    from voice_spec import DEFAULT_MODEL

    live_cfg = (cfg.get("gemini_live", {}) or cfg.get("live_gemini", {}) or {})
    model = live_cfg.get("model") or DEFAULT_MODEL
    tools = VoiceTools(cfg, log=log)
    talk = GeminiLiveTalk(
        api_key=key,
        model=model,
        tools_handler=tools,
        log=log,
        input_device=cfg.get("bridge", {}).get("input_device"),
        on_status=lambda s: log(f"[gemini-live] status={s}"),
    )

    print("=== OPENCODE VOICE TALK (Gemini Live) ===", flush=True)
    print(f"Model: {model}", flush=True)
    print("F3 = START/STOP talk (conecteaza/deconecteaza Gemini)", flush=True)
    print("F4 = MUTE/UNMUTE microfon", flush=True)
    print("Ctrl+C = iesire", flush=True)
    print(f"Log: {os.path.join(LOG_DIR, 'voice.log')}", flush=True)
    print("==========================================", flush=True)

    running = {"talk": False, "mute": False}

    def on_f3(_e=None):
        try:
            if not running["talk"]:
                running["talk"] = True
                log("[talk] F3 -> START Gemini Live")
                print("[talk] Pornesc Gemini Live...", flush=True)
                talk.start()
            else:
                running["talk"] = False
                log("[talk] F3 -> STOP Gemini Live")
                print("[talk] Opresc Gemini Live...", flush=True)
                talk.stop()
        except Exception as e:
            running["talk"] = False
            log(f"[talk] eroare F3: {e}")
            print(f"[talk] eroare: {e}", flush=True)

    def on_f4(_e=None):
        try:
            muted = talk.toggle_mute()
            running["mute"] = muted
            state = "MUT" if muted else "MIC ACTIV"
            log(f"[talk] F4 -> {state}")
            print(f"[talk] {state}", flush=True)
        except Exception as e:
            log(f"[talk] eroare F4: {e}")

    keyboard.on_press_key("f3", on_f3, suppress=False)
    keyboard.on_press_key("f4", on_f4, suppress=False)
    log("talk mode ready (F3 start/stop, F4 mute)")

    try:
        while True:
            time.sleep(0.3)
            # if talk thread died unexpectedly, reflect state
            if running["talk"] and not talk.running:
                # keep state as-is? if it stopped by error, mark stopped
                # but give it a moment; only flip when stop requested
                pass
    except KeyboardInterrupt:
        print()
    finally:
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        try:
            talk.stop()
        except Exception:
            pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Voice bridge for OpenCode")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_listen = sub.add_parser("listen")
    p_listen.add_argument("--mode", choices=["ptt", "vad"], default="vad")
    p_listen.add_argument("--no-speak", action="store_true")
    p_listen.add_argument("--speak", action="store_true", help="live: also speak answers")
    p_listen.add_argument("--device", type=int, default=None, help="mic input device id")
    p_mic = sub.add_parser("mic")
    p_mic.add_argument("--seconds", type=float, default=4.0)
    p_mic.add_argument("--device", type=int, default=None)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("text")
    p_ask.add_argument("--no-speak", action="store_true")
    p_ask.add_argument("--new", action="store_true")
    p_tr = sub.add_parser("transcribe")
    p_tr.add_argument("file")
    p_tr.add_argument("--engine", choices=["auto", "local", "omniroute"], default=None)
    p_st = sub.add_parser("selftest")
    p_st.add_argument("--audio")
    p_act = sub.add_parser("activate-ptt", help="Set Gemini API key (if needed) and start PTT listen")
    p_act.add_argument("--key", default=None, help="Gemini API key (if omitted, prompts)")
    p_act.add_argument("--no-speak", action="store_true")
    p_talk = sub.add_parser("talk", help="Gemini Live talk (F3 start/stop, F4 mute)")
    p_talk.add_argument("--key", default=None, help="Gemini API key (if omitted, prompts)")
    args = ap.parse_args()
    cfg = load_cfg()

    if args.cmd == "mic":
        import array
        import sounddevice as sd
        rate = int(cfg["stt"].get("sample_rate", 16000))
        n = int(rate * args.seconds)
        buf = sd.rec(n, samplerate=rate, channels=1, dtype="int16",
                     device=args.device or cfg["bridge"].get("input_device"))
        sd.wait()
        data = buf.tobytes()
        a = array.array("h", data)
        peak = max((abs(x) for x in a), default=0)
        rms = (sum(x * x for x in a) / max(1, len(a))) ** 0.5
        which = args.device if args.device is not None else cfg["bridge"].get("input_device")
        if which is None:
            dev = sd.query_devices(kind="input")
        else:
            dev = sd.query_devices(which, kind="input")
        name = dev["name"] if isinstance(dev, dict) else str(dev)
        path = os.path.join(tempfile.gettempdir(), "mic_test.wav")
        _wav_write([data], path, rate)
        rep = {"device": name, "seconds": args.seconds, "peak": peak,
               "rms": round(rms, 1), "speaking_detected": rms > 120, "wav": path}
        lex = textfix.load_lexicon()
        try:
            r = stt.transcribe(path, cfg["stt"], prompt=textfix.initial_prompt(lex))
            rep["transcript"] = r["text"]
            rep["stt_engine"] = r["engine"]
        except Exception as e:  # noqa: BLE001
            rep["stt_error"] = str(e)[:200]
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "status":
        print(json.dumps(status(cfg), indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "transcribe":
        lex = textfix.load_lexicon()
        r = stt.transcribe(args.file, cfg["stt"],
                           prompt=textfix.initial_prompt(lex), engine=args.engine)
        r["fixed"] = textfix.fix(r["text"], lex)
        print(json.dumps(r, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "ask":
        run_turn(cfg, args.text, speak=not args.no_speak, new_session=args.new)
        return 0

    if args.cmd == "selftest":
        rep = selftest(cfg, args.audio)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep.get("ok") else 1

    # talk: Gemini Live realtime (same technique as OpenCode Desktop)
    if args.cmd == "talk":
        return cmd_talk(cfg, key_arg=getattr(args, "key", None))

    # activate-ptt: check key once, validate with Gemini, save config, then start PTT listen
    if args.cmd == "activate-ptt":
        import urllib.request as _u
        import json as _json

        def _valid_key(k):
            k = (k or "").strip()
            if not k:
                return False
            try:
                body = _json.dumps({"contents": [{"parts": [{"text": "ping"}]}]}).encode()
                req = _u.Request(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
                    data=body,
                    headers={"x-goog-api-key": k, "Content-Type": "application/json"},
                )
                with _u.urlopen(req, timeout=15) as r:
                    return r.status in (200, 204)
            except Exception:
                return False

        key = (args.key or "").strip()
        existing = (cfg.get("stt", {}).get("gemini", {}).get("api_key") or "").strip()

        if existing:
            if _valid_key(existing):
                key = existing
                print(f"Gemini API key deja configurata si valida ({_mask_key(existing)}). Pornesc direct.", flush=True)
            else:
                print("Cheia Gemini din config nu este valida. Caut alta cheie...", flush=True)
                existing = ""
        if not key and not existing:
            found, source = _discover_gemini_api_key()
            if found and _valid_key(found):
                print(f"Am gasit o cheie Gemini existenta in: {source} ({_mask_key(found)}). O folosesc.", flush=True)
                key = found
        if not key and not existing:
            print("Nu am gasit nicio cheie Gemini configurata (config local / env / OpenCode / Claude / Codex / Gemini).", flush=True)
            try:
                import getpass
                key = getpass.getpass("Lipeste Gemini API key (se salveaza local in config.json): ").strip()
            except Exception:
                key = input("Lipeste Gemini API key (se salveaza local in config.json): ").strip()
        while not _valid_key(key):
            print("Cheia Gemini nu este valida sau nu raspunde. Introdu o alta cheie.", flush=True)
            try:
                key = getpass.getpass("Gemini API key: ").strip()
            except Exception:
                key = input("Gemini API key: ").strip()
            if not key:
                print("Eroare: nu ai dat nicio cheie API.", flush=True)
                return 1
        if not existing:
            print("OK: cheia Gemini a fost salvata in config.json (stt+tts). Nu va mai fi ceruta.", flush=True)
        # persist into config (never ask again)
        cfg.setdefault("stt", {}).setdefault("gemini", {})["api_key"] = key
        cfg.setdefault("tts", {})["gemini_api_key"] = key
        cfg.setdefault("tts", {})["engine"] = "gemini"
        if not cfg["tts"].get("model") or cfg["tts"].get("model") == "tts-1":
            cfg["tts"]["model"] = "gemini-2.5-flash-preview-tts"
        cfg["tts"].setdefault("gemini_voice", "Kore")
        save_cfg(cfg)
        print("Pornesc modul PTT...", flush=True)
        args.mode = "ptt"
        args.no_speak = getattr(args, "no_speak", False)
        args.speak = False
        args.device = None
        # fall through to listen loop

    # listen loop
    if _acquire_listen_lock() is None:
        log("voice listen deja ruleaza; o singura instanta permisa")
        return 0
    lex = textfix.load_lexicon()
    mode = args.mode
    speak = args.speak if mode == "live" else (not args.no_speak)
    if args.device is not None:
        cfg["bridge"]["input_device"] = args.device
    log(f"voice bridge listen mode={mode} (Ctrl+C to stop)")
    print("=== VOICE PTT ===", flush=True)
    pk = str(cfg.get("bridge", {}).get("ptt_key", "right alt"))
    print(f"{pk} = START/STOP inregistrare | Spune 'stop' ca sa opresti | Ctrl+C iesire", flush=True)
    print(f"Log transcript: {TRANSCRIPT_PATH}", flush=True)
    print(f"Log voce: {os.path.join(LOG_DIR, 'voice.log')}", flush=True)
    print("=================", flush=True)
    if mode == "live":
        if speak:
            ready = "Sunt gata. Te ascult; iti raspund dupa ce taci, fara sa te intrerup."
        else:
            ready = "Sunt gata. Te ascult; nu vorbesc. Asculta doar cand tu taci."
        log(ready)
        print(ready, flush=True)
        if speak:
            tts.say(ready, cfg["tts"], play_audio=True)
            OWN_SPOKEN.append(ready)
        time.sleep(0.5)
        _drain_mic(int(cfg["stt"].get("sample_rate", 16000)),
                   device=cfg["bridge"].get("input_device"))
    while True:
        try:
            if mode == "ptt":
                wav = record_ptt(cfg)
            else:
                wav = record_vad(cfg)
            if not wav:
                continue
            time.sleep(0.25)  # let the speaker finish / buffers drain
            r = stt.transcribe(wav, cfg["stt"], prompt=textfix.initial_prompt(lex))
            text = textfix.fix(r["text"], lex)
            if not text.strip() or _is_filler(text):
                log(f"STT ignorat (filler/zgomot): {text!r}")
                continue
            if _echoes(text):
                log(f"STT ignorat (eco): {text!r}")
                continue
            if text.strip().lower().strip(".!") in ("opreste", "stop", "ie?i", "iesi", "exit", "quit"):
                log_transcript("SYSTEM", "stop verbal")
                break
            log_transcript("TU", text)
            log(f"[STT {r.get('engine')} {r.get('seconds')}s] trimit comanda la OpenCode...")
            answer = run_turn(cfg, text, speak=speak)
            log_transcript("AGENT", (answer or "(gol)").strip()[:500])
            time.sleep(0.25)
        except KeyboardInterrupt:
            print()
            break
        except Exception as e:  # noqa: BLE001
            log(f"error: {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
