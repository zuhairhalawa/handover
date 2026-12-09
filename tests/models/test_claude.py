from types import SimpleNamespace as NS

from handover.models.base import ToolSpec
from handover.models.claude import ClaudeModel

SPEC = ToolSpec("sql", "Run a SELECT.", {
    "type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"],
    "additionalProperties": False,
})


class FakeAnthropic:
    def __init__(self, response):
        self.calls = []
        self.response = response
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def response(content, stop_reason="tool_use"):
    return NS(content=content, stop_reason=stop_reason, stop_details=None, model="claude-opus-5-5",
              usage=NS(input_tokens=120, output_tokens=40))


def test_claude_request_shape():
    content = [
        NS(type="thinking", thinking="", signature="sig"),
        NS(type="text", text="Checking meds."),
        NS(type="tool_use", id="tu_1", name="sql", input={"sql": "SELECT 1"}),
    ]
    fake = FakeAnthropic(response(content))
    m = ClaudeModel(client=fake)
    history = [{"role": "user", "content": "Review A01"}]
    t = m.complete("You are intake.", history, [SPEC])
    kw = fake.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["max_tokens"] == 16000
    assert kw["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert kw["output_config"] == {"effort": "medium"}
    assert kw["tool_choice"] == {"type": "auto"}
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["fallbacks"] == "default"
    assert kw["cache_control"] == {"type": "ephemeral"}
    assert kw["system"] == "You are intake."
    assert kw["messages"] == history
    assert kw["tools"] == [{"name": "sql", "description": "Run a SELECT.", "input_schema": SPEC.input_schema,
                            "strict": True}]
    assert t.stop == "tool_use" and t.text == "Checking meds."
    assert [(c.id, c.name, c.arguments) for c in t.tool_calls] == [("tu_1", "sql", {"sql": "SELECT 1"})]
    assert (t.input_tokens, t.output_tokens, t.model) == (120, 40, "claude-opus-5-5")
    # full content, thinking included, unchanged
    msg = m.assistant_message(t)
    assert msg["role"] == "assistant" and msg["content"] is content


def test_claude_effort_setting():
    fake = FakeAnthropic(response([NS(type="text", text="ok")], stop_reason="end_turn"))
    t = ClaudeModel(effort="high", client=fake).complete("s", [], [])
    assert fake.calls[0]["output_config"] == {"effort": "high"}
    assert t.stop == "end" and t.tool_calls == []


def test_claude_refusal_maps_to_stop_refusal():
    class Exploding(list):
        def __iter__(self):
            raise AssertionError("content read before stop_reason was checked")

    fake = FakeAnthropic(response(Exploding(), stop_reason="refusal"))
    t = ClaudeModel(client=fake).complete("s", [], [SPEC])
    assert t.stop == "refusal" and t.tool_calls == [] and t.text == ""


def test_claude_max_tokens():
    content = [NS(type="tool_use", id="tu_9", name="sql", input={"sql": "SEL"})]
    t = ClaudeModel(client=FakeAnthropic(response(content, stop_reason="max_tokens"))).complete("s", [], [SPEC])
    assert t.stop == "max_tokens"
    assert [c.id for c in t.tool_calls] == ["tu_9"]  # still answered so the history stays valid


def test_claude_tool_results_message():
    m = ClaudeModel(client=FakeAnthropic(None))
    msg = m.tool_results_message([("tu_1", "rows", False), ("tu_2", "Error: denied", True)])
    assert msg == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "tu_1", "content": "rows", "is_error": False},
        {"type": "tool_result", "tool_use_id": "tu_2", "content": "Error: denied", "is_error": True},
    ]}


def test_claude_reasoning_from_thinking_blocks():
    content = [
        NS(type="thinking", thinking="Warfarin plus NSAID raises bleeding risk.", signature="s1"),
        NS(type="thinking", thinking="", signature="s2"),
        NS(type="text", text="Flagging."),
        NS(type="tool_use", id="tu_1", name="sql", input={"sql": "SELECT 1"}),
    ]
    m = ClaudeModel(client=FakeAnthropic(response(content)))
    t = m.complete("s", [], [SPEC])
    assert t.reasoning == "Warfarin plus NSAID raises bleeding risk."
    assert t.text == "Flagging."
    assert m.assistant_message(t)["content"] is content  # replay unchanged


def test_claude_default_client_has_timeout(monkeypatch):
    import anthropic

    seen = {}

    def fake_ctor(**kwargs):
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(anthropic, "Anthropic", fake_ctor)
    ClaudeModel()
    assert seen == {"timeout": 180.0, "max_retries": 2}


def test_claude_counts_cached_tokens_as_input():
    resp = response([NS(type="text", text="ok")], stop_reason="end_turn")
    resp.usage = NS(input_tokens=30, output_tokens=40, cache_read_input_tokens=900, cache_creation_input_tokens=70)
    t = ClaudeModel(client=FakeAnthropic(resp)).complete("s", [], [])
    assert (t.input_tokens, t.cache_read_tokens, t.cache_write_tokens) == (1000, 900, 70)


def test_claude_without_cache_numbers_reports_plain_input():
    t = ClaudeModel(client=FakeAnthropic(response([NS(type="text", text="ok")], stop_reason="end_turn"))).complete("s", [], [])
    assert (t.input_tokens, t.cache_read_tokens, t.cache_write_tokens) == (120, 0, 0)
