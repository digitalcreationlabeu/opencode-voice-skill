C:\Users\user\Documents\Default Project"""Gemini Live native audio talk (CLI) - same technique as OpenCode Desktop.

- WebSocket: Gemini Live BidiGenerateContent
- Mic: PCM16 16kHz mono -> realtimeInput.audio
- Speaker: model PCM16 24kHz -> sounddevice playback
- Tool calling: Gemini toolCall -> OpenCode/local tools -> toolResponse

Hotkey UX (handled by bridge.py): F3 toggles talk, F4 toggles mute.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
import time
from typing import Any, Callable

import sounddevice as sd

try:
    import websockets
except Exception:  # pragma: no cover
    websockets = None

from voice_spec import live_instructions, delegator_instructions, tool_declarations

LOG = Callable[[str], None]

_INTERACTIONS_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "interactions.jsonl")

def _ilog(event: str, **data: Any) -> None:
    try:
        os.makedirs(os.path.dirname(_INTERACTIONS_LOG), exist_ok=True)
        row = {"ts": time.strftime('%Y-%m-%d %H:%M:%S'), "epoch": round(time.time(), 3), "event": event, **data}
        with open(_INTERACTIONS_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _log(msg: str) -> None:
    print(msg, flush=True)


class GeminiLiveTalk:
    def __init__(self, *, api_key: str, model: str, tools_handler, log: LOG = _log,
                 input_device=None, on_status: Callable[[str], None] | None = None):
        self.api_key = (api_key or "").strip()
        self.model = model
        self.tools_handler = tools_handler
        self.log = log
        self.input_device = input_device
        self.on_status = on_status or (lambda s: None)

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._muted = threading.Event()
        self._ready = threading.Event()
        self._connected = threading.Event()
        self._lock = threading.Lock()
        self._ws = None
        self._loop: asyncio.AbstractEventLoop | None = None

        # playback state
        self._play_q: "queue.Queue[bytes]" = __import__("queue").Queue()
        self._play_stream = None
        self._playing = False
        self._play_idle_since = 0.0
        self._last_play_audio_at = 0.0

    @property
    def running(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    @property
    def muted(self) -> bool:
        return self._muted.is_set()

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self._stop.clear()
            self._ready.clear()
            self._connected.clear()
            # reset playback state for a fresh session
            try:
                while True:
                    self._play_q.get_nowait()
            except Exception:
                pass
            self._playing = False
            self._play_idle_since = 0.0
            self._last_play_audio_at = 0.0
            self._thread = threading.Thread(target=self._run_thread, name="gemini-live-talk", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        ws = self._ws
        loop = self._loop
        if ws is not None and loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(self._safe_close(ws), loop)
            except Exception:
                pass
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=5)
        self._thread = None

    def toggle_mute(self) -> bool:
        if self._muted.is_set():
            self._muted.clear()
            return False
        self._muted.set()
        return True

    def set_muted(self, v: bool) -> None:
        if v:
            self._muted.set()
        else:
            self._muted.clear()

    async def _safe_close(self, ws) -> None:
        try:
            await ws.close()
        except Exception:
            pass

    def _status(self, s: str) -> None:
        try:
            self.on_status(s)
        except Exception:
            pass

    # --------------------------------------------------------------------- thread
    def _run_thread(self) -> None:
        try:
            asyncio.run(self._run())
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.log(f"[gemini-live] eroare: {e}")
        finally:
            self._connected.clear()
            self._ready.clear()
            self._status("stopped")
            self.log("[gemini-live] oprit")

    async def _run(self) -> None:
        if websockets is None:
            raise RuntimeError("pachetul 'websockets' nu este instalat")
        if not self.api_key:
            raise RuntimeError("Lipsește cheia Gemini API")

        self._loop = asyncio.get_running_loop()
        url = (
            "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta."
            "GenerativeService.BidiGenerateContent?key=" + self.api_key
        )
        self.log("[gemini-live] conectare...")
        self._status("connecting")
        _ilog("connect_start", model=self.model)
        async with websockets.connect(url, max_size=8 * 1024 * 1024, ping_interval=20, ping_timeout=20) as ws:
            self._ws = ws
            self._connected.set()
            self.log("[gemini-live] websocket conectat")
            _ilog("ws_connected")
            await self._send_setup(ws)
            self._ready.set()
            self._status("listening")

            # start mic + playback workers
            mic_task = asyncio.create_task(self._mic_loop(ws))
            play_task = asyncio.create_task(self._playback_loop())
            recv_task = asyncio.create_task(self._recv_loop(ws))
            watchdog = asyncio.create_task(self._watchdog(ws))

            done, pending = await asyncio.wait(
                {mic_task, play_task, recv_task, watchdog},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
            for t in pending:
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
            # drain done exceptions (except cancelled)
            for t in done:
                try:
                    ex = t.exception()
                    if ex and not isinstance(ex, asyncio.CancelledError):
                        self.log(f"[gemini-live] task error: {ex}")
                except (asyncio.CancelledError, Exception):
                    pass

    async def _watchdog(self, ws) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(0.2)
        try:
            await ws.close()
        except Exception:
            pass

    async def _send_setup(self, ws) -> None:
        viewing = self.tools_handler.viewing()
        tail = self.tools_handler.tail_text()
        decls = tool_declarations()
        model_name = self.model.strip()
        if model_name.startswith("models/"):
            model_name = model_name[len("models/"):]
        setup = {
            "setup": {
                "model": f"models/{model_name}",
                "generationConfig": {"responseModalities": ["AUDIO"]},
                "systemInstruction": {
                    "parts": [{"text": f"{live_instructions()}\n{delegator_instructions(viewing, tail)}"}]
                },
                "tools": [{"functionDeclarations": decls}],
                "realtimeInputConfig": {"automaticActivityDetection": {"disabled": False}},
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
            }
        }
        await ws.send(json.dumps(setup))
        self.log(f"[gemini-live] setup trimis (tools={len(decls)})")
        _ilog("setup_sent", tools=len(decls))

    # ----------------------------------------------------------------------- mic
    async def _mic_loop(self, ws) -> None:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=50)

        def callback(indata, frames, time_info, status):
            if self._stop.is_set() or self._muted.is_set():
                return
            # half-duplex: don't send mic while model audio is playing / just played
            now = time.time()
            if self._playing or (now - self._last_play_audio_at) < 0.6:
                return
            try:
                loop.call_soon_threadsafe(q.put_nowait, bytes(indata))
            except Exception:
                pass

        try:
            stream = sd.RawInputStream(
                samplerate=16000,
                channels=1,
                dtype="int16",
                blocksize=1024,
                callback=callback,
                device=self.input_device,
            )
        except Exception as e:
            self.log(f"[gemini-live] microfon indisponibil: {e}")
            self._stop.set()
            return

        with stream:
            self.log("[gemini-live] microfon activ")
            _ilog("mic_active")
            while not self._stop.is_set():
                try:
                    chunk = await asyncio.wait_for(q.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                b64 = base64.b64encode(chunk).decode("ascii")
                msg = {
                    "realtimeInput": {
                        "audio": {
                            "data": b64,
                            "mimeType": "audio/pcm;rate=16000",
                        }
                    }
                }
                try:
                    await ws.send(json.dumps(msg))
                except Exception:
                    break

    # ------------------------------------------------------------------- playback
    async def _playback_loop(self) -> None:
        # play PCM16 24kHz chunks from queue
        try:
            stream = sd.RawOutputStream(samplerate=24000, channels=1, dtype="int16", blocksize=1024)
        except Exception as e:
            self.log(f"[gemini-live] audio out indisponibil: {e}")
            return
        with stream:
            while not self._stop.is_set():
                try:
                    chunk = await asyncio.to_thread(self._play_q.get, True, 0.2)
                except Exception:
                    # queue.Empty from thread get via to_thread raises? handle generically
                    if self._playing:
                        # no more chunks recently
                        if time.time() - self._play_idle_since > 0.3:
                            self._playing = False
                    continue
                if chunk is None:
                    break
                self._playing = True
                self._last_play_audio_at = time.time()
                try:
                    await asyncio.to_thread(stream.write, chunk)
                except Exception:
                    pass
                self._last_play_audio_at = time.time()
                self._play_idle_since = time.time()

    def _enqueue_audio(self, b64: str) -> None:
        try:
            pcm = base64.b64decode(b64)
            if pcm:
                self._play_q.put_nowait(pcm)
                self._playing = True
                self._last_play_audio_at = time.time()
        except Exception:
            pass

    def _clear_audio(self) -> None:
        try:
            while True:
                self._play_q.get_nowait()
        except Exception:
            pass
        self._playing = False

    # -------------------------------------------------------------------- receive
    async def _recv_loop(self, ws) -> None:
        async for raw in ws:
            if self._stop.is_set():
                break
            if isinstance(raw, bytes):
                try:
                    raw = raw.decode("utf-8", "ignore")
                except Exception:
                    continue
            await self._handle_message(ws, raw)

    async def _handle_message(self, ws, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except Exception:
            return
        # debug: log message kinds until we see setupComplete/toolCall
        n = getattr(self, "_dbg_msg_n", 0) + 1
        setattr(self, "_dbg_msg_n", n)
        if n <= 8 or "toolCall" in msg or "tool_call" in msg or "setupComplete" in msg or "setup_complete" in msg:
            keys = list(msg.keys())[:6]
            sc = msg.get("serverContent") or msg.get("server_content") or {}
            extra = []
            if sc.get("turnComplete") or sc.get("turn_complete"): extra.append("turnComplete")
            if sc.get("interrupted"): extra.append("interrupted")
            if sc.get("inputTranscription") or sc.get("input_transcription"): extra.append("inputTx")
            if sc.get("outputTranscription") or sc.get("output_transcription"): extra.append("outputTx")
            mt = sc.get("modelTurn") or sc.get("model_turn") or {}
            if mt.get("parts"): extra.append(f"parts={len(mt.get('parts') or [])}")
            self.log(f"[gemini-live] msg#{n} keys={keys} {' '.join(extra)}".strip())
            _ilog("msg", n=n, keys=keys, extra=extra)

        if msg.get("setupComplete") or msg.get("setup_complete"):
            self.log("[gemini-live] setupComplete (gata de vorbit)")
            self._status("ready")
            _ilog("setup_complete")
            return

        # server content
        sc = msg.get("serverContent") or msg.get("server_content") or {}
        if sc.get("interrupted"):
            self.log("[gemini-live] întrerupt")
            self._clear_audio()
            return

        inp = (sc.get("inputTranscription") or {}).get("text") or (sc.get("input_transcription") or {}).get("text")
        if inp:
            self.tools_handler.note_user_transcript(inp)
            _ilog("user_transcript", text=str(inp)[:300])

        out = (sc.get("outputTranscription") or {}).get("text") or (sc.get("output_transcription") or {}).get("text")
        if out:
            self.tools_handler.note_model_transcript(out)
            _ilog("model_transcript", text=str(out)[:300])

        mt = sc.get("modelTurn") or sc.get("model_turn") or {}
        for part in mt.get("parts", []) or []:
            inline = (part.get("inlineData") or part.get("inline_data") or {}).get("data")
            if inline:
                self._enqueue_audio(inline)

        # tool calls
        tool_call = msg.get("toolCall") or msg.get("tool_call")
        if tool_call:
            fn_calls = tool_call.get("functionCalls") or tool_call.get("function_calls") or []
            if fn_calls:
                setattr(self, "_tool_call_this_turn", True)
                for fc in fn_calls:
                    if (fc.get("name") or "") == "send_message":
                        setattr(self, "_sent_this_turn", True)
                await self._handle_tool_calls(ws, fn_calls)

        # turn complete
        if sc.get("turnComplete") or sc.get("turn_complete"):
            had_tool = bool(getattr(self, "_tool_call_this_turn", False))
            sent_this_turn = bool(getattr(self, "_sent_this_turn", False))
            setattr(self, "_tool_call_this_turn", False)
            setattr(self, "_sent_this_turn", False)
            self.tools_handler.flush_transcripts()
            _ilog("turn_complete", had_tool_call=had_tool)
            # If model spoke an ack but no tool call happened, make it visible.
            pending = (getattr(self.tools_handler, "_model_pending", "") or "").strip().lower()
            tail = " ".join(getattr(self.tools_handler, "_model_tail", [])[-2:]).lower()
            said_ack = any(x in (pending + " " + tail) for x in ["trimit", "sending", "verific", "checking", "procesez", "moment"])
            said_send = any(x in (pending + " " + tail) for x in ["trimit", "am trimis", "sending", "sent"])
            user_tail = " ".join(getattr(self.tools_handler, "_user_tail", [])[-3:]).strip()
            looks_command = len(user_tail) >= 8 and not user_tail.lower().rstrip("?.! ").startswith(("cum ", "ce ", "care ", "de ce", "why", "how", "what"))
            if not had_tool and said_ack:
                self.log("[gemini-live] WARN: modelul a spus ca trimite/verifica dar NU a facut tool call (nimic nu a fost trimis in sesiune)")
            # Fallback: if it claimed it sent something but no send_message tool actually happened, send it.
            if said_send and (not sent_this_turn) and looks_command:
                try:
                    self.log(f"[gemini-live] FALLBACK: trimit automat ultima cerere in sesiune: {user_tail[:180]}")
                    result = await asyncio.to_thread(self.tools_handler.call_tool, "send_message", {"text": user_tail})
                    _ilog("fallback_send", ok=not bool((result or {}).get("error")), result=str(result)[:400])
                    self.log(f"[gemini-live] FALLBACK result: {json.dumps(result, ensure_ascii=False)[:300]}")
                except Exception as e:
                    self.log(f"[gemini-live] FALLBACK error: {e}")

    async def _handle_tool_calls(self, ws, fn_calls: list[dict]) -> None:
        # flush buffered transcripts so user can see what was said before the command
        try:
            self.tools_handler.flush_transcripts()
        except Exception:
            pass
        responses = []
        for fc in fn_calls:
            call_id = fc.get("id") or fc.get("name") or str(time.time())
            name = fc.get("name") or ""
            args = fc.get("args") or {}
            t0 = time.time()
            if name == "send_message":
                txt = (args.get("text") or "").strip()
                self.log(f"[COMANDA SESIUNE] {txt}")
            self.log(f"[gemini-live] toolCall: {name}({json.dumps(args, ensure_ascii=False)[:300]})")
            _ilog("tool_call", name=name, args=args)
            try:
                result = await asyncio.to_thread(self.tools_handler.call_tool, name, args)
            except Exception as e:
                result = {"error": str(e)}
            dt = round((time.time() - t0) * 1000)
            # Gemini expects a response object; keep it JSON-serializable
            if not isinstance(result, dict):
                result = {"output": result}
            self.log(f"[gemini-live] toolResult: {name} ({dt}ms) -> {json.dumps(result, ensure_ascii=False)[:300]}")
            _ilog("tool_result", name=name, ms=dt, ok=not bool(result.get("error")), result=str(result)[:400])
            responses.append({"id": call_id, "name": name, "response": {"output": result}})

        msg = {"toolResponse": {"functionResponses": responses}}
        try:
            await ws.send(json.dumps(msg))
            # small hangover is handled by playback timing; no extra action needed
        except Exception as e:
            self.log(f"[gemini-live] toolResponse send failed: {e}")
