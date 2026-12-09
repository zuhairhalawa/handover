import json

import httpx
import pytest

from handover.meko.budget import CLOUD_LIMITS, TOOL_CATEGORY, BudgetExceeded, BudgetStateError, CallBudget
from handover.meko.client import MekoClient


def test_budget_counts_and_persists(tmp_path):
    b = CallBudget({"context_searches": 2}, tmp_path / "u.json")
    b.check_and_count("context_search")
    b.check_and_count("context_search")
    with pytest.raises(BudgetExceeded) as exc:
        b.check_and_count("context_search")
    assert exc.value.category == "context_searches"
    assert exc.value.limit == 2
    assert CallBudget({"context_searches": 2}, tmp_path / "u.json").usage()["context_searches"] == 2


def test_budget_refuses_before_request_is_sent(tmp_path):
    b = CallBudget({"memory_searches": 1}, tmp_path / "u.json")
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body["method"])
        if body["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "{}"}]}},
        )

    c = MekoClient("https://mcp.test/mcp", "t", transport=httpx.MockTransport(handler), budget=b)
    c.call("memory_search", q="a")
    with pytest.raises(BudgetExceeded):
        c.call("memory_search", q="b")
    assert requests.count("tools/call") == 1


def test_uncategorised_tool_is_free(tmp_path):
    b = CallBudget({"context_searches": 0}, tmp_path / "u.json")
    for _ in range(5):
        b.check_and_count("datapack_list")
    assert b.usage() == {}


def test_tool_categories_and_cloud_limits():
    assert CLOUD_LIMITS == {
        "datapacks": 8,
        "conversation_turns": 800,
        "memory_adds": 8000,
        "memory_searches": 800,
        "knowledge_searches": 800,
        "context_searches": 800,
        "conversations": 800,
    }
    assert TOOL_CATEGORY["conversation_create"] == "conversations"
    assert TOOL_CATEGORY["conversation_add_message"] == "conversation_turns"
    assert TOOL_CATEGORY["selflearning_verify"] == "context_searches"
    assert TOOL_CATEGORY["datapack_create"] == "datapacks"


def test_category_without_limit_is_not_limited(tmp_path):
    b = CallBudget({}, tmp_path / "u.json")
    b.check_and_count("memory_add")
    assert b.usage() == {"memory_adds": 1}


@pytest.mark.parametrize("content", ['{"memory_adds": 3', "[1, 2]", '{"memory_adds": "3"}', '{"memory_adds": -1}', '{"memory_adds": 1.5}', '{"memory_adds": true}'])
def test_invalid_state_file_fails_closed_and_is_untouched(tmp_path, content):
    path = tmp_path / "u.json"
    path.write_text(content)
    with pytest.raises(BudgetStateError) as exc:
        CallBudget({"memory_adds": 10}, path)
    assert exc.value.path == path
    assert path.read_text() == content


def test_persisted_at_limit_state_refuses_fresh(tmp_path):
    path = tmp_path / "u.json"
    path.write_text('{"context_searches": 2}')
    b = CallBudget({"context_searches": 2}, path)
    with pytest.raises(BudgetExceeded):
        b.check_and_count("context_search")


def test_non_utf8_state_file_fails_closed_and_is_untouched(tmp_path):
    path = tmp_path / "u.json"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(BudgetStateError) as exc:
        CallBudget({"memory_adds": 10}, path)
    assert exc.value.path == path
    assert path.read_bytes() == b"\xff\xfe"
