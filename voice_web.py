#!/usr/bin/env python
"""Web UI: buton Talk in browser (Web Speech API) -> /api/ask -> OpenCode -> raspuns citit cu SpeechSynthesis.
Ruleaza: python voice_web.py
Deschide: http://127.0.0.1:8765
"""
from __future__ import annotations

import json
import os
import sys
import threading
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
import uvicorn

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bridge  # noqa: E402

app = FastAPI()
CFG = bridge.load_cfg()
_lock = threading.Lock()

HTML = r"""<!doctype html>
<html lang="ro">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1"/>
  <title>Voice Talk</title>
  <style>
    body{font-family:system-ui,sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem}
    button{font-size:1.2rem;padding:1rem 2rem;border-radius:12px;cursor:pointer}
    .talking{background:#c00;color:#fff}
    #log{white-space:pre-wrap;background:#111;color:#0f0;padding:1rem;border-radius:8px;min-height:120px}
    .row{margin:1rem 0}
  </style>
</head>
<body>
<h1>Voice Talk (browser)</h1>
<div class="row">
  <button id="btn">🎤 Apasă și vorbește</button>
  <span id="status"></span>
</div>
<div class="row"><b>Tu:</b> <span id="you"></span></div>
<div class="row"><b>Agent:</b> <span id="agent"></span></div>
<div class="row"><b>Log:</b></div>
<div id="log"></div>
<script>
const btn=document.getElementById('btn'), st=document.getElementById('status');
const you=document.getElementById('you'), agent=document.getElementById('agent'), logEl=document.getElementById('log');
function log(s){logEl.textContent+=s+'\n';logEl.scrollTop=logEl.scrollHeight}
const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
if(!SR){log('Browserul nu suporta Web Speech API (incearca Chrome/Edge).'); btn.disabled=true}
let rec=null;
btn.onclick=()=>{
  if(rec){try{rec.stop()}catch(e){} return}
  rec=new SR(); rec.lang='ro-RO'; rec.interimResults=false; rec.maxAlternatives=1;
  rec.onstart=()=>{btn.textContent='⏹ Oprește'; btn.classList.add('talking'); st.textContent=' ascult...'; log('--- start ---')}
  rec.onerror=e=>{log('ERR '+e.error); st.textContent=''; btn.textContent='🎤 Apasă și vorbește'; btn.classList.remove('talking'); rec=null}
  rec.onend=()=>{btn.textContent='🎤 Apasă și vorbește'; btn.classList.remove('talking'); st.textContent=''; rec=null}
  rec.onresult=async ev=>{
    const t=ev.results[0][0].transcript||'';
    you.textContent=t; log('Tu: '+t); st.textContent=' trimit...';
    try{
      const r=await fetch('/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:t})});
      const j=await r.json();
      if(j.error){log('API err: '+j.error); agent.textContent='(eroare)'; return}
      agent.textContent=j.reply||'(gol)'; log('Agent: '+(j.reply||'(gol)'));
      if(j.reply && 'speechSynthesis' in window){
        const u=new SpeechSynthesisUtterance(j.reply); u.lang='ro-RO'; speechSynthesis.cancel(); speechSynthesis.speak(u);
      }
    }catch(e){log('fetch err: '+e); agent.textContent='(eroare)'}
    st.textContent='';
  };
  try{rec.start()}catch(e){log('start err '+e)}
};
</script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
def index():
    return HTML

@app.get("/api/status")
def status():
    try:
        return bridge.status(CFG)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post("/api/ask")
async def ask(req: dict):
    text = (req.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "text gol"}, status_code=400)
    try:
        with _lock:
            reply = bridge.run_turn(CFG, text, speak=False, new_session=False)
        return {"ok": True, "reply": reply}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:800]}, status_code=500)

if __name__ == "__main__":
    port = int(os.environ.get("VOICE_WEB_PORT", "8765"))
    print(f"Deschide http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port)
