from types import SimpleNamespace as NS

from handover.models.base import ToolSpec
from handover.models.local import LocalModel

SPEC = ToolSpec("sql", "Run a SELECT.", {
    "type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"],
    "additionalProperties": False,
})


class FakeOpenAI:
    def __init__(self, *responses):
        self.calls = []
        self.responses = list(responses)
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def tc(id, name, arguments):
    return NS(id=id, type="function", function=NS(name=name, arguments=arguments))


def response(content=None, tool_calls=None, finish="tool_calls"):
    msg = NS(role="assistant", content=content, tool_calls=tool_calls, refusal=None)
    return NS(choices=[NS(message=msg, finish_reason=finish)], model="qwen-local",
              usage=NS(prompt_tokens=50, completion_tokens=7))


def test_local_parses_tool_calls_and_bad_json():
    good = response("thinking aloud", [tc("call_1", "sql", '{"sql": "SELECT 1"}')])
    bad = response(None, [tc("call_2", "sql", '{"sql": "SELECT 1"')])
    fake = FakeOpenAI(good, bad)
    m = LocalModel("http://localhost:1234/v1", "qwen-local", client=fake)
    history = [{"role": "user", "content": "Review A01"}]

    t = m.complete("You are intake.", history, [SPEC])
    kw = fake.calls[0]
    assert kw["model"] == "qwen-local"
    assert kw["messages"] == [{"role": "system", "content": "You are intake."}, *history]
    assert kw["tools"] == [{"type": "function", "function": {
        "name": "sql", "description": "Run a SELECT.", "parameters": SPEC.input_schema}}]
    assert kw["tool_choice"] == "auto"
    assert t.stop == "tool_use" and t.text == "thinking aloud"
    assert [(c.id, c.name, c.arguments) for c in t.tool_calls] == [("call_1", "sql", {"sql": "SELECT 1"})]
    assert (t.input_tokens, t.output_tokens, t.model) == (50, 7, "qwen-local")

    history.append(m.assistant_message(t))
    history.append(m.tool_results_message([("call_1", "[]", False)]))
    t2 = m.complete("You are intake.", history, [SPEC])
    assert t2.stop == "bad_tool_json"
    assert [c.id for c in t2.tool_calls] == ["call_2"]
    sent = fake.calls[1]["messages"]
    assert sent[2] == {"role": "assistant", "content": "thinking aloud", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "sql", "arguments": '{"sql": "SELECT 1"}'}}]}
    assert sent[3] == {"role": "tool", "tool_call_id": "call_1", "content": "[]"}


def test_local_non_object_arguments_are_bad_json():
    fake = FakeOpenAI(response(None, [tc("c", "sql", '["SELECT 1"]')]))
    t = LocalModel("http://x/v1", "m", client=fake).complete("s", [], [SPEC])
    assert t.stop == "bad_tool_json"


def test_local_error_results_and_stops():
    fake = FakeOpenAI(response("all done", None, finish="stop"), response("cut", None, finish="length"))
    m = LocalModel("http://x/v1", "m", client=fake)
    assert m.complete("s", [], []).stop == "end"
    assert m.complete("s", [], []).stop == "max_tokens"
    msg = m.tool_results_message([("a", "denied", True), ("b", "ok", False)])
    expanded = m._expand([msg])
    assert expanded == [
        {"role": "tool", "tool_call_id": "a", "content": "Error: denied"},
        {"role": "tool", "tool_call_id": "b", "content": "ok"},
    ]


def test_local_reasoning_content():
    r = response("answer", None, finish="stop")
    r.choices[0].message.reasoning_content = "thought about it"
    t = LocalModel("http://x/v1", "m", client=FakeOpenAI(r, response("x", None, finish="stop"))).complete("s", [], [])
    assert t.reasoning == "thought about it"
    t2 = LocalModel("http://x/v1", "m", client=FakeOpenAI(response("x", None, finish="stop"))).complete("s", [], [])
    assert t2.reasoning == ""


def test_default_client_has_an_explicit_timeout_and_two_retries():
    from handover.models.local import LocalModel
    m = LocalModel("http://localhost:1234/v1", "some-model")
    assert m.client.timeout == 180.0 and m.client.max_retries == 2


class FlakyOpenAI(FakeOpenAI):
    """Raises a 400 for the first ``fails`` calls, like LM Studio when a sample does not parse."""

    def __init__(self, fails, *responses):
        super().__init__(*responses)
        self.fails = fails

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fails:
            self.fails -= 1
            import httpx
            import openai
            req = httpx.Request("POST", "http://localhost:1234/v1/chat/completions")
            raise openai.BadRequestError("Error code: 400", response=httpx.Response(400, request=req), body=None)
        return self.responses.pop(0)


def test_local_resamples_after_a_400_from_the_server():
    fake = FlakyOpenAI(2, response("ok", None, finish="stop"))
    t = LocalModel("http://x/v1", "gpt-oss-20b", client=fake).complete("s", [{"role": "user", "content": "u"}], [SPEC])
    assert len(fake.calls) == 3 and t.text == "ok"


def test_local_gives_up_after_three_400s():
    import openai
    import pytest
    fake = FlakyOpenAI(3, response("never"))
    with pytest.raises(openai.BadRequestError):
        LocalModel("http://x/v1", "gpt-oss-20b", client=fake).complete("s", [{"role": "user", "content": "u"}], [SPEC])
    assert len(fake.calls) == 3


def test_max_tokens_is_sent_only_when_set():
    fake = FakeOpenAI(response(content="ok", finish="stop"), response(content="ok", finish="stop"))
    LocalModel("http://x", "m", client=fake).complete("s", [{"role": "user", "content": "hi"}], [])
    LocalModel("http://x", "m", client=fake, max_tokens=256).complete("s", [{"role": "user", "content": "hi"}], [])
    assert "max_tokens" not in fake.calls[0] and fake.calls[1]["max_tokens"] == 256
