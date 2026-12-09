import re

import pytest

from handover.agents import tools as T
from handover.agents.runner import SUBMIT_FINDINGS, run_agent
from handover.agents.types import Findings, Flag
from handover.data.catalog import DRUGS, NOTICE
from handover.models.base import ModelTurn, ToolCall
from handover.models.scripted import ScriptedModel

ROLES = ["intake", "pharmacist", "discharge", "billing"]


def flag(**kw):
    base = dict(kind="interaction", drugs=["warfarin", "ibuprofen"], evidence="ibuprofen 400 mg charted with warfarin",
                source="guideline", source_ref="warfarin-nsaids", severity="high")
    return Flag(**{**base, **kw})


UPSTREAM = {
    "intake": Findings([flag(kind="allergy", drugs=["co-amoxiclav"], evidence="ED note: penicillin rash",
                             source="own_knowledge", source_ref=None)], ["weight"], "Intake done."),
    "pharmacist": Findings([flag()], [], "One interaction."),
}


# -- prompts -----------------------------------------------------------------------------------

@pytest.mark.parametrize("role", ROLES)
def test_prompt_exists_and_is_short(role):
    text = T.system_prompt(role)
    assert 10 < len(text.splitlines()) < 60
    assert max(len(line) for line in text.splitlines()) <= 100
    assert NOTICE in text
    assert "submit_findings" in text


@pytest.mark.parametrize("role", ["intake", "pharmacist", "discharge"])
def test_clinical_prompts_explain_sources(role):
    text = T.system_prompt(role)
    for word in ("source_ref", "own_knowledge", "learning", "guideline", "shared_learnings",
                 "only this patient's records"):
        assert word in text, word


def test_billing_prompt_is_about_coding_not_notes():
    text = T.system_prompt("billing")
    assert "code_stay" in text and "procedures" in text
    assert "read_notes" not in text and "search_context" not in text
    assert "other patients" not in text and "similar stays" not in text
    assert "source_ref" in text


@pytest.mark.parametrize("role", ROLES)
def test_prompts_do_not_leak_planted_items(role):
    text = T.system_prompt(role).lower()
    local_brands = [name for name, (_, _, local) in DRUGS.items() if local]
    for word in local_brands + ["ground truth", "planted", "pattern_id", "hospital_specific",
                                "local supply item", "not repeated", "earlier stay", "not in the drugs catalog",
                                "no generic", "local", "all_history"]:
        assert word.lower() not in text, word
    # no specific drug names at all: prompts must not hint at a danger
    for name in DRUGS:
        assert not re.search(rf"\b{re.escape(name.lower())}\b", text), name


# -- task_for ----------------------------------------------------------------------------------

def test_discharge_task_includes_upstream_flags():
    text = T.task_for("discharge", "A08", UPSTREAM)
    assert "A08" in text
    assert "pharmacist" in text and "warfarin, ibuprofen" in text
    assert "ibuprofen 400 mg charted with warfarin" in text
    assert "guideline: warfarin-nsaids" in text
    assert "co-amoxiclav" in text and "own_knowledge" in text


def test_pharmacist_task_includes_intake_only():
    text = T.task_for("pharmacist", "A08", UPSTREAM)
    assert "co-amoxiclav" in text and "One interaction." not in text


def test_billing_task_gets_no_clinical_upstream():
    text = T.task_for("billing", "A08", UPSTREAM)
    assert "A08" in text
    assert "warfarin" not in text and "penicillin" not in text


def test_task_handles_missing_upstream():
    text = T.task_for("discharge", "A08", {"intake": None})
    assert "intake" in text and "no findings" in text.lower()
    assert "A08" in T.task_for("intake", "A08", {})


# -- a scripted loop with the real tools -------------------------------------------------------

def _turn(*calls):
    tcs = [ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(calls)]
    return ModelTurn(text="", tool_calls=tcs, input_tokens=1, output_tokens=1, model="scripted",
                     stop="tool_use" if tcs else "end")


def test_discharge_loop_with_real_tools(role_env):
    ctx = role_env.ctx("discharge")
    findings = {"flags": [], "missing_info": [], "summary": "Summary written."}
    model = ScriptedModel([
        _turn(("read_notes", {"kind": "all"}),
              ("sql", {"query": "SELECT drug FROM inpatient_orders WHERE admission_id = 'A08'"})),
        _turn(("write_summary", {"markdown": "# Discharge A08"})),
        _turn((SUBMIT_FINDINGS, findings)),
    ])
    res = run_agent(ctx, model, T.system_prompt("discharge"), T.task_for("discharge", "A08", UPSTREAM),
                    T.tools_for("discharge"))
    assert res.status == "ok", res
    assert all(not r["is_error"] for r in model.seen[1][-1]["results"])
    assert {t.name for t in model.tools_seen[0]} == {"search_context", "sql", "read_notes", "write_summary",
                                                     SUBMIT_FINDINGS}
    assert any(a["filename"] == "discharge-A08.md" for a in role_env.fake.artifacts.values())


def test_isolated_arm_learning_search_is_a_tool_error(role_env):
    ctx = role_env.ctx("pharmacist", shared_enabled=False)
    model = ScriptedModel([
        _turn(("search_context", {"datapack": "shared_learnings", "query": "warfarin"})),
        _turn((SUBMIT_FINDINGS, {"flags": [], "missing_info": [], "summary": "x"})),
    ])
    res = run_agent(ctx, model, T.system_prompt("pharmacist"), T.task_for("pharmacist", "A08", {}),
                    T.tools_for("pharmacist"))
    assert res.status == "ok"
    err = model.seen[1][-1]["results"][0]
    assert err["is_error"] and "AccessDenied" in err["content"]


def test_search_results_are_recorded_in_the_final_message(role_env):
    import json
    ctx = role_env.ctx("pharmacist")
    role_env.ops.upload_knowledge(role_env.ids["guidelines"], "warfarin-nsaids",
                                  "Document: warfarin-nsaids\nWarfarin with ibuprofen raises bleeding risk.", {})
    model = ScriptedModel([
        _turn(("search_context", {"datapack": "guidelines", "query": "warfarin ibuprofen"})),
        _turn((SUBMIT_FINDINGS, {"flags": [], "missing_info": [], "summary": "x"})),
    ])
    run_agent(ctx, model, T.system_prompt("pharmacist"), T.task_for("pharmacist", "A08", {}),
              T.tools_for("pharmacist"))
    msg = role_env.fake.messages[ctx.conversation[1]][-1]
    meta = json.loads(msg["metadata"])
    (rec,) = meta["recalled"]
    assert rec["datapack"] == "guidelines" and rec["query"] == "warfarin ibuprofen"
    assert rec["match_quality"] in ("high", "mid", "low")
    hit = rec["hits"][0]
    assert hit["doc"] == "warfarin-nsaids" and set(hit) == {"id", "doc", "document_id", "source", "score", "text"}
    assert len(hit["text"]) <= 200 and len(rec["hits"]) <= 8
    assert meta["tokens"] == {"input": 2, "output": 2}
