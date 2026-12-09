"""Minimal Meko MCP client: JSON-RPC 2.0 over streamable HTTP (JSON or SSE replies)."""
from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING, Callable

import httpx

from handover.meko.redact import redact

if TYPE_CHECKING:
    from handover.meko.budget import CallBudget
    from handover.events import EventLog

PROTOCOL_VERSION = "2025-06-18"
RETRY_STATUSES = (429, 503)
# Arguments never written to the event log: credentials, and the caller's own IP allow-list (AMP).
SECRET_ARGS = frozenset({"password", "allowed_cidrs"})
BACKOFF = (1, 2, 4)


class MekoError(Exception):
    def __init__(self, tool: str, message: str):
        message = redact(message)
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message


class MekoTimeout(MekoError):
    """The HTTP request timed out (the server may still have acted on it)."""


class _SessionExpired(Exception):
    """HTTP 404 on a request that carried a session id: the server forgot the session."""


class MekoClient:
    def __init__(
        self,
        url: str,
        token: str | None,
        *,
        transport: httpx.BaseTransport | None = None,
        log: "EventLog | None" = None,
        budget: "CallBudget | None" = None,
        user_agent: str = "handover-demo/0.1",
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.url = url
        self.token = token
        self.log = log
        self.budget = budget
        self.user_agent = user_agent
        self._sleep = sleep
        self._http = httpx.Client(transport=transport, timeout=120.0)
        self._session_id: str | None = None
        self._next_id = 0
        self._initialized = False
        self._id_lock = threading.Lock()
        self._init_lock = threading.Lock()

    # -- transport ---------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        h = {
            "User-Agent": self.user_agent,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    def _post(self, tool: str, body: dict, *, timeout: float | None = None, retry: bool = True) -> httpx.Response:
        """POST one JSON-RPC body. Transport failures become MekoError (MekoTimeout for timeouts); HTTP 404
        while a session id is set raises _SessionExpired so the caller can re-initialize once."""
        attempt = 0
        extra = {"timeout": timeout} if timeout is not None else {}
        while True:
            had_session = self._session_id is not None
            try:
                resp = self._http.post(self.url, json=body, headers=self._headers(), **extra)
            except httpx.TimeoutException as e:
                raise MekoTimeout(tool, f"{type(e).__name__}: {e}") from None
            except httpx.HTTPError as e:
                raise MekoError(tool, f"{type(e).__name__}: {e}") from None
            if retry and resp.status_code in RETRY_STATUSES and attempt < len(BACKOFF):
                self._sleep(BACKOFF[attempt])
                attempt += 1
                continue
            if resp.status_code == 404 and had_session:
                raise _SessionExpired()
            if resp.status_code >= 400:
                raise MekoError(tool, f"HTTP {resp.status_code}: {resp.text[:200]}")
            return resp

    @staticmethod
    def _parse_body(resp: httpx.Response) -> dict | None:
        text = resp.text.strip()
        if not text:
            return None
        if "text/event-stream" in resp.headers.get("content-type", "") or text.startswith(
            ("event:", "data:")
        ):
            last = None
            for line in text.splitlines():
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload:
                        last = json.loads(payload)
            return last
        return json.loads(text)

    def _rpc(self, tool: str, method: str, params: dict | None = None, *, timeout: float | None = None,
             retry: bool = True) -> dict:
        with self._id_lock:
            self._next_id += 1
            rid = self._next_id
        body = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            body["params"] = params
        resp = self._post(tool, body, timeout=timeout, retry=retry)
        if sid := resp.headers.get("mcp-session-id"):
            self._session_id = sid
        try:
            msg = self._parse_body(resp)
        except (ValueError, httpx.HTTPError) as e:  # JSONDecodeError is a ValueError; a broken stream is an HTTPError
            raise MekoError(tool, f"unreadable response body: {type(e).__name__}: {str(e)[:200]}") from None
        if msg is None:
            raise MekoError(tool, "empty response")
        if not isinstance(msg, dict):
            raise MekoError(tool, f"unexpected response: {type(msg).__name__}")
        if "error" in msg:
            err = msg["error"]
            raise MekoError(tool, err.get("message", str(err)) if isinstance(err, dict) else str(err))
        return msg.get("result", {})

    def _reset_session(self) -> None:
        with self._init_lock:
            self._initialized = False
            self._session_id = None

    def _session_rpc(self, tool: str, method: str, params: dict | None = None, **kw) -> dict:
        """``_rpc`` after initializing; on an expired session (HTTP 404) re-initialize and retry once."""
        self._ensure_initialized()
        try:
            return self._rpc(tool, method, params, **kw)
        except _SessionExpired:
            self._reset_session()
        self._ensure_initialized()
        try:
            return self._rpc(tool, method, params, **kw)
        except _SessionExpired:
            raise MekoError(tool, "HTTP 404: session not found, also after re-initializing") from None

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            self._initialize_locked()

    def _initialize_locked(self) -> None:
        if self._initialized:
            return
        try:
            self._session_id = None  # a fresh session; never send a stale id with initialize
            self._rpc(
                "initialize",
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "handover-demo", "version": "0.1"},
                },
            )
            self._post(
                "initialize",
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except _SessionExpired:
            raise MekoError("initialize", "HTTP 404: the server did not accept the new session") from None
        self._initialized = True

    # -- public ------------------------------------------------------------
    def list_tools(self) -> list[dict]:
        return self._session_rpc("tools/list", "tools/list", {}).get("tools", [])

    def call(self, tool: str, *, _timeout: float | None = None, _retry: bool = True, **args) -> dict | list:
        """Call one tool. ``_timeout`` overrides the HTTP timeout (seconds) for this call; ``_retry=False``
        sends it once even on 429/503 (for non-idempotent tools). Neither is sent to Meko."""
        if self.budget is not None:
            self.budget.check_and_count(tool)
        start = time.monotonic()
        ok = False
        try:
            result = self._session_rpc(tool, "tools/call", {"name": tool, "arguments": args}, timeout=_timeout,
                                       retry=_retry)
            parsed = self._extract(tool, result)
            ok = True
            return parsed
        finally:
            if self.log is not None:
                self.log.record(
                    "meko_call",
                    tool=tool,
                    args={k: ("<redacted>" if k in SECRET_ARGS else v) for k, v in args.items()},
                    ok=ok,
                    ms=int((time.monotonic() - start) * 1000),
                )

    @staticmethod
    def _unwrap(payload):
        """Cloud wraps every tool result as {"result": "<JSON string>"}; decode it."""
        if isinstance(payload, dict) and set(payload) == {"result"} and isinstance(payload["result"], str):
            try:
                return json.loads(payload["result"])
            except json.JSONDecodeError:
                return payload
        return payload

    @classmethod
    def _extract(cls, tool: str, result: dict) -> dict | list:
        content = result.get("content") or []
        text = content[0].get("text", "") if content else ""
        if result.get("isError"):
            raise MekoError(tool, text or "tool returned isError")
        sc = result.get("structuredContent")
        if sc:
            return cls._unwrap(sc)
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return cls._unwrap(parsed)
            return {"result": parsed}
        except (json.JSONDecodeError, TypeError):
            return {"text": text}
