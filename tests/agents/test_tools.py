import json

import pytest

from handover.access import AccessDenied
from handover.agents import tools as T
from handover.agents.runner import SUBMIT_SPEC
from handover.data.catalog import NOTICE
from handover.data.generate import generate
from handover.meddb.base import QueryDenied

from .conftest import assert_strict

ROLES = ["intake", "pharmacist", "discharge", "billing"]


def tool(role, name):
    return next(t for t in T.tools_for(role) if t.spec.name == name)


def call(env, role, name, args, **ctx_kw):
    ctx = env.ctx(role, **ctx_kw)
    return ctx, tool(role, name).handler(ctx, args)


# -- tool lists and schemas -------------------------------------------------------------------

def test_tool_names_per_role():
    names = {r: [t.spec.name for t in T.tools_for(r)] for r in ROLES}
    assert names["intake"] == ["search_context", "sql", "read_notes", "record_intake"]
    assert names["pharmacist"] == ["search_context", "sql", "read_notes"]
    assert names["discharge"] == ["search_context", "sql", "read_notes", "write_summary"]
    assert names["billing"] == ["sql", "code_stay"]


def test_billing_is_not_offered_notes():
    assert "read_notes" not in [t.spec.name for t in T.tools_for("billing")]
    assert "notes" not in tool("billing", "sql").spec.description


@pytest.mark.parametrize("role", ROLES)
def test_every_tool_schema_is_strict_compatible(role):
    for t in T.tools_for(role):
        assert_strict(t.spec.input_schema)
    assert_strict(SUBMIT_SPEC.input_schema)


def test_search_datapack_enum_is_knowledge_the_role_may_read():
    from handover.access import POLICY

    for role in ["intake", "pharmacist", "discharge"]:
        enum = tool(role, "search_context").spec.input_schema["properties"]["datapack"]["enum"]
        assert set(enum) == POLICY[role]["read"] & {"guidelines", "shared_learnings"}
        assert not set(enum) & {"clinical", "pharmacy", "billing"}
    assert "search_context" not in [t.spec.name for t in T.tools_for("billing")]


# -- sql and read_notes ------------------------------------------------------------------------

def test_sql_returns_rows_as_json(role_env):
    _, out = call(role_env, "pharmacist", "sql", {"query": "SELECT drug, dose FROM home_meds WHERE admission_id = 'A08'"})
    rows = json.loads(out)
    assert rows and {"drug", "dose"} <= set(rows[0])


def test_sql_error_names_the_columns_of_the_tables_asked(role_env):
    # "no such column" alone sent a local model round in circles; the answer now says what exists.
    from handover.meddb.base import QueryError
    with pytest.raises(QueryError, match=r"allergies\(patient_id, substance, reaction, recorded_in\)"):
        call(role_env, "intake", "sql", {"query": "SELECT admission_id FROM allergies"})


def test_sql_for_billing_refuses_notes(role_env):
    ctx = role_env.ctx("billing")
    with pytest.raises(QueryDenied):
        tool("billing", "sql").handler(ctx, {"query": "SELECT text FROM notes"})


def test_read_notes_defaults_to_current_admission(role_env):
    _, out = call(role_env, "intake", "read_notes", {"kind": "all"})
    notes = json.loads(out)
    assert notes and {n["admission_id"] for n in notes} == {"A08"}
    _, out = call(role_env, "intake", "read_notes", {"kind": "ed_note"})
    assert {n["kind"] for n in json.loads(out)} == {"ed_note"}


def test_read_notes_all_history_includes_earlier_stay(role_env):
    _, out = call(role_env, "pharmacist", "read_notes", {"kind": "all_history"})
    notes = json.loads(out)
    assert [n["admission_id"] for n in notes][0] == "A02"
    assert {"A02", "A08"} <= {n["admission_id"] for n in notes}
    assert all("admitted_at" in n for n in notes)


def test_read_notes_empty_kind_says_so(role_env):
    ctx = role_env.ctx("intake", admission_id="A99")
    out = tool("intake", "read_notes").handler(ctx, {"kind": "all"})
    assert out.startswith("No notes")


# -- search_context ----------------------------------------------------------------------------

def _seed_guideline(env):
    text = ("Document: warfarin-nsaids\nIllustrative rule.\n\nWarfarin with NSAIDs such as ibuprofen.\n"
            + "padding " * 200)
    env.ops.upload_knowledge(env.ids["guidelines"], "warfarin-nsaids", text, {})


def test_search_context_returns_cited_hits(role_env):
    _seed_guideline(role_env)
    _, out = call(role_env, "pharmacist", "search_context", {"datapack": "guidelines", "query": "warfarin ibuprofen"})
    res = json.loads(out)
    assert res["datapack"] == "guidelines" and res["band"] in ("high", "mid", "low")
    hit = res["hits"][0]
    assert {"id", "source", "score", "text", "document"} <= set(hit)
    assert hit["source"] == "knowledge" and hit["document"] == "warfarin-nsaids"
    assert len(hit["text"]) <= T.MAX_HIT_CHARS + 3 and hit["text"].endswith("...")
    # the search went to the guidelines datapack under the agent's own conversation
    name, args = role_env.fake.calls[-1]
    assert name == "context_search" and args["datapack_id"] == role_env.ids["guidelines"]
    assert args["agent_id"] == "pharmacist"


def test_search_context_gives_no_band_when_meko_returns_none(role_env):
    _seed_guideline(role_env)
    role_env.fake.omit_band = True
    ctx, out = call(role_env, "pharmacist", "search_context", {"datapack": "guidelines", "query": "warfarin ibuprofen"})
    res = json.loads(out)
    assert res["hits"] and "band" not in res
    assert ctx.recalled[-1]["match_quality"] is None


def test_search_context_learning_hit_has_usable_id(role_env):
    ctx = role_env.ctx("intake")
    role_env.ops.add_memory(role_env.ids["shared_learnings"], ctx.conversation[1],
                            "Learning: drug X with drug Y caused a near miss.", {})
    out = tool("intake", "search_context").handler(ctx, {"datapack": "shared_learnings", "query": "drug X"})
    hit = json.loads(out)["hits"][0]
    assert hit["source"] == "memory" and hit["id"].startswith("mem-")


def test_search_context_no_hits(role_env):
    _, out = call(role_env, "intake", "search_context", {"datapack": "guidelines", "query": "zzz"})
    res = json.loads(out)
    assert res["hits"] == [] and "no matching" in res["note"].lower()


def test_search_shared_learnings_refused_in_isolated_arm(role_env):
    ctx = role_env.ctx("intake", shared_enabled=False)
    with pytest.raises(AccessDenied):
        tool("intake", "search_context").handler(ctx, {"datapack": "shared_learnings", "query": "warfarin"})


@pytest.mark.parametrize("datapack", ["clinical", "pharmacy", "billing"])
def test_search_handler_refuses_patient_datapacks(role_env, datapack):
    ctx = role_env.ctx("discharge")
    with pytest.raises(AccessDenied, match="may not search"):
        tool("discharge", "search_context").handler(ctx, {"datapack": datapack, "query": "note"})
    assert not any(n == "context_search" for n, _ in role_env.fake.calls)
    assert any(e["kind"] == "access_denied" and e["action"] == "search" for e in role_env.log.events())


# -- writes ------------------------------------------------------------------------------------

def test_record_intake_queues_memory_in_clinical(role_env):
    args = {
        "medicines": [{"name": "warfarin", "dose": "3 mg", "route": "PO", "frequency": "once daily", "note": ""}],
        "allergies": [{"substance": "penicillin", "reaction": "rash", "source": "ED note"}],
        "problems": ["knee pain"],
    }
    ctx, out = call(role_env, "intake", "record_intake", args)
    assert "recorded" in out.lower()
    ctx.queue.drain()
    mem = list(role_env.fake.memories.values())
    assert len(mem) == 1
    assert mem[0]["datapack_id"] == role_env.ids["clinical"]
    assert "warfarin 3 mg PO once daily" in mem[0]["text"] and "penicillin" in mem[0]["text"]
    assert NOTICE in mem[0]["text"]
    assert mem[0]["metadata"]["kind"] == "intake_record" and mem[0]["metadata"]["admission_id"] == "A08"
    name, a = next(c for c in role_env.fake.calls if c[0] == "memory_add")
    assert a["conversation_id"] == ctx.conversation[1]
    assert a["agent_id"] == "intake"


def test_write_summary_adds_synthetic_line(role_env):
    ctx, out = call(role_env, "discharge", "write_summary", {"markdown": "# Discharge A08\n\nMedicines: none."})
    art = next(iter(role_env.fake.artifacts.values()))
    assert art["filename"] == "discharge-A08.md" and art["content_type"] == "text/markdown"
    assert art["datapack_id"] == role_env.ids["clinical"]
    text = art["content"].decode()
    assert text.startswith("# Discharge A08") and text.rstrip().endswith(NOTICE)
    assert "discharge-A08.md" in out


def test_write_summary_keeps_existing_line_once(role_env):
    call(role_env, "discharge", "write_summary", {"markdown": f"# D\n\n{NOTICE}\n"})
    text = next(iter(role_env.fake.artifacts.values()))["content"].decode()
    assert text.count(NOTICE) == 1


def test_code_stay_writes_billing_memory(role_env):
    ctx, out = call(role_env, "billing", "code_stay", {"codes": ["SYN-ASM", "LOS-3"]})
    ctx.queue.drain()
    mem = list(role_env.fake.memories.values())
    assert len(mem) == 1 and mem[0]["datapack_id"] == role_env.ids["billing"]
    assert "SYN-ASM" in mem[0]["text"] and mem[0]["metadata"]["codes"] == ["SYN-ASM", "LOS-3"]
    assert out == "Recorded 2 billing codes for A08."
    _, a = next(c for c in role_env.fake.calls if c[0] == "memory_add")
    assert a["agent_id"] == "billing" and a["conversation_id"] == ctx.conversation[1]


def test_write_tools_go_through_the_guard(role_env, monkeypatch):
    ctx = role_env.ctx("intake")
    seen = []
    real = ctx.meko.check
    monkeypatch.setattr(ctx.meko, "check", lambda action, dp: (seen.append((action, dp)), real(action, dp))[1])
    tool("intake", "record_intake").handler(ctx, {"medicines": [], "allergies": [], "problems": []})
    assert seen == [("write", "clinical")]


def test_scoped_db_holds_only_one_patient(role_env):
    ctx = role_env.ctx("intake")
    rows = ctx.db.query("SELECT DISTINCT patient_id FROM admissions")
    assert len(rows) == 1
    ds, _ = generate()
    assert len(ds.patients) > 1
