"""Tool execution for Gemini Live voice (CLI).

Executes the same tool set as OpenCode Desktop voice against the local OpenCode server.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
from typing import Any

from occlient import OpenCodeClient, OpenCodeError


class VoiceTools:
    def __init__(self, cfg: dict, log=lambda m: None):
        self.cfg = cfg
        self.log = log
        self._client: OpenCodeClient | None = None
        self._session: dict | None = None
        self._user_tail: list[str] = []
        self._model_tail: list[str] = []
        self._last_viewing: dict | None = None

    # ------------------------------------------------------------------ client
    def client(self, *, fresh: bool = False) -> OpenCodeClient:
        if fresh:
            self._client = None
        if self._client is None:
            oc = self.cfg.get("opencode", {})
            self._client = OpenCodeClient(state_file=os.path.expanduser(oc.get("state_file", "~/.local/state/opencode/service.json")))
        return self._client

    def _session_mode_latest(self) -> bool:
        oc = self.cfg.get("opencode", {})
        sid = oc.get("session_id")
        return sid in (None, "", "latest", "current")

    def ensure_session(self, *, force_refresh: bool = False) -> dict:
        # If user configured "latest"/"current" (or none), resolve fresh so restarts / session switches work.
        if self._session is not None and not force_refresh and not self._session_mode_latest():
            return self._session
        oc = self.cfg.get("opencode", {})
        try:
            c = self.client()
        except Exception:
            c = self.client(fresh=True)
        ses = c.ensure_session(
            title=oc.get("session_title", "voice-live"),
            directory=oc.get("directory"),
            session_id=oc.get("session_id"),
            model=oc.get("model"),
            agent=oc.get("agent"),
        )
        sid = ses.get("id")
        # Do NOT force a model override here - use the model already set in the current session.
        # Only set model if explicitly configured AND non-empty.
        model = oc.get("model")
        if sid and model and model.get("providerID") and model.get("id"):
            force = oc.get("force_model", False)
            if force:
                try:
                    c.set_model(sid, model)
                except OpenCodeError:
                    pass
        self._session = ses
        # Do not overwrite "latest/current" with a concrete id; keep dynamic for restarts/switches.
        if not self._session_mode_latest():
            self.cfg.setdefault("opencode", {})["session_id"] = sid
        return ses

    def viewing(self) -> dict:
        try:
            ses = self.ensure_session()
            v = {"id": ses.get("id"), "title": ses.get("title") or "voice-live"}
            self._last_viewing = v
            return v
        except Exception:
            return self._last_viewing or {"id": "(none)", "title": "CLI"}

    def tail_text(self) -> str:
        # interleave recent user/model transcript snippets
        lines = []
        n = max(len(self._user_tail), len(self._model_tail))
        for i in range(n):
            if i < len(self._user_tail):
                lines.append(f"User: {self._user_tail[i]}")
            if i < len(self._model_tail):
                lines.append(f"Assistant: {self._model_tail[i]}")
        return "\n".join(lines[-12:])

    def __init___extra(self):
        pass

    def _buf(self, name: str) -> str:
        return getattr(self, name, "")

    def _set_buf(self, name: str, v: str) -> None:
        setattr(self, name, v)

    def note_user_transcript(self, text: str) -> None:
        t = (text or "").strip()
        if not t:
            return
        # keep tail for context
        if self._user_tail and not self._user_tail[-1].endswith(('.', '!', '?')):
            self._user_tail[-1] = (self._user_tail[-1] + " " + t).strip()
        else:
            self._user_tail.append(t)
        self._user_tail[:] = self._user_tail[-20:]
        # buffer for readable logging
        buf = (getattr(self, '_user_pending', '') + ' ' + t).strip()
        setattr(self, '_user_pending', buf)
        if buf.endswith(('.', '!', '?')) or len(buf) >= 60:
            try:
                self.log(f"[tu] {buf}")
            except Exception:
                pass
            setattr(self, '_user_pending', '')

    def note_model_transcript(self, text: str) -> None:
        t = (text or "").strip()
        if not t:
            return
        if self._model_tail and not self._model_tail[-1].endswith(('.', '!', '?')):
            self._model_tail[-1] = (self._model_tail[-1] + " " + t).strip()
        else:
            self._model_tail.append(t)
        self._model_tail[:] = self._model_tail[-20:]
        buf = (getattr(self, '_model_pending', '') + ' ' + t).strip()
        setattr(self, '_model_pending', buf)
        if buf.endswith(('.', '!', '?')) or len(buf) >= 80:
            try:
                self.log(f"[gemini] {buf}")
            except Exception:
                pass
            setattr(self, '_model_pending', '')

    def flush_transcripts(self) -> None:
        for attr, label in (('_user_pending', '[tu]'), ('_model_pending', '[gemini]')):
            buf = (getattr(self, attr, '') or '').strip()
            if buf:
                try:
                    self.log(f"{label} {buf}")
                except Exception:
                    pass
                setattr(self, attr, '')

    # ------------------------------------------------------------------- tools
    def call_tool(self, name: str, args: dict) -> dict:
        try:
            return self._call_tool(name, args or {})
        except OpenCodeError as e:
            msg = str(e)
            # After OpenCode restart service.json/port/session may change; retry once fresh.
            if any(x in msg.lower() for x in ["cannot reach", "connection", "refused", "http 401", "http 404", "no active session", "service.json"]):
                try:
                    self._client = None
                    self._session = None
                    return self._call_tool(name, args or {})
                except Exception as e2:
                    return {"error": str(e2)}
            return {"error": msg}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def _session_id(self, args: dict) -> str:
        sid = args.get("session_id")
        if sid:
            return sid
        return self.ensure_session().get("id")

    def _call_tool(self, name: str, args: dict) -> dict:
        c = self.client()
        sid = None

        if name == "list_sessions":
            limit = int(args.get("limit") or 15)
            data = (c.request(f"/api/session?limit={limit}") or {}).get("data", [])
            out = []
            for s in data:
                out.append({
                    "id": s.get("id"),
                    "title": s.get("title") or s.get("id"),
                    "directory": s.get("directory"),
                    "busy": bool((s.get("time") or {}).get("busy")),
                })
            return {"sessions": out}

        if name == "search_sessions":
            query = (args.get("query") or "").strip().lower()
            if not query:
                return {"error": "query required"}
            limit = int(args.get("limit") or 8)
            data = (c.request("/api/session?limit=100") or {}).get("data", [])
            terms = [t for t in query.split() if t]
            scored = []
            for s in data:
                hay = ((s.get("title") or "") + " " + (s.get("directory") or "")).lower()
                score = sum(1 for t in terms if t in hay)
                if score:
                    scored.append((score, s.get("time", {}).get("updated", 0), s))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            return {"sessions": [{"id": s.get("id"), "title": s.get("title") or s.get("id"), "directory": s.get("directory")} for _,__,s in scored[:limit]]}

        if name == "read_session":
            sid = self._session_id(args)
            limit = int(args.get("limit") or 20)
            sess = (c.request(f"/api/session/{sid}") or {}).get("data") or {}
            msgs = c.messages(sid, limit=limit)
            items = []
            for m in msgs[-limit:]:
                role = m.get("type") or m.get("role")
                text = "\n".join(p.get("text","") for p in m.get("content",[]) if p.get("type") == "text").strip()
                if text:
                    if len(text) > 400:
                        text = text[:400] + "..."
                    items.append({"role": role, "text": text, "id": m.get("id")})
            busy = bool((sess.get("time") or {}).get("busy"))
            out = {"session": {"id": sess.get("id"), "title": sess.get("title"), "busy": busy}, "messages": items}
            if busy:
                out["note"] = "Session is currently processing. You can still call send_message; it will be admitted/queued."
            return out

        if name == "wait_for_session":
            sid = self._session_id(args)
            try:
                c.wait_idle(sid, timeout=90, poll=0.5)
            except Exception as e:
                return {"error": str(e), "session_id": sid}
            # return latest assistant reply
            msgs = c.messages(sid, limit=20)
            for m in reversed(msgs):
                if m.get("type") == "assistant":
                    text = "\n".join(p.get("text","") for p in m.get("content",[]) if p.get("type") == "text").strip()
                    if text:
                        return {"session_id": sid, "status": "idle", "reply": text[:800]}
            return {"session_id": sid, "status": "idle", "reply": ""}

        if name == "create_session":
            directory = args.get("directory")
            if not directory:
                return {"error": "directory required"}
            body = {"location": {"directory": os.path.abspath(directory)}}
            if args.get("title"):
                body["title"] = args["title"]
            data = c.request("/api/session", "POST", body)
            ses = (data or {}).get("data") or data or {}
            return {"session_id": ses.get("id"), "title": ses.get("title")}

        if name == "send_message":
            text = (args.get("text") or "").strip()
            if not text:
                return {"error": "text required"}
            sid = self._session_id(args)
            # send as prompt (steer). Use existing ask/send mechanism? send() is fire+forget.
            c.send(sid, text)
            sess = (c.request(f"/api/session/{sid}") or {}).get("data") or {}
            title = sess.get("title") or sid
            return {"session_id": sid, "title": title, "admitted": True, "status": "Work admitted; its reply will be announced."}

        if name == "open_session":
            sid = args.get("session_id")
            if not sid:
                return {"error": "session_id required"}
            sess = (c.request(f"/api/session/{sid}") or {}).get("data")
            if not sess:
                return {"error": "No session with that ID. The screen did not move."}
            self._session = sess
            self.cfg.setdefault("opencode", {})["session_id"] = sess.get("id")
            return {"opened": sess.get("title") or sess.get("id"), "session_id": sess.get("id")}

        if name == "interrupt_session":
            sid = self._session_id(args)
            try:
                c.request(f"/api/session/{sid}/interrupt", "POST", {})
            except OpenCodeError:
                # some versions use abort
                try:
                    c.request(f"/api/session/{sid}/abort", "POST", {})
                except OpenCodeError as e:
                    return {"error": str(e)}
            return {"interrupted": sid}

        if name == "list_models":
            sid = self._session_id(args)
            sess = (c.request(f"/api/session/{sid}") or {}).get("data") or {}
            directory = sess.get("directory") or self.cfg.get("opencode", {}).get("directory")
            try:
                if directory:
                    q = urllib.parse.quote(str(directory), safe="")
                    data = c.request(f"/api/model?directory={q}")
                else:
                    data = c.request("/api/model")
            except OpenCodeError:
                data = c.request("/api/model")
            models = (data or {}).get("data") or data or []
            if isinstance(models, dict):
                models = models.get("models") or []
            query = (args.get("query") or "").lower().strip()
            limit = int(args.get("limit") or 20)
            out = []
            for m in models:
                if not isinstance(m, dict):
                    continue
                mid = f"{m.get('providerID') or m.get('provider')}/{m.get('id') or m.get('modelID')}"
                name = m.get("name") or m.get("id") or mid
                hay = (mid + " " + name).lower()
                if query and query not in hay:
                    continue
                out.append({"id": mid, "name": name, "provider": m.get("providerID") or m.get("provider"), "variants": (m.get("variants") or [])})
                if len(out) >= limit:
                    break
            current = sess.get("model")
            return {"session": sess.get("title") or sid, "models": out, "current": current}

        if name == "switch_model":
            wanted = (args.get("model") or "").strip()
            if not wanted:
                return {"error": "model required"}
            sid = self._session_id(args)
            # accept provider/model
            parts = wanted.split("/", 1)
            if len(parts) == 2:
                model = {"providerID": parts[0], "id": parts[1]}
            else:
                model = {"id": wanted}
            if args.get("variant"):
                model["variant"] = args["variant"]
            c.set_model(sid, model)
            return {"switched_to": wanted, "session_id": sid}

        return {"error": f"Unknown tool: {name}"}
