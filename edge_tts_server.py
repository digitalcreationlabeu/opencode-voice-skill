"""Minimal OpenAI-compatible TTS server backed by edge-tts (free).
Endpoint: POST /v1/audio/speech
Body: {"model":"tts-1","voice":"ro-RO-AlinaNeural","input":"text","response_format":"mp3"}
"""
from __future__ import annotations

import os
import tempfile

import edge_tts
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response

app = FastAPI(title="edge-tts-openai-compat", version="1.0")

DEFAULT_VOICE = os.environ.get("EDGE_TTS_VOICE", "ro-RO-AlinaNeural")
DEFAULT_RATE = os.environ.get("EDGE_TTS_RATE", "+0%")
DEFAULT_PITCH = os.environ.get("EDGE_TTS_PITCH", "+0Hz")


@app.get("/health")
async def health():
    return {"ok": True, "voice": DEFAULT_VOICE}


@app.get("/v1/voices")
async def voices():
    # small convenience endpoint
    return {"voices": ["ro-RO-AlinaNeural", "ro-RO-EmilNeural"], "default": DEFAULT_VOICE}


@app.post("/v1/audio/speech")
async def speech(payload: dict):
    text = (payload.get("input") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="input is required")
    voice = payload.get("voice") or DEFAULT_VOICE
    rate = payload.get("rate") or DEFAULT_RATE
    pitch = payload.get("pitch") or DEFAULT_PITCH
    fmt = (payload.get("response_format") or "mp3").lower()
    if fmt not in ("mp3", "opus", "aac", "flac", "wav", "pcm"):
        fmt = "mp3"
    mp3 = tempfile.mktemp(suffix=".mp3", dir=tempfile.gettempdir())
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        await comm.save(mp3)
        with open(mp3, "rb") as f:
            data = f.read()
    finally:
        try:
            os.remove(mp3)
        except Exception:
            pass
    if not data:
        raise HTTPException(status_code=500, detail="no audio generated")
    media = "audio/mpeg" if fmt == "mp3" else f"audio/{fmt}"
    return Response(content=data, media_type=media, headers={"Content-Disposition": "inline; filename=speech.mp3"})


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", "5050"))
    uvicorn.run(app, host="127.0.0.1", port=port)
