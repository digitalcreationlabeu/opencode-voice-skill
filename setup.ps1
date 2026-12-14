# Voice skill setup (Windows). Safe to re-run.
$ErrorActionPreference = "Stop"
$Voice = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "== Voice setup in $Voice" -ForegroundColor Cyan

# 1) Python deps
python -m pip install --upgrade sounddevice webrtcvad-wheels edge-tts faster-whisper piper-tts keyboard websockets
python -c "import sounddevice, webrtcvad, edge_tts, faster_whisper, piper, keyboard, websockets; print('deps OK')"

# 2) ffmpeg (recommended for some audio flows)
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { Write-Host "ffmpeg OK" } else { Write-Warning "ffmpeg missing - install from https://ffmpeg.org and add to PATH (optional but recommended)" }

# 3) Optional local whisper model (small, int8)
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
Push-Location $Voice
try {
  python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8', download_root=r'$Voice\models'); print('whisper small OK')"
} catch {
  Write-Warning "Could not pre-download whisper model now. It can be downloaded later."
}

# 4) Optional offline Romanian Piper voice
try {
  $piperDir = Join-Path $Voice "models\piper"
  if (-not (Test-Path (Join-Path $piperDir "ro_RO-mihai-medium.onnx"))) {
    python -m piper.download_voices --download-dir $piperDir ro_RO-mihai-medium
  }
  Write-Host "piper voice OK"
} catch {
  Write-Warning "Could not pre-download Piper voice now."
}
Pop-Location

# 5) Gemini key check (no key is stored in this package)
Write-Host "Gemini key: will be auto-detected from local configs/env or requested on first run." -ForegroundColor Yellow
Write-Host "Run: python $Voice\bridge.py talk" -ForegroundColor Green
