"""Minimal client for the local OpenCode v2 server (no external dependencies).

Discovers the background service (URL + password) from
~/.local/state/opencode/service.json, so it talks to the same server the
`opencode` CLI is already using - same config, same models, same sessions.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Iterator

DEF_STATE = os.path.expanduser(r"~/.local/state/opencode/service.json")


class OpenCodeError(RuntimeError):
    pass


class OpenCodeClient:
    @staticmethod
    def _normalize_url(url: str) -> str:
        url = url.rstrip("/")
        # 0.0.0.0/:: are listen addresses, not client-connect addresses.
        for bad, good in (("://0.0.0.0:", "://127.0.0.1:"), ("://[::]:", "://127.0.0.1:"), ("://:::", "://127.0.0.1:")):
            if bad in url:
                url = url.replace(bad, good)
        return url

    def __init__(self, state_file: str = DEF_STATE, url: str | None = None,
                 password: str | None = None, timeout: float = 120.0):
        if url and password:
            self.url, self.password = self._normalize_url(url), password
        else:
            self.url, self.password = self._discover(state_file)
        self.timeout = timeout

    @classmethod
    def _discover(cls, state_file: str) -> tuple[str, str]:
        url = (os.environ.get("OPENCODE_SERVER_URL") or os.environ.get("OPENCODE_URL") or "").strip()
        password = os.environ.get("OPENCODE_PASSWORD") or os.environ.get("OPENCODE_SERVER_PASSWORD") or ""
        if url and password:
            return cls._normalize_url(url), password
        if not os.path.exists(state_file):
            raise OpenCodeError(
                f"service.json not found at {state_file}. Start opencode once (opencode serve).")
        with open(state_file, encoding="utf-8") as f:
            svc = json.load(f)
        return cls._normalize_url(svc["url"]), svc["password"]

    # ---------------------------------------------------------------- transport
    def _headers(self, sse: bool = False) -> dict:
        tok = base64.b64encode(("opencode:" + self.password).encode()).decode()
        h = {"Authorization": "Basic " + tok}
        if sse:
            h["Accept"] = "text/event-stream"
        else:
            h["Content-Type"] = "application/json"
        return h

    def request(self, path: str, method: str = "GET", body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:400]
            raise OpenCodeError(f"{method} {path} -> HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise OpenCodeError(f"Cannot reach opencode server {self.url}: {e.reason}") from None

    # ------------------------------------------------------------------ helpers
    def health(self) -> bool:
        try:
            self.request("/api/session?limit=1")
            return True
        except OpenCodeError:
            return False

    def default_model(self) -> dict:
        d = self.request("/api/model/default")
        return (d or {}).get("data") or {}

    def find_session_by_title(self, title: str) -> dict | None:
        d = self.request("/api/session?limit=200")
        for s in (d or {}).get("data", []):
            if s.get("title") == title:
                return s
        return None

    def latest_session(self, directory: str | None = None) -> dict | None:
        d = self.request("/api/session?limit=50")
        sessions = (d or {}).get("data", [])
        if directory:
            want = os.path.abspath(directory).lower()
            same_dir = [s for s in sessions if (s.get("directory") or "").lower() == want]
            if same_dir:
                sessions = same_dir
            # else: directory metadata missing on sessions; fall back to overall latest
        if not sessions:
            return None
        # API returns recent first; be defensive and sort by updated time.
        sessions.sort(key=lambda s: ((s.get("time") or {}).get("updated") or 0), reverse=True)
        return sessions[0]

    def ensure_session(self, title: str = "voice-live", directory: str | None = None,
                       session_id: str | None = None, model: dict | None = None,
                       agent: str | None = None) -> dict:
        if session_id in ("latest", "current"):
            found = self.latest_session(directory)
            if found:
                return found
            session_id = None  # fall through to title/create
        if session_id:
            try:
                d = self.request(f"/api/session/{session_id}")
                data = (d or {}).get("data", d)
                if data and data.get("id"):
                    return data
            except OpenCodeError:
                pass  # stale id -> fall back
        found = self.find_session_by_title(title)
        if found:
            return found
        body: dict = {"title": title}
        if directory:
            body["location"] = {"directory": os.path.abspath(directory)}
        if model:
            body["model"] = model
        if agent:
            body["agent"] = agent
        return self.request("/api/session", "POST", body)["data"]

    def set_model(self, session_id: str, model: dict) -> None:
        self.request(f"/api/session/{session_id}/model", "POST", {"model": model})

    # -------------------------------------------------------------------- turns
    def send(self, session_id: str, text: str, message_id: str | None = None) -> dict:
        body: dict = {"text": text, "resume": True}
        if message_id:
            body["id"] = message_id
        return self.request(f"/api/session/{session_id}/prompt", "POST", body)

    def messages(self, session_id: str, limit: int = 20) -> list:
        d = self.request(f"/api/session/{session_id}/message?limit={limit}")
        return (d or {}).get("data", [])

    def last_assistant_text(self, session_id: str, after: float = 0, retries: int = 10) -> str:
        """Last assistant text of the session (retries: the idle event can land
        a few ms before the message row is readable)."""
        for attempt in range(retries):
            for m in self.messages(session_id, 30):
                if m.get("type") != "assistant":
                    continue
                if after and m.get("time", {}).get("created", 0) < after * 1000 - 2000:
                    continue
                parts = [c.get("text", "") for c in m.get("content", [])
                         if c.get("type") == "text"]
                txt = "\n".join(p for p in parts if p).strip()
                if txt:
                    return txt
            if attempt < retries - 1:
                time.sleep(0.25)
        return ""

    def wait_idle(self, session_id: str, timeout: float = 180.0, poll: float = 0.35) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            s = self.request(f"/api/session/{session_id}")
            data = (s or {}).get("data", s)
            busy = (data.get("time") or {}).get("busy") or 0
            updated = (data.get("time") or {}).get("updated") or 0
            if not busy or busy < updated:
                return data
            time.sleep(poll)
        raise TimeoutError(f"session {session_id} still busy after {timeout}s")

    def stream_events(self, types: list[str] | None = None,
                      stop: threading.Event | None = None) -> Iterator[dict]:
        q = ("?" + "&".join("types=" + t for t in types)) if types else ""
        req = urllib.request.Request(self.url + "/api/event" + q, headers=self._headers(sse=True))
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            for raw in r:
                if stop is not None and stop.is_set():
                    return
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    yield json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue

    def _approve_loop(self, session_id: str, stop: threading.Event, decision: str) -> None:
        """Auto-answer permission prompts so a voice command can actually run."""
        while not stop.is_set():
            try:
                reqs = (self.request(f"/api/session/{session_id}/permission") or {}).get("data", [])
                for r in reqs:
                    self.request(f"/api/session/{session_id}/permission/{r['id']}/reply", "POST",
                                 {"decision": decision, "message": "voice bridge auto-approve"})
            except Exception:
                pass
            stop.wait(0.4)

    def wait_reply(self, session_id: str, sent_at: float, timeout: float = 180.0,
                   poll: float = 0.25, known_ids: set | None = None) -> str:
        """Wait for the *new* assistant message produced by the last prompt.

        Matching by timestamp alone is not reliable: a turn that finished a
        second ago still falls inside the window, which made every turn after
        the first return the previous answer. So we track message ids seen
        before the prompt was sent and accept only a brand new assistant text.
        """
        deadline = time.time() + timeout
        known_ids = known_ids or set()
        started = False
        while time.time() < deadline:
            sess = (self.request(f"/api/session/{session_id}") or {}).get("data") or {}
            busy = (sess.get("time") or {}).get("busy") or 0
            if busy and busy >= sent_at * 1000 - 2000:
                started = True
            for m in self.messages(session_id, 30):
                if m.get("type") != "assistant" or m.get("id") in known_ids:
                    continue
                txt = "\n".join(c.get("text", "") for c in m.get("content", [])
                                if c.get("type") == "text").strip()
                finished = m.get("finish") or m.get("outcome") or ""
                if txt and (finished or not started):
                    return txt
            if started and not busy:
                time.sleep(poll)
                for m in self.messages(session_id, 30):
                    if m.get("type") != "assistant" or m.get("id") in known_ids:
                        continue
                    txt = "\n".join(c.get("text", "") for c in m.get("content", [])
                                    if c.get("type") == "text").strip()
                    if txt:
                        return txt
            time.sleep(poll)
        raise TimeoutError(f"no reply in session {session_id} after {timeout}s")

    def ask(self, session_id: str, text: str, on_delta: Callable[[str], None] | None = None,
            timeout: float = 180.0, auto_approve: str | None = None) -> str:
        """Send a prompt and return the final assistant text.

        If on_delta is given, text deltas are streamed while running (SSE), and
        the function still returns the authoritative final message.
        auto_approve: "once" | "always" | "reject" | None - answers tool
        permission requests while the turn runs (needed for real commands).
        """
        sent_at = time.time()
        stop = threading.Event()
        known_ids = {m.get("id") for m in self.messages(session_id, 30) if m.get("id")}
        if auto_approve:
            threading.Thread(target=self._approve_loop,
                             args=(session_id, stop, auto_approve), daemon=True).start()
        try:
            self.send(session_id, text)
            if on_delta is not None:
                self._stream_turn(session_id, sent_at, on_delta, timeout)
            return self.wait_reply(session_id, sent_at, timeout, known_ids=known_ids)
        finally:
            stop.set()

    def _stream_turn(self, session_id: str, sent_at: float,
                     on_delta: Callable[[str], None], timeout: float) -> None:
        stop = threading.Event()
        stop_at = time.time() + timeout

        def run():
            try:
                for ev in self.stream_events(["session.text.delta", "session.text.ended",
                                              "session.execution.succeeded",
                                              "session.execution.failed"], stop):
                    data = ev.get("data") or {}
                    sid = data.get("sessionID") or data.get("aggregateID")
                    if sid != session_id:
                        continue
                    if ev.get("type") == "session.text.delta":
                        delta = data.get("delta") or data.get("text") or ""
                        if delta:
                            on_delta(delta)
                    elif ev.get("type") in ("session.execution.succeeded",
                                            "session.execution.failed"):
                        break
                    if time.time() > stop_at:
                        break
            except Exception:
                pass
            finally:
                stop.set()

        th = threading.Thread(target=run, daemon=True)
        th.start()
        th.join(timeout=timeout + 2)
        stop.set()
