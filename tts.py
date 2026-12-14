"""Text-to-speech: edge-tts (free, neural Romanian voices) with an offline
Windows SAPI fallback, plus a speakable-summary filter for code replies."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import tempfile

VOICES = {"ro": "ro-RO-EmilNeural", "ro-f": "ro-RO-AlinaNeural", "en": "en-US-GuyNeural"}


def speakable(text: str, max_sentences: int = 6, max_chars: int = 700) -> str:
    """Turn a markdown/code answer into something worth hearing."""
    t = re.sub(r"```.*?```", " (cod) ", text, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", " link ", t)
    # Don't read filesystem paths aloud; keep the original text on screen.
    t = re.sub(r"(?<![\w])(?:[A-Za-z]:[\\/][^\s`\"']+|\\[^\s`\"']+|/[^\s`\"']+)", " ", t)
    t = re.sub(r"^\s*\|.*\|\s*$", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*+]\s+", "", t, flags=re.M)
    t = re.sub(r"^#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"\*\*|__|~~", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    sentences = re.split(r"(?<=[.!?])\s+", t)
    out = " ".join(sentences[:max_sentences]).strip()
    if len(out) > max_chars:
        cut = out[:max_chars]
        out = cut[:cut.rfind(" ")] + "."
    return out


def _gemini(text: str, voice: str, cfg: dict) -> str:
    """Native Gemini TTS (free-tier AI Studio key). Returns wav path."""
    import base64
    import json as _json
    import urllib.request as _u
    key = (cfg.get("gemini_api_key") or cfg.get("api_key") or "").strip()
    if not key:
        raise RuntimeError("gemini tts: no api_key")
    model = cfg.get("model", "gemini-3.8-flash-tts")
    body = {
        "contents": [{"parts": [{"text": "Citeste cu voce naturala, in romana: " + text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig":
                                             {"voiceName": cfg.get("gemini_voice", "Kore")}}}},
    }
    req = _u.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                     data=_json.dumps(body).encode(),
                     headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    with _u.urlopen(req, timeout=120) as r:
        d = _json.loads(r.read())
    part = d["candidates"][0]["content"]["parts"][0]["inlineData"]
    raw = base64.b64decode(part["data"])
    mime = part.get("mimeType", "")
    path = tempfile.mktemp(suffix=".wav" if "wav" in mime or "l16" in mime else ".mp3",
                           dir=tempfile.gettempdir())
    with open(path, "wb") as f:
        f.write(raw)
    if "l16" in mime:
        # raw PCM 24 kHz mono s16le -> wav
        import wave
        wav = path + ".ok.wav"
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(raw)
        return wav
    return path


def _edge(text: str, voice: str, rate: str, pitch: str = "+0Hz", volume: str = "+0%") -> str:
    mp3 = tempfile.mktemp(suffix=".mp3", dir=tempfile.gettempdir())
    import edge_tts

    async def go():
        await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume).save(mp3)

    asyncio.run(go())
    if not os.path.exists(mp3) or os.path.getsize(mp3) < 500:
        raise RuntimeError("edge-tts produced no audio")
    return mp3


_PIPER = {}


def _piper(text: str, cfg: dict) -> str:
    """Offline neural Romanian voice (Piper). No network, no account."""
    import wave
    from piper import PiperVoice
    model = cfg.get("piper_model") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "models", "piper", "ro_RO-mihai-medium.onnx")
    if not os.path.exists(model):
        raise RuntimeError(f"piper voice not found: {model} (download_voices ro_RO-mihai-medium)")
    if model not in _PIPER:
        _PIPER[model] = PiperVoice.load(model)
    out = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
    with wave.open(out, "wb") as w:
        _PIPER[model].synthesize_wav(text, w)
    if os.path.getsize(out) < 2000:
        raise RuntimeError("piper produced no audio")
    return out


_KOKORO = None


def _kokoro(text: str, cfg: dict) -> str:
    """Kokoro TTS (local, free). Voices are mostly English; good for EN text."""
    global _KOKORO
    import soundfile as sf
    from kokoro_onnx import Kokoro
    base = os.path.dirname(os.path.abspath(__file__))
    model = cfg.get("kokoro_model") or os.path.join(base, "models", "kokoro", "kokoro-v1.0.onnx")
    voices = cfg.get("kokoro_voices") or os.path.join(base, "models", "kokoro", "voices-v1.0.bin")
    if not os.path.exists(model) or not os.path.exists(voices):
        raise RuntimeError(f"kokoro model files missing: {model} / {voices}")
    if _KOKORO is None:
        _KOKORO = Kokoro(model, voices)
    voice = cfg.get("kokoro_voice", "af_heart")
    speed = float(cfg.get("kokoro_speed", 1.0))
    lang = cfg.get("kokoro_lang", "en-us")
    samples, sr = _KOKORO.create(text, voice=voice, speed=speed, lang=lang)
    out = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
    sf.write(out, samples, sr)
    if os.path.getsize(out) < 2000:
        raise RuntimeError("kokoro produced no audio")
    return out


def _openai_tts(text: str, voice: str, cfg: dict) -> str:
    """OpenAI-compatible local TTS endpoint (e.g. edge-tts server on localhost:5050)."""
    import json as _json
    import urllib.request as _u
    base = (cfg.get("base_url") or "http://127.0.0.1:5050/v1").rstrip("/")
    api_key = (cfg.get("api_key") or "sk-local").strip()
    model = cfg.get("model", "tts-1")
    body = {"model": model, "voice": voice, "input": text, "response_format": "mp3"}
    req = _u.Request(base + "/audio/speech", data=_json.dumps(body).encode(),
                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
    with _u.urlopen(req, timeout=120) as r:
        data = r.read()
    out = tempfile.mktemp(suffix=".mp3", dir=tempfile.gettempdir())
    with open(out, "wb") as f:
        f.write(data)
    if os.path.getsize(out) < 500:
        raise RuntimeError("openai-tts endpoint produced no audio")
    return out


_MMS = {}


def _mms(text: str, cfg: dict) -> str:
    """Meta MMS-TTS. `facebook/mms-tts-ron` is the Romanian model."""
    import wave
    import numpy as np
    import torch
    from transformers import VitsModel, VitsTokenizer
    model_id = cfg.get("mms_model") or "facebook/mms-tts-ron"
    device = torch.device(cfg.get("mms_device") or ("cuda" if torch.cuda.is_available() else "cpu"))
    if model_id not in _MMS:
        from huggingface_hub import hf_hub_download
        from safetensors.torch import load_file
        from transformers import VitsConfig
        tokenizer = VitsTokenizer.from_pretrained(model_id)
        model = VitsModel(VitsConfig.from_pretrained(model_id))
        weights = hf_hub_download(model_id, "model.safetensors")
        raw = load_file(weights)
        remapped = {}
        for key, value in raw.items():
            if key.endswith(".weight_g"):
                key = key[:-len(".weight_g")] + ".parametrizations.weight.original0"
            elif key.endswith(".weight_v"):
                key = key[:-len(".weight_v")] + ".parametrizations.weight.original1"
            remapped[key] = value
        model.load_state_dict(remapped, strict=True)
        model = model.to(device)
        model.eval()
        _MMS[model_id] = (tokenizer, model)
    tokenizer, model = _MMS[model_id]
    inputs = tokenizer(text, return_tensors="pt").to(device)
    with torch.no_grad():
        waveform = model(**inputs).waveform.detach().cpu().numpy().squeeze()
    waveform = np.clip(waveform.astype(np.float32), -1.0, 1.0)
    pcm = (waveform * 32767.0).astype(np.int16)
    rate = int(getattr(model.config, "sampling_rate", 16000))
    out = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    if not os.path.exists(out) or os.path.getsize(out) < 2000:
        raise RuntimeError("Meta MMS-TTS produced no audio")
    return out


_XTTS = None


def _xtts(text: str, cfg: dict) -> str:
    """Coqui XTTS v2 on CUDA. XTTS output language defaults to English."""
    global _XTTS
    import torch
    from TTS.api import TTS
    model = cfg.get("xtts_model") or "tts_models/multilingual/multi-dataset/xtts_v2"
    device = cfg.get("xtts_device") or ("cuda" if torch.cuda.is_available() else "cpu")
    speaker = cfg.get("speaker_wav") or cfg.get("xtts_speaker_wav") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "bench", "data", "s01.wav")
    if not os.path.exists(speaker):
        raise RuntimeError(f"XTTS speaker_wav not found: {speaker}")
    if _XTTS is None:
        _XTTS = TTS(model_name=model)
        _XTTS.to(torch.device(device))
    out = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
    _XTTS.tts_to_file(text=text, speaker_wav=speaker,
                      language=cfg.get("xtts_language", "en"), file_path=out)
    if not os.path.exists(out) or os.path.getsize(out) < 2000:
        raise RuntimeError("XTTS produced no audio")
    return out


def _sapi(text: str, lang: str = "ro") -> str:
    wav = tempfile.mktemp(suffix=".wav", dir=tempfile.gettempdir())
    ps = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$c=$s.GetInstalledVoices()|?{{$_.VoiceInfo.Culture.Name -like '{lang}*'}}|Select-Object -First 1;"
        "if($c){$s.SelectVoice($c.VoiceInfo.Name)};"
        f"$s.SetOutputToWaveFile('{wav}');$s.Speak('{text.replace(chr(39), chr(39)*2)}');$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   capture_output=True)
    return wav


def play(path: str) -> None:
    exe = r"C:\ffmpeg\bin\ffplay.exe"
    cmd = [exe, "-nodisp", "-autoexit", "-loglevel", "error", path] if os.path.exists(exe) else None
    if cmd:
        subprocess.run(cmd, check=False)
    else:
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME)


def say(text: str, cfg: dict | None = None, play_audio: bool = True) -> dict:
    cfg = cfg or {}
    clean = speakable(text, int(cfg.get("max_sentences", 1000)), int(cfg.get("max_chars", 100000)))
    if not clean:
        return {"spoken": "", "engine": "none"}
    voice = cfg.get("voice") or VOICES.get(cfg.get("lang", "ro"), VOICES["ro"])
    rate = cfg.get("rate", "+0%")
    pitch = cfg.get("pitch", "+0Hz")
    volume = cfg.get("volume", "+0%")
    engine = cfg.get("engine", "edge")
    path, used = None, None
    if engine in ("mms", "meta-mms", "mms-tts"):
        try:
            path, used = _mms(clean, cfg), "meta-mms-tts"
        except Exception:
            if not cfg.get("fallback", True):
                raise
    if path is None and engine in ("xtts", "xtts_v2", "coqui-xtts"):
        try:
            path, used = _xtts(clean, cfg), "xtts_v2"
        except Exception:
            if not cfg.get("fallback", True):
                raise
    if path is None and engine in ("openai", "openai-tts", "local-openai"):
        try:
            path, used = _openai_tts(clean, voice, cfg), "openai-tts(local)"
        except Exception:
            if not cfg.get("fallback", True):
                raise
    if path is None and engine in ("edge", "auto"):
        try:
            path, used = _edge(clean, voice, rate, pitch=pitch, volume=volume), "edge-tts"
        except Exception:
            if engine == "edge" and not cfg.get("fallback", True):
                raise
    if path is None and engine in ("kokoro", "auto"):
        try:
            path, used = _kokoro(clean, cfg), "kokoro"
        except Exception:
            if engine == "kokoro" and not cfg.get("fallback", True):
                raise
    if path is None and engine in ("piper", "auto"):
        try:
            path, used = _piper(clean, cfg), "piper"
        except Exception:
            if engine == "piper" and not cfg.get("fallback", True):
                raise
    if path is None and engine in ("gemini", "auto") and cfg.get("gemini_api_key"):
        try:
            path, used = _gemini(clean, voice, cfg), "gemini-tts"
        except Exception:
            if engine == "gemini" and not cfg.get("fallback", True):
                raise
    if path is None:
        path, used = _sapi(clean, cfg.get("lang", "ro")), "sapi-offline"
    if play_audio:
        play(path)
    return {"spoken": clean, "engine": used, "file": path}
