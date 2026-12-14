"""Speech-to-text backends.

Engines, in order of preference:

  omniroute  cloud Whisper-style endpoint exposed by the local OmniRoute router
             (free-tier providers behind one OpenAI-compatible API)
  local      faster-whisper on CPU (fully offline, no account, no cost)
  auto       omniroute first (fast), local fallback (offline)

Both receive the same domain hotwords / initial prompt, which is what makes
technical Romanian commands come out right.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------- gemini
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_INSTRUCTION = (
    "Transcrie exact audio-ul in romana. Returneaza doar textul rostit, fara comentarii. "
    "Pastreaza termenii tehnici si numele de fisiere exact (opencode, OmniRoute, "
    "stream_ctl.py, faster-whisper). Daca auzi 'punct py' scrie '.py'. "
    "DACA audio-ul nu contine vorbire, sau e doar zgomot/silentiu, raspunde cu sirul vid (\"\").")


def transcribe_gemini(wav: str, cfg: dict, prompt: str = "") -> dict:
    import base64
    api_key = (cfg.get("api_key") or "").strip().strip('"').strip("'")
    if not api_key:
        raise RuntimeError("gemini: no api_key configured")
    with open(wav, "rb") as f:
        audio = base64.b64encode(f.read()).decode()
    model = cfg.get("model", "gemini-3.5-flash-lite")
    instruction = GEMINI_INSTRUCTION + (f" Vocabular: {prompt}" if prompt else "")
    body = {
        "contents": [{"parts": [{"text": instruction},
                                {"inline_data": {"mime_type": "audio/wav", "data": audio}}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 2048},
    }
    req = urllib.request.Request(
        f"{GEMINI_BASE}/models/{model}:generateContent",
        data=json.dumps(body).encode(),
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read())
        text = d["candidates"][0]["content"]["parts"][0]["text"].strip()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"gemini STT HTTP {e.code}: {e.read()[:200]!r}") from None
    if not text:
        raise RuntimeError("gemini STT returned empty text")
    return {"text": text, "engine": "gemini", "model": model,
            "seconds": round(time.time() - t0, 3)}


# --------------------------------------------------------------------------- utils
def read_wav_any(path: str, sample_rate: int = 16000) -> str:
    """Normalize any audio file to 16 kHz mono wav (ffmpeg). Returns path."""
    if path.lower().endswith(".wav"):
        out = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path,
                        "-ar", str(sample_rate), "-ac", "1", out], check=True)
        return out
    out = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path,
                    "-ar", str(sample_rate), "-ac", "1", out], check=True)
    return out


def encode_multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----voice" + uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    for k, (fname, data, ctype) in files.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; "
                 f"filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
        body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


# --------------------------------------------------------------------- omniroute
def omniroute_available(cfg: dict) -> bool:
    """TCP-level probe: /v1/models needs an API key, /v1/audio/* does not."""
    import socket
    from urllib.parse import urlparse
    u = urlparse(cfg.get("base_url", "http://127.0.0.1:20128/v1"))
    try:
        with socket.create_connection((u.hostname, u.port or 80), timeout=2):
            return True
    except OSError:
        return False


def transcribe_omniroute(wav: str, cfg: dict, prompt: str = "") -> dict:
    base = cfg.get("base_url", "http://127.0.0.1:20128/v1").rstrip("/")
    with open(wav, "rb") as f:
        audio = f.read()
    fields = {"model": cfg.get("model", "whisper-large-v3-turbo"),
              "language": cfg.get("language", "ro"),
              "response_format": "json",
              "temperature": "0"}
    if prompt:
        fields["prompt"] = prompt
    body, ctype = encode_multipart(fields, {"file": (os.path.basename(wav), audio, "audio/wav")})
    headers = {"Content-Type": ctype}
    if cfg.get("api_key"):
        headers["Authorization"] = "Bearer " + cfg["api_key"]
    req = urllib.request.Request(base + "/audio/transcriptions", data=body, method="POST",
                                 headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"omniroute STT HTTP {e.code}: {e.read()[:300]!r}") from None
    text = (d.get("text") or "").strip()
    if not text:
        raise RuntimeError(f"omniroute STT returned empty text: {str(d)[:200]}")
    return {"text": text, "engine": "omniroute", "model": fields["model"],
            "seconds": round(time.time() - t0, 3)}


# ------------------------------------------------------------------- faster-whisper
_MODELS: dict = {}


def _local_model(size: str, cfg: dict):
    key = (size, cfg.get("compute_type", "int8"), int(cfg.get("cpu_threads", 4)))
    if key not in _MODELS:
        from faster_whisper import WhisperModel
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        _MODELS[key] = WhisperModel(
            size, device="cpu", compute_type=key[1], cpu_threads=key[2],
            download_root=os.path.join(HERE, cfg.get("models_dir", "models")))
    return _MODELS[key]


def transcribe_local(wav: str, cfg: dict, prompt: str = "") -> dict:
    t0 = time.time()
    model = _local_model(cfg.get("model", "small"), cfg)
    segs, info = model.transcribe(
        wav, language=cfg.get("language", "ro"), beam_size=int(cfg.get("beam_size", 5)),
        vad_filter=bool(cfg.get("vad_filter", True)),
        condition_on_previous_text=False,
        initial_prompt=prompt or None,
        hotwords=(cfg.get("hotwords") or None))
    text = " ".join(s.text.strip() for s in segs).strip()
    return {"text": text, "engine": "local", "model": cfg.get("model", "small"),
            "seconds": round(time.time() - t0, 3),
            "audio_seconds": round(getattr(info, "duration", 0) or 0, 2)}


# ------------------------------------------------------------------------- public
def transcribe(path: str, stt_cfg: dict, prompt: str = "", engine: str | None = None) -> dict:
    engine = engine or stt_cfg.get("engine", "auto")
    wav = read_wav_any(path, int(stt_cfg.get("sample_rate", 16000)))
    errors = []
    order = {"auto": stt_cfg.get("order") or ["gemini", "omniroute", "local"],
             "omniroute": ["omniroute"], "gemini": ["gemini"],
             "local": ["local"]}.get(engine, ["local"])
    for eng in order:
        try:
            if eng == "omniroute":
                oc = dict(stt_cfg.get("omniroute", {}))
                oc.setdefault("language", stt_cfg.get("language", "ro"))
                return transcribe_omniroute(wav, oc, prompt)
            if eng == "gemini":
                return transcribe_gemini(wav, stt_cfg.get("gemini", {}), prompt)
            return transcribe_local(wav, stt_cfg, prompt)
        except Exception as e:  # noqa: BLE001 - fall through the chain
            errors.append(f"{eng}: {e}")
    raise RuntimeError("all STT engines failed -> " + " | ".join(errors))
