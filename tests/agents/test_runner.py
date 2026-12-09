import json

import pytest

from handover.access import HOME_DATAPACK, GuardedMeko
from handover.agents.runner import SUBMIT_FINDINGS, Tool, run_agent, STEPS_LEFT_NOTE
from handover.agents.types import AgentContext, Findings
from handover.events import EventLog
from handover.meddb.base import QueryDenied
from handover.meko.budget import BudgetExceeded
from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.ops import MekoOps
from handover.meko.queue import MemoryQueue
from handover.models.base import ModelTurn, ToolCall, ToolSpec
from handover.models.scripted import ScriptedModel

LOGICAL = ["clinical", "pharmacy", "billing", "shared_learnings", "guidelines"]

FLAG = {
    "kind": "interaction", "drugs": ["warfarin", "ibuprofen"], "evidence": "INR 3.4 with NSAID",
    "source": "guideline", "source_ref": "warfarin-nsaids", "severity": "high",
}
FINDINGS = {"flags": [FLAG], "missing_info": ["weight"], "summary": "One high-risk interaction."}


class StubDB:
    def __init__(self):
        self.queries = []

    def query(self, sql, params=()):
        self.queries.append(sql)
        if "forbidden" in sql:
            raise QueryDenied("intake", "access to that table or action is not allowed")
        return [{"drug": "warfarin"}]


class Env:
    pass


@pytest.fixture
def env(tmp_path):
    e = Env()
    e.fake = FakeMeko()
    client = MekoClient("http://fake/mcp", None, transport=e.fake.transport())
    e.ops = MekoOps(client, registry_path=tmp_path / "kb.json", sleep=lambda s: None)
    e.ids = {n: e.ops.ensure_datapack(n) for n in LOGICAL}
    e.log = EventLog(tmp_path / "events.jsonl")
    dp = e.ids[HOME_DATAPACK["intake"]]
    conv = (dp, e.ops.start_conversation(dp, "t/intake", agent_id="intake"))
    e.meko = GuardedMeko(e.ops, "intake", e.ids, e.log, conversation=conv)
    e.db = StubDB()
    e.ctx = AgentContext(
        role="intake", admission_id="A01", conversation=conv, meko=e.meko, db=e.db, log=e.log,
        queue=MemoryQueue(e.ops, e.log), extra_tools=[],
    )
    return e


def sql_tool():
    spec = ToolSpec("sql", "Run a SELECT.", {
        "type": "object", "properties": {"sql": {"type": "string"}},
        "required": ["sql"], "additionalProperties": False,
    })
    return Tool(spec, lambda ctx, args: json.dumps(ctx.db.query(args["sql"])))


def turn(*calls, text="", stop=None, model="scripted"):
    tcs = [ToolCall(f"c{i}-{name}", name, args) for i, (name, args) in enumerate(calls)]
    return ModelTurn(text=text, tool_calls=tcs, input_tokens=10, output_tokens=5, model=model,
                     stop=stop or ("tool_use" if tcs else "end"), raw=None)


def submit(findings=FINDINGS, text="done"):
    return turn((SUBMIT_FINDINGS, findings), text=text)


def results_of(history_entry):
    assert history_entry["role"] == "tool_results"
    return history_entry["results"]


def kinds(env):
    return [e["kind"] for e in env.log.events()]


def final_message(env):
    msgs = env.fake.messages[env.ctx.conversation[1]]
    assert len(msgs) == 1
    return msgs[0]


def test_loop_runs_tools_then_submits(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT drug FROM home_meds"}), text="looking"), submit()])
    res = run_agent(env.ctx, model, "system", "Review A01", [sql_tool()])
    assert res.status == "ok" and res.reason is None
    assert res.tool_calls == 2 and res.steps == 2
    assert isinstance(res.findings, Findings)
    assert res.findings.flags[0].drugs == ["warfarin", "ibuprofen"]
    assert res.findings.flags[0].severity == "high"
    assert res.input_tokens == 20 and res.output_tokens == 10
    assert env.db.queries == ["SELECT drug FROM home_meds"]
    # the tool result went back to the model
    second_call_history = model.seen[1]
    assert results_of(second_call_history[-1]) == [
        {"id": "c0-sql", "content": json.dumps([{"drug": "warfarin"}]), "is_error": False}]
    msg = final_message(env)
    assert msg["agent_id"] == "intake"
    assert msg["output"] == "One high-risk interaction."
    assert "looking" in msg["reasoning"] and "done" in msg["reasoning"]
    meta = json.loads(msg["metadata"])
    assert meta["status"] == "ok" and meta["flags"][0]["kind"] == "interaction"
    assert kinds(env).count("model_turn") == 2
    assert meta["tokens"] == {"input": 20, "output": 10} and meta["recalled"] == []


def test_history_is_append_only(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"})), submit()])
    run_agent(env.ctx, model, "system", "Review A01", [sql_tool()])
    first, second = model.seen
    assert second[: len(first)] == first
    assert first == [{"role": "user", "content": "Review A01"}]


def test_bad_tool_json_twice_marks_incomplete(env):
    bad = turn(("sql", {}), stop="bad_tool_json")
    model = ScriptedModel([bad, bad, submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()])
    assert res.status == "incomplete" and res.reason == "bad_tool_calls"
    assert res.findings is None and res.steps == 2
    assert env.db.queries == []
    meta = json.loads(final_message(env)["metadata"])
    assert meta["status"] == "incomplete" and meta["flags"] == []


def test_one_bad_turn_then_good_turn_recovers(env):
    bad = turn(("sql", {}), stop="bad_tool_json")
    model = ScriptedModel([bad, turn(("sql", {"sql": "SELECT 1"})), bad, submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()])
    assert res.status == "ok"
    err = results_of(model.seen[1][-1])[0]
    assert err["is_error"] and "JSON" in err["content"]


def test_unknown_tool_gets_error_result_and_continues(env):
    model = ScriptedModel([turn(("drop_tables", {"x": 1})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()])
    assert res.status == "ok"
    err = results_of(model.seen[1][-1])[0]
    assert err["is_error"] and "drop_tables" in err["content"]


def test_schema_violation_is_a_bad_call(env):
    model = ScriptedModel([turn(("sql", {"sql": 5})), turn(("sql", {})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()])
    assert res.status == "incomplete" and res.reason == "bad_tool_calls"
    assert env.db.queries == []
    assert "sql" in results_of(model.seen[1][-1])[0]["content"]


def test_invalid_submit_findings_asks_to_resubmit(env):
    broken = {"flags": [{**FLAG, "severity": "catastrophic"}], "missing_info": [], "summary": "x"}
    model = ScriptedModel([submit(broken), submit()])
    res = run_agent(env.ctx, model, "system", "task", [])
    assert res.status == "ok" and res.steps == 2
    err = results_of(model.seen[1][-1])[0]
    assert err["is_error"] and "resubmit" in err["content"].lower()


def test_access_denied_is_returned_to_model(env):
    def search_billing(ctx, args):
        return str(ctx.meko.search("billing", args["q"]))

    spec = ToolSpec("search", "Search a datapack.", {
        "type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"],
        "additionalProperties": False,
    })
    model = ScriptedModel([turn(("search", {"q": "invoice"})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [Tool(spec, search_billing)])
    assert res.status == "ok"
    err = results_of(model.seen[1][-1])[0]
    assert err["is_error"] and "may not read" in err["content"]
    assert "access_denied" in kinds(env)


def test_query_denied_is_returned_to_model(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT * FROM forbidden"})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()])
    assert res.status == "ok"
    err = results_of(model.seen[1][-1])[0]
    assert err["is_error"] and "denied" in err["content"]


def test_handler_crash_is_error_result_and_logged(env):
    def boom(ctx, args):
        raise ZeroDivisionError("nope")

    spec = ToolSpec("boom", "Crash.", {"type": "object", "properties": {}, "required": [],
                                       "additionalProperties": False})
    model = ScriptedModel([turn(("boom", {})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [Tool(spec, boom)])
    assert res.status == "ok"
    assert results_of(model.seen[1][-1])[0]["is_error"]
    crash = [e for e in env.log.events() if e["kind"] == "tool_crashed"]
    assert crash and crash[0]["error_type"] == "ZeroDivisionError"


def test_budget_exceeded_in_tool_stops_agent(env):
    def spend(ctx, args):
        raise BudgetExceeded("memory_add", 8000)

    spec = ToolSpec("remember", "Save.", {"type": "object", "properties": {}, "required": [],
                                          "additionalProperties": False})
    model = ScriptedModel([turn(("remember", {})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [Tool(spec, spend)])
    assert res.status == "incomplete" and res.reason == "budget"
    assert res.steps == 1


def test_refusal_marks_incomplete(env):
    model = ScriptedModel([turn(stop="refusal")])
    res = run_agent(env.ctx, model, "system", "task", [])
    assert res.status == "incomplete" and res.reason == "refusal"


def test_max_steps(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"}))] * 3)
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()], max_steps=3)
    assert res.status == "incomplete" and res.reason == "max_steps" and res.steps == 3


def test_text_only_turn_gets_a_nudge(env):
    model = ScriptedModel([turn(text="I think it is fine."), submit()])
    res = run_agent(env.ctx, model, "system", "task", [])
    assert res.status == "ok"
    nudge = model.seen[1][-1]
    assert nudge["role"] == "user" and SUBMIT_FINDINGS in nudge["content"]


def test_tokens_tracked_per_turn(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"})), turn(("sql", {"sql": "SELECT 2"})), submit()])
    run_agent(env.ctx, model, "system", "task", [sql_tool()])
    usage = env.fake.token_usage
    assert len(usage) == 3
    assert [u["name"] for u in usage] == ["intake-turn-1", "intake-turn-2", "intake-turn-3"]
    assert all(u["conversation_id"] == env.ctx.conversation[1] for u in usage)
    assert usage[0]["input_tokens"] == 10 and usage[0]["output_tokens"] == 5


def test_extra_tools_are_offered(env):
    env.ctx.extra_tools.append(sql_tool())
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"})), submit()])
    res = run_agent(env.ctx, model, "system", "task", [])
    assert res.status == "ok" and env.db.queries == ["SELECT 1"]
    assert {t.name for t in model.tools_seen[0]} == {"sql", SUBMIT_FINDINGS}


def test_scripted_model_raises_when_exhausted():
    m = ScriptedModel([])
    with pytest.raises(RuntimeError):
        m.complete("s", [], [])


def test_submit_schema_is_strict_compatible():
    from handover.agents.runner import SUBMIT_SPEC

    from .conftest import assert_strict

    assert_strict(SUBMIT_SPEC.input_schema)


def test_submit_with_null_source_ref(env):
    f = {**FINDINGS, "flags": [{**FLAG, "source": "own_knowledge", "source_ref": None}]}
    res = run_agent(env.ctx, ScriptedModel([submit(f)]), "system", "task", [])
    assert res.status == "ok" and res.findings.flags[0].source_ref is None


def test_reasoning_from_thinking_goes_to_add_message(env):
    t1 = turn(("sql", {"sql": "SELECT 1"}), text="checking")
    t1.reasoning = "Need the home meds first."
    t2 = submit(text="")
    t2.reasoning = "Warfarin with ibuprofen is a bleeding risk."
    res = run_agent(env.ctx, ScriptedModel([t1, t2]), "system", "task", [sql_tool()])
    assert res.status == "ok"
    r = final_message(env)["reasoning"]
    assert r == "Need the home meds first.\n\nchecking\n\nWarfarin with ibuprofen is a bleeding risk."


def test_reasoning_is_trimmed_keeping_the_end(env):
    from handover.agents.runner import MAX_REASONING_CHARS

    t1 = turn(("sql", {"sql": "SELECT 1"}))
    t1.reasoning = "A" * 5000
    t2 = submit(text="")
    t2.reasoning = "THE END"
    run_agent(env.ctx, ScriptedModel([t1, t2]), "system", "task", [sql_tool()])
    r = final_message(env)["reasoning"]
    assert len(r) == MAX_REASONING_CHARS and r.endswith("THE END") and r.startswith("...")


def test_model_error_when_model_raises(env):
    res = run_agent(env.ctx, ScriptedModel([]), "system", "task", [])
    assert res.status == "incomplete" and res.reason == "model_error" and res.steps == 1
    ev = [e for e in env.log.events() if e["kind"] == "model_error"]
    assert ev and ev[0]["error_type"] == "RuntimeError"
    assert json.loads(final_message(env)["metadata"])["reason"] == "model_error"


def test_budget_exceeded_in_track_tokens_stops_agent(env, monkeypatch):
    def broke(*a, **k):
        raise BudgetExceeded("conversation_turns", 800)

    monkeypatch.setattr(env.ops, "track_tokens", broke)
    res = run_agent(env.ctx, ScriptedModel([submit()]), "system", "task", [])
    assert res.status == "incomplete" and res.reason == "budget"


def test_budget_exceeded_in_final_message_is_incomplete_but_keeps_findings(env, monkeypatch):
    def broke(*a, **k):
        raise BudgetExceeded("conversation_turns", 800)

    monkeypatch.setattr(env.meko, "add_message", broke)
    res = run_agent(env.ctx, ScriptedModel([submit()]), "system", "task", [])
    assert res.status == "incomplete" and res.reason == "budget"
    assert res.findings is not None and res.findings.summary == FINDINGS["summary"]
    assert "final_message_failed" in kinds(env)


def test_meko_error_in_final_message_is_logged_and_ok(env, monkeypatch):
    from handover.meko.client import MekoError

    def boom(*a, **k):
        raise MekoError("conversation_add_message", "server error")

    monkeypatch.setattr(env.meko, "add_message", boom)
    res = run_agent(env.ctx, ScriptedModel([submit()]), "system", "task", [])
    assert res.status == "ok" and res.reason is None
    ev = [e for e in env.log.events() if e["kind"] == "final_message_failed"]
    assert ev and ev[0]["error_type"] == "MekoError"


def test_final_message_is_retried_without_recalled_when_refused(env):
    from handover.meko import fake as fake_mod
    real = env.fake._tool_conversation_add_message
    calls = []

    def flaky(conversation_id, **kw):
        calls.append(kw["metadata"])
        if len(calls) == 1:
            raise fake_mod._ToolError("payload too large")
        return real(conversation_id, **kw)

    env.fake._tool_conversation_add_message = flaky
    env.ctx.recalled.extend({"datapack": "guidelines", "query": str(i), "match_quality": "low", "hits": []}
                            for i in range(15))
    res = run_agent(env.ctx, ScriptedModel([submit()]), "system", "task", [])
    assert res.status == "ok" and len(calls) == 2
    first, second = json.loads(calls[0]), json.loads(calls[1])
    assert [r["query"] for r in first["recalled"]] == [str(i) for i in range(3, 15)]  # the latest 12
    assert "recalled" not in second and second["recalled_dropped"] is True and second["tokens"]
    assert "recalled_dropped" in kinds(env)


def test_final_message_is_sent_without_query_text_when_still_refused(env):
    from handover.meko import fake as fake_mod
    real = env.fake._tool_conversation_add_message
    calls = []

    def strict(conversation_id, **kw):
        calls.append(kw["metadata"])
        if "UNION" in kw["metadata"]:
            raise fake_mod._ToolError("HTTP 403: Forbidden")
        return real(conversation_id, **kw)

    env.fake._tool_conversation_add_message = strict
    union = "SELECT drug FROM home_meds UNION SELECT drug FROM inpatient_orders"
    res = run_agent(env.ctx, ScriptedModel([turn(("sql", {"sql": union})), submit()]), "system", "task", [sql_tool()])
    assert res.status == "ok" and len(calls) == 3
    last = json.loads(calls[2])
    assert last["sql_text_dropped"] is True and last["recalled_dropped"] is True
    assert last["sql"] and all("query" not in c and "n_rows" in c for c in last["sql"])
    assert "sql_text_dropped" in kinds(env) and "final_message_failed" not in kinds(env)


# -- tool calls in the trace (final fix wave) ------------------------------------------------------

def test_tool_call_event_carries_redacted_args_and_clipped_result(env):
    from handover.agents.runner import TOOL_RESULT_CHARS
    big = [{"drug": "x" * 50} for _ in range(100)]
    env.db.query = lambda sql, params=(): big  # type: ignore[method-assign]
    model = ScriptedModel([
        turn(("sql", {"sql": "SELECT drug FROM home_meds -- ask someone@example.com"})), submit()])
    run_agent(env.ctx, model, "system", "task", [sql_tool()])
    (ev,) = [e for e in env.log.events() if e["kind"] == "tool_call" and e["tool"] == "sql"]
    assert ev["admission_id"] == "A01" and ev["role"] == "intake" and ev["is_error"] is False
    assert "someone@example.com" not in ev["args"]["sql"] and ev["args"]["sql"].startswith("SELECT drug")
    assert len(ev["content"]) == TOOL_RESULT_CHARS + 3 and ev["content"].endswith("...")
    assert ev["content"].startswith('[{"drug": "xxx')


def test_final_metadata_lists_the_latest_sql_calls_with_row_counts(env):
    queries = [f"SELECT {i}" for i in range(14)]
    model = ScriptedModel([turn(*[("sql", {"sql": q}) for q in queries]),
                           turn(("sql", {"sql": "SELECT forbidden"})), submit()])
    run_agent(env.ctx, model, "system", "task", [sql_tool()])
    meta = json.loads(final_message(env)["metadata"])
    assert len(meta["sql"]) == 12
    assert meta["sql"][0] == {"query": "SELECT 3", "n_rows": 1}
    last = meta["sql"][-1]
    assert last["query"] == "SELECT forbidden" and last["n_rows"] is None and "QueryDenied" in last["error"]


def test_real_sql_tool_rows_are_counted(env):
    from handover.agents.tools import _sql_tool
    env.db.query = lambda sql, params=(): []  # type: ignore[method-assign]
    model = ScriptedModel([turn(("sql", {"query": "SELECT id FROM admissions"})), submit()])
    run_agent(env.ctx, model, "system", "task", [_sql_tool("intake")])
    meta = json.loads(final_message(env)["metadata"])
    assert meta["sql"] == [{"query": "SELECT id FROM admissions", "n_rows": 0}]


def test_last_steps_warning_is_added_to_the_tool_result(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"}))] * 3 + [submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()], max_steps=5)
    assert res.status == "ok"
    contents = [r["content"] for h in model.seen[-1] if h["role"] == "tool_results" for r in results_of(h)]
    warned = [i for i, c in enumerate(contents) if STEPS_LEFT_NOTE.format(n=2) in c]
    assert warned == [2]  # only after step 3 of 5: two steps left


def test_an_identical_repeat_is_answered_without_running_the_tool_again(env):
    # A model that loops on one call (seen with a local model) must not burn its steps re-running it.
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"}))] * 3 + [submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()], max_steps=8)
    assert res.status == "ok" and env.db.queries == ["SELECT 1"]
    contents = [r["content"] for h in model.seen[-1] if h["role"] == "tool_results" for r in results_of(h)]
    assert "already made this exact call at step 1" in contents[1]
    assert '[{"drug": "warfarin"}]' in contents[1]  # the earlier answer is repeated, so nothing is lost
    assert "already made this exact call at step 1" in contents[2]


def test_the_same_tool_with_other_arguments_still_runs(env):
    model = ScriptedModel([turn(("sql", {"sql": "SELECT 1"})), turn(("sql", {"sql": "SELECT 2"})), submit()])
    run_agent(env.ctx, model, "system", "task", [sql_tool()], max_steps=8)
    assert env.db.queries == ["SELECT 1", "SELECT 2"]


def test_the_last_step_offers_only_submit_findings(env):
    calls = [turn(("sql", {"sql": f"SELECT {i}"})) for i in range(3)]
    model = ScriptedModel(calls + [submit()])
    res = run_agent(env.ctx, model, "system", "task", [sql_tool()], max_steps=4)
    assert res.status == "ok"
    offered = [[t.name for t in tools] for tools in model.tools_seen]
    assert all("sql" in names for names in offered[:3])
    assert offered[3] == [SUBMIT_FINDINGS]
