import json

import httpx
import pytest

from handover.events import EventLog
from handover.meko.client import MekoClient, MekoError


def rpc(result, id_=1):
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def tool_result(payload, **extra):
    return {"content": [{"type": "text", "text": json.dumps(payload)}], **extra}


class Server:
    """Scripted MCP server over httpx.MockTransport."""

    def __init__(self, call_handler, sse=False):
        self.requests: list[httpx.Request] = []
        self.call_handler = call_handler
        self.sse = sse

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        method = body["method"]
        if method == "initialize":
            return httpx.Response(
                200, json=rpc({"protocolVersion": "2025-06-18"}),
                headers={"mcp-session-id": "s1"},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return httpx.Response(200, json=rpc({"tools": [{"name": "memory_add"}]}))
        return self.call_handler(request, body, self)

    def methods(self):
        return [json.loads(r.content)["method"] for r in self.requests]


def client(server, **kw):
    kw.setdefault("sleep", lambda s: None)
    return MekoClient("https://mcp.test/mcp", "tok", transport=httpx.MockTransport(server), **kw)


def ok_handler(payload):
    return lambda req, body, srv: httpx.Response(200, json=rpc(tool_result(payload)))


def test_client_initializes_session_and_echoes_session_id():
    srv = Server(ok_handler({"a": 1}))
    c = client(srv)
    assert c.call("memory_search", q="x") == {"a": 1}
    assert srv.methods() == ["initialize", "notifications/initialized", "tools/call"]
    assert srv.requests[0].headers.get("mcp-session-id") is None
    assert srv.requests[1].headers["mcp-session-id"] == "s1"
    assert srv.requests[2].headers["mcp-session-id"] == "s1"
    init = json.loads(srv.requests[0].content)["params"]
    assert init["protocolVersion"] == "2025-06-18"
    assert init["clientInfo"]["name"] == "handover-demo"
    call = json.loads(srv.requests[2].content)["params"]
    assert call == {"name": "memory_search", "arguments": {"q": "x"}}
    c.call("memory_search", q="y")
    assert srv.methods().count("initialize") == 1


def test_list_tools():
    srv = Server(ok_handler({}))
    assert client(srv).list_tools() == [{"name": "memory_add"}]


def test_client_parses_sse_body():
    def h(req, body, srv):
        data = json.dumps(rpc(tool_result({"hit": True})))
        return httpx.Response(
            200, text=f"event: message\ndata: {data}\n\n",
            headers={"content-type": "text/event-stream"},
        )
    assert client(Server(h)).call("t") == {"hit": True}


def test_client_prefers_structured_content_then_json_text():
    both = tool_result({"from": "text"}, structuredContent={"from": "structured"})
    c = client(Server(lambda r, b, s: httpx.Response(200, json=rpc(both))))
    assert c.call("t") == {"from": "structured"}

    c = client(Server(ok_handler({"from": "text"})))
    assert c.call("t") == {"from": "text"}

    plain = {"content": [{"type": "text", "text": "not json"}]}
    c = client(Server(lambda r, b, s: httpx.Response(200, json=rpc(plain))))
    assert c.call("t") == {"text": "not json"}


def test_client_retries_429_then_succeeds():
    sleeps = []
    state = {"n": 0}

    def h(req, body, srv):
        state["n"] += 1
        if state["n"] <= 2:
            return httpx.Response(429)
        return httpx.Response(200, json=rpc(tool_result({"ok": 1})))

    srv = Server(h)
    c = client(srv, sleep=sleeps.append)
    assert c.call("t") == {"ok": 1}
    assert srv.methods().count("tools/call") == 3
    assert sleeps == [1, 2]


def test_client_gives_up_after_three_retries():
    srv = Server(lambda r, b, s: httpx.Response(503))
    with pytest.raises(MekoError) as e:
        client(srv).call("t")
    assert e.value.tool == "t"
    assert srv.methods().count("tools/call") == 4


def test_client_raises_mekoerror_on_iserror():
    bad = {"content": [{"type": "text", "text": "boom"}], "isError": True}
    c = client(Server(lambda r, b, s: httpx.Response(200, json=rpc(bad))))
    with pytest.raises(MekoError) as e:
        c.call("memory_add", text="x")
    assert e.value.tool == "memory_add" and "boom" in e.value.message


def test_client_logs_each_call(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    c = client(Server(ok_handler({})), log=log)
    c.call("memory_search", q="x")
    [ev] = log.events()
    assert ev["kind"] == "meko_call" and ev["tool"] == "memory_search"
    assert ev["args"] == {"q": "x"} and ev["ok"] is True and isinstance(ev["ms"], int)


def test_client_logs_failed_call(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    bad = {"content": [{"type": "text", "text": "boom"}], "isError": True}
    c = client(Server(lambda r, b, s: httpx.Response(200, json=rpc(bad))), log=log)
    with pytest.raises(MekoError):
        c.call("t")
    assert log.events()[0]["ok"] is False


def test_client_sends_auth_ua_accept_headers():
    srv = Server(ok_handler({}))
    client(srv).call("t")
    for r in srv.requests:
        assert r.headers["authorization"] == "Bearer tok"
        assert r.headers["user-agent"] == "handover-demo/0.1"
        assert r.headers["accept"] == "application/json, text/event-stream"
        assert r.headers["content-type"].startswith("application/json")


def test_client_omits_auth_without_token():
    srv = Server(ok_handler({}))
    MekoClient("http://x/mcp", None, transport=httpx.MockTransport(srv)).call("t")
    assert all("authorization" not in r.headers for r in srv.requests)


def test_budget_checked_before_send():
    class B:
        def __init__(self): self.seen = []
        def check_and_count(self, tool):
            self.seen.append(tool)
            raise RuntimeError("budget")
    srv = Server(ok_handler({}))
    b = B()
    with pytest.raises(RuntimeError):
        client(srv, budget=b).call("memory_add")
    assert b.seen == ["memory_add"] and srv.requests == []


def wrapped(payload):
    """The real Cloud shape: structuredContent {"result": "<JSON string>"}."""
    return tool_result(payload, structuredContent={"result": json.dumps(payload)})


def test_client_unwraps_result_json_string_dict_and_list():
    for payload in ({"id": "c1"}, [{"datapack_id": "d1"}], {"error": "x", "detail": "y"}):
        c = client(Server(lambda req, body, srv, p=payload: httpx.Response(200, json=rpc(wrapped(p)))))
        assert c.call("t") == payload


def test_client_leaves_non_json_result_string_alone():
    res = tool_result({}, structuredContent={"result": "plain words"})
    c = client(Server(lambda req, body, srv: httpx.Response(200, json=rpc(res))))
    assert c.call("t") == {"result": "plain words"}


def test_client_does_not_unwrap_when_other_keys_present():
    sc = {"result": json.dumps({"a": 1}), "other": 1}
    c = client(Server(lambda req, body, srv: httpx.Response(200, json=rpc(tool_result({}, structuredContent=sc)))))
    assert c.call("t") == sc


# -- transport robustness (final fix wave) -------------------------------------------------------

@pytest.mark.parametrize("exc", [httpx.ConnectError("connection refused"), httpx.ReadTimeout("read timed out"),
                                 httpx.RemoteProtocolError("peer closed")])
def test_transport_errors_become_meko_errors(exc):
    from handover.meko.client import MekoTimeout

    def boom(req, body, srv):
        raise exc

    with pytest.raises(MekoError) as e:
        client(Server(boom)).call("context_search", query="x")
    assert e.value.tool == "context_search" and type(exc).__name__ in str(e.value)
    assert isinstance(e.value, MekoTimeout) == isinstance(exc, httpx.TimeoutException)


def test_transport_error_text_is_redacted():
    def boom(req, body, srv):
        raise httpx.ConnectError("refused for account 3f2b8c1e-5d4a-4e7b-9c60-1a2b3c4d5e6f by a@b.example")

    with pytest.raises(MekoError) as e:
        client(Server(boom)).call("context_search", query="x")
    assert "3f2b8c1e" not in str(e.value) and "a@b.example" not in str(e.value)


@pytest.mark.parametrize("body,ctype", [("{not json", "application/json"),
                                        ("event: message\ndata: {broken\n\n", "text/event-stream"),
                                        ("[1, 2]", "application/json")])
def test_unreadable_bodies_become_meko_errors(body, ctype):
    srv = Server(lambda req, b, s: httpx.Response(200, text=body, headers={"content-type": ctype}))
    with pytest.raises(MekoError) as e:
        client(srv).call("memory_add", text="x")
    assert e.value.tool == "memory_add"


def test_expired_session_reinitializes_and_retries_once():
    state = {"n": 0}

    def handler(req, body, srv):
        state["n"] += 1
        if state["n"] == 2:  # the second call finds the session gone
            return httpx.Response(404, text="session not found")
        return httpx.Response(200, json=rpc(tool_result({"n": state["n"]})))

    srv = Server(handler)
    c = client(srv)
    assert c.call("datapack_list") == {"n": 1}
    assert c.call("datapack_list") == {"n": 3}
    assert srv.methods() == ["initialize", "notifications/initialized", "tools/call", "tools/call",
                             "initialize", "notifications/initialized", "tools/call"]
    assert srv.requests[4].headers.get("mcp-session-id") is None  # the stale id is not resent


def test_session_404_twice_is_a_meko_error_and_404_without_session_is_plain():
    srv = Server(lambda req, b, s: httpx.Response(404, text="gone"))
    with pytest.raises(MekoError) as e:
        client(srv).call("datapack_list")
    assert "404" in str(e.value)
    assert srv.methods().count("initialize") == 2 and srv.methods().count("tools/call") == 2


def test_budget_exceeded_is_not_wrapped(tmp_path):
    from handover.meko.budget import BudgetExceeded, CallBudget
    srv = Server(ok_handler({}))
    c = client(srv, budget=CallBudget({"datapacks": 0}, tmp_path / "u.json"))
    with pytest.raises(BudgetExceeded):
        c.call("datapack_create", name="x")
    assert srv.requests == []
