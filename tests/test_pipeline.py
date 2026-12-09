"""Pipeline tests on the fake stack: FakeMeko (+ fake S3), ScriptedModel per role, SQLite. Synthetic data."""
from __future__ import annotations

import json
import sqlite3

import httpx
import pytest

from handover import pipeline as P
from handover.agents.types import AgentResult, Findings, Flag
from handover.data.generate import generate
from handover.events import EventLog
from handover.learning import Ledger, ScriptedReviewer
from handover.meko.budget import CallBudget
from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.ops import MekoOps
from handover.meko.queue import MemoryQueue
from handover.models.base import ModelTurn, ToolCall
from handover.models.scripted import ScriptedModel
from handover.pipeline_scope import scope_tables, sqlite_scoper

ROLES = ("intake", "pharmacist", "discharge", "billing")
EVIDENCE = "Home list has warfarin 5 mg daily and ibuprofen 400 mg three times daily."


def make_ops(tmp_path, fake, registry="kb.json", budget=None) -> MekoOps:
    client = MekoClient("http://fake/mcp", None, transport=fake.transport(), budget=budget)
    return MekoOps(client, registry_path=tmp_path / registry, sleep=lambda s: None,
                   http=httpx.Client(transport=fake.transport()))


def turn(*calls) -> ModelTurn:
    tcs = [ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(calls)]
    return ModelTurn(text="", tool_calls=tcs, input_tokens=3, output_tokens=2, model="scripted",
                     stop="tool_use" if tcs else "end")


def submit(*flags) -> ModelTurn:
    return turn(("submit_findings", {"flags": list(flags), "missing_info": [], "summary": "Done."}))


def flag(source="own_knowledge", source_ref=None, **kw) -> dict:
    d = dict(kind="warfarin_nsaid", drugs=["Warfarin", "Ibuprofen"], evidence=EVIDENCE, source=source,
             source_ref=source_ref, severity="high",
             lesson="This hospital keeps warfarin patients off ibuprofen on every ward.")
    d.update(kw)
    return d


def plain(n: int) -> dict[str, ScriptedModel]:
    """Every role submits empty findings for n patients."""
    return {r: ScriptedModel([submit() for _ in range(n)]) for r in ROLES}


class World:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.dataset, _ = generate()
        self.fake = FakeMeko()
        self.ops = make_ops(tmp_path, self.fake)

    def env(self, arm="shared", models=None, ops=None, billing_ops=None,
            run_id="r1") -> P.RunEnv:
        ops = ops or self.ops
        prefix = f"{run_id}-{arm}"
        ids = P.seed(self.ops, None, self.dataset, prefix, billing_ops=billing_ops)
        out = self.tmp_path / run_id / arm
        log = EventLog(out / "events.jsonl")
        names = {d["name"] for d in self.ops.list_knowledge(ids["guidelines"])}
        env = P.RunEnv(
            run_id=run_id, arm=arm, ops=ops, billing_ops=billing_ops, ids=ids,
            scoped_db=sqlite_scoper(self.dataset.tables(), out / "db"),
            model=models or plain(4), reviewer=None,  # set below: the reviewer reads the ledger
            ledger=Ledger(out / "ledger.json"), log=log, queue=MemoryQueue(ops, log), out_dir=out,
        )
        env.reviewer = ScriptedReviewer(names, env.ledger)
        return env


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def results_lines(env) -> list[dict]:
    return [json.loads(x) for x in (env.out_dir / "results.jsonl").read_text().splitlines() if x.strip()]


# -- seed ----------------------------------------------------------------------------------------

def test_seed_twice_creates_nothing_new(world):
    ids1 = P.seed(world.ops, None, world.dataset, "p")
    uploads = len(world.fake.s3_posts)
    ids2 = P.seed(world.ops, None, world.dataset, "p")
    names = [c for c, _ in world.fake.calls]
    assert names.count("datapack_create") == 5
    assert ids1 == ids2 and set(ids1) == {"clinical", "pharmacy", "billing", "shared_learnings", "guidelines"}
    assert sorted(world.fake.datapacks) == sorted(
        ["p-clinical", "p-pharmacy", "p-billing", "p-shared-learnings", "p-guidelines"])
    guideline_count = len(P.guideline_docs())
    assert guideline_count >= 5
    assert uploads == guideline_count == len(world.fake.s3_posts)
    assert names.count("knowledgebase_upload_document") == guideline_count
    # nothing patient-specific goes to Meko at seed time
    assert not world.fake.memories and not world.fake.artifacts
    assert {c["title"] for c in world.fake.conversations.values()} == {"handover-control"}
    assert all(d["datapack_id"] == ids1["guidelines"] for d in world.fake.knowledge.values())


def test_seed_loads_the_full_db_when_given(world):
    from handover.meddb.sqlite import SQLiteMedDB
    db = SQLiteMedDB(world.tmp_path / "full.sqlite")
    P.seed(world.ops, db, world.dataset, "p")
    assert len(db.for_role("intake").query("SELECT id FROM admissions")) == 40


def test_seed_puts_billing_on_the_second_account(world, tmp_path):
    fake2 = FakeMeko()
    ops2 = make_ops(tmp_path, fake2, registry="kb2.json")
    ids = P.seed(world.ops, None, world.dataset, "p", billing_ops=ops2)
    assert list(fake2.datapacks) == ["p-billing"] and ids["billing"] == fake2.datapacks["p-billing"]
    assert "p-billing" not in world.fake.datapacks


# -- scoping ----------------------------------------------------------------------------------------

def test_scoped_db_for_readmission_holds_earlier_stay_and_nothing_else(world, tmp_path):
    tables = world.dataset.tables()
    a08 = next(a for a in tables["admissions"] if a["id"] == "A08")
    scoped = scope_tables(tables, "A08")
    assert {a["id"] for a in scoped["admissions"]} == {"A02", "A08"}
    assert [p["id"] for p in scoped["patients"]] == [a08["patient_id"]]
    assert scoped["drugs"] == tables["drugs"]
    for t in ("home_meds", "inpatient_orders", "labs", "procedures", "notes"):
        assert {r["admission_id"] for r in scoped[t]} <= {"A02", "A08"}
    db = sqlite_scoper(tables, tmp_path / "db")("A08")
    assert (tmp_path / "db" / "A08.sqlite").exists()
    rows = db.for_role("intake").query("SELECT DISTINCT admission_id FROM notes ORDER BY admission_id")
    assert [r["admission_id"] for r in rows] == ["A02", "A08"]
    # the earlier stay is scoped without its future readmission
    early = scope_tables(tables, "A02")
    assert {a["id"] for a in early["admissions"]} == {"A02"}
    con = sqlite3.connect(tmp_path / "db" / "A08.sqlite")
    assert con.execute("SELECT COUNT(*) FROM patients").fetchone()[0] == 1


# -- run_patient ------------------------------------------------------------------------------------

def test_one_conversation_per_admission_and_agent(world):
    env = world.env()
    res = P.run_patient("A01", env)
    assert res.status == "ok" and [s.role for s in res.stages] == list(ROLES)
    convs = [c for c in world.fake.conversations.values() if c["title"].startswith("r1/shared/A01/")]
    assert sorted(c["agent_id"] for c in convs) == sorted(ROLES)
    assert {c["title"] for c in convs} == {f"r1/shared/A01/{r}" for r in ROLES}
    assert all(c["session_id"] == c["title"] for c in convs)  # one Meko session per agent per patient
    home = {"intake": "clinical", "discharge": "clinical", "pharmacist": "pharmacy", "billing": "billing"}
    for c in convs:
        assert c["datapack_id"] == env.ids[home[c["agent_id"]]]
        assert len(world.fake.messages[c["id"]]) >= 1  # each agent traced its own step


def test_shared_arm_learning_reaches_later_patient(world):
    models = plain(2)
    models["pharmacist"] = ScriptedModel([submit(flag()), submit()])
    models["intake"] = ScriptedModel([
        submit(),
        turn(("search_context", {"datapack": "shared_learnings", "query": "warfarin ibuprofen"})),
        submit(),
    ])
    env = world.env(models=models)
    r1 = P.run_patient("A01", env)
    assert r1.candidates == ["L001"] and env.ledger.get("L001")["status"] == "approved"
    P.run_patient("A02", env)
    search_result = models["intake"].seen[-1][-1]["results"][0]
    assert not search_result["is_error"] and "learning-r1-L001" in search_result["content"]
    approved = [e for e in env.log.events() if e["kind"] == "learning_approved"]
    assert len(approved) == 1
    # approval traced on the pharmacist's own conversation
    conv = next(c for c in world.fake.conversations.values() if c["title"] == "r1/shared/A01/pharmacist")
    assert any((m.get("metadata") or "").find("learning_approved") >= 0 for m in world.fake.messages[conv["id"]])


def test_isolated_arm_never_approves_or_reads_shared(world):
    models = plain(2)
    models["pharmacist"] = ScriptedModel([submit(flag()), submit()])
    models["intake"] = ScriptedModel([
        submit(),
        turn(("search_context", {"datapack": "shared_learnings", "query": "warfarin ibuprofen"})),
        submit(),
    ])
    env = world.env(arm="isolated", models=models)
    results = P.run_arm(env, ["A01", "A02"])
    assert all(r.candidates == [] for r in results)
    assert len(env.ledger) == 0
    assert not [e for e in env.log.events() if e["kind"].startswith("learning_")]
    refused = models["intake"].seen[-1][-1]["results"][0]
    assert refused["is_error"] and "AccessDenied" in refused["content"]
    sl = env.ids["shared_learnings"]
    assert not [a for c, a in world.fake.calls if c == "context_search" and a.get("datapack_id") == sl]
    assert not [d for d in world.fake.knowledge.values() if d["datapack_id"] == sl]


class LiveModel(ScriptedModel):
    """ScriptedModel whose turns may be callables of the history (to cite ids only known at run time)."""

    def complete(self, system, history, tools):
        t = super().complete(system, history, tools)
        return t(history) if callable(t) else t


def first_hit_id(history) -> str:
    """The id of the top hit in the last search_context result."""
    return json.loads(history[-1]["results"][0]["content"])["hits"][0]["id"]


def test_guideline_doc_id_is_mapped_to_its_name(world):
    env = world.env()
    doc = next(d for d in world.ops.list_knowledge(env.ids["guidelines"]) if d["name"] == "warfarin-nsaids")
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag(source="guideline", source_ref=doc["id"]))])
    env.model = models
    res = P.run_patient("A01", env)
    f = res.stages[1].findings.flags[0]
    assert f.source_ref == "warfarin-nsaids" and f.source_ref_raw == doc["id"]
    entry = env.ledger.get("L001")  # the library already holds a guideline, so the script turns it down
    assert entry["status"] == "rejected" and "guideline" in entry["reason"]


@pytest.mark.parametrize("source", ["guideline", "own_knowledge"])
def test_a_cited_search_hit_id_is_mapped_to_its_document(world, source):
    env = world.env()
    doc = next(d for d in world.ops.list_knowledge(env.ids["guidelines"]) if d["name"] == "warfarin-nsaids")
    models = plain(1)
    models["pharmacist"] = LiveModel([
        turn(("search_context", {"datapack": "guidelines", "query": "warfarin nsaids ibuprofen"})),
        lambda h: submit(flag(source=source, source_ref=first_hit_id(h))),
    ])
    env.model = models
    res = P.run_patient("A01", env)
    f = res.stages[1].findings.flags[0]
    assert f.source_ref == "warfarin-nsaids" and f.source_ref_raw not in ("warfarin-nsaids", doc["id"])
    assert "#" not in f.source_ref_raw  # opaque chunk ids, as on real Meko


def test_an_unknown_ref_is_left_alone(world):
    env = world.env()
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag(source="guideline", source_ref="some-guess"))])
    env.model = models
    f = P.run_patient("A01", env).stages[1].findings.flags[0]
    assert f.source_ref == "some-guess" and f.source_ref_raw is None


def test_rejected_candidate_is_recorded(world):
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag(evidence="too short"))])
    env = world.env(models=models)
    res = P.run_patient("A01", env)
    # evidence shorter than 20 characters: candidates_from keeps it (non-empty), the reviewer rejects
    assert res.candidates == ["L001"] and env.ledger.get("L001")["status"] == "rejected"


def test_billing_uses_second_account_ops(world, tmp_path):
    fake2 = FakeMeko()
    ops2 = make_ops(tmp_path, fake2, registry="kb2.json")
    env = world.env(billing_ops=ops2)
    res = P.run_patient("A01", env)
    assert res.status == "ok"
    billing_convs = [c for c in fake2.conversations.values() if c["agent_id"] == "billing"]
    assert [c["title"] for c in billing_convs] == ["r1/shared/A01/billing"]
    assert billing_convs[0]["datapack_id"] == fake2.datapacks["r1-shared-billing"]
    assert fake2.messages[billing_convs[0]["id"]]
    assert not [c for c in world.fake.conversations.values() if c["agent_id"] == "billing"]
    assert [a for c, a in fake2.calls if c == "track_token_usage"]


def test_results_round_trip_as_json(world):
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag())])
    env = world.env(models=models)
    res = P.run_patient("A01", env)
    again = P.PatientResult.from_dict(json.loads(json.dumps(res.to_dict())))
    assert again == res
    ar = res.stages[1]
    assert AgentResult.from_dict(ar.to_dict()) == ar


# -- run_arm ---------------------------------------------------------------------------------------

def test_run_arm_appends_one_line_per_patient(world):
    env = world.env(models=plain(3))
    results = P.run_arm(env, ["A01", "A02", "A03"])
    lines = results_lines(env)
    assert [x["admission_id"] for x in lines] == ["A01", "A02", "A03"]
    assert all(x["status"] == "ok" for x in lines)
    text = (env.out_dir / "results.jsonl").read_text()
    for personal in ("user_id", "user_email", "user_name", "synthetic@example.invalid"):
        assert personal not in text
    assert [r.admission_id for r in results] == ["A01", "A02", "A03"]


def test_budget_exhaustion_stops_cleanly(world, tmp_path):
    # Seed (unbudgeted) first, then run with a budget allowing 6 conversations: A01 uses 4, A02 runs out.
    env = world.env(arm="isolated")
    budget = CallBudget({"conversations": 6}, tmp_path / "usage.json")
    env.ops = make_ops(tmp_path, world.fake, budget=budget)
    env.queue = MemoryQueue(env.ops, env.log)
    results = P.run_arm(env, ["A01", "A02", "A03", "A04"])
    lines = results_lines(env)
    assert [(x["admission_id"], x["status"], x["reason"]) for x in lines] == [
        ("A01", "ok", None), ("A02", "incomplete", "budget"),
        ("A03", "incomplete", "budget"), ("A04", "incomplete", "budget"),
    ]
    assert len(results) == 4
    assert [s["role"] for s in lines[1]["stages"]] == ["intake", "pharmacist"]
    assert not [c for c in world.fake.conversations.values() if c["title"].startswith("r1/isolated/A03")]


def test_agent_budget_reason_stops_the_arm(world, tmp_path):
    env = world.env(arm="isolated")
    budget = CallBudget({"context_searches": 0}, tmp_path / "usage.json")
    env.ops = make_ops(tmp_path, world.fake, budget=budget)
    env.queue = MemoryQueue(env.ops, env.log)
    env.model["intake"] = ScriptedModel([turn(("search_context", {"datapack": "guidelines", "query": "warfarin"}))])
    P.run_arm(env, ["A01", "A02"])
    lines = results_lines(env)
    assert [(x["admission_id"], x["status"], x["reason"]) for x in lines] == [
        ("A01", "incomplete", "budget"), ("A02", "incomplete", "budget")]
    assert [s["role"] for s in lines[0]["stages"]] == ["intake"]


def test_run_arm_reviews_pending_ledger_entries_first(world):
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag())])
    env = world.env(models=models)
    P.run_patient("A01", env)
    # Simulate a crash between candidate and review: put a fresh pending entry for A01's pharmacist.
    from handover.learning import candidates_from
    cs = candidates_from(Findings([Flag("other_kind", ["Simvastatin"], EVIDENCE, "own_knowledge", None, "high",
                                    lesson="This hospital stocks simvastatin under its own brand.")],
                                  [], "s"), "pharmacist", "A01", env.ledger)
    assert env.ledger.pending()
    env.model = plain(1)
    P.run_arm(env, ["A02"])
    assert env.ledger.get(cs[0].id)["status"] == "approved"
    conv = next(c for c in world.fake.conversations.values() if c["title"] == "r1/shared/A01/pharmacist")
    assert sum("learning_approved" in (m.get("metadata") or "") for m in world.fake.messages[conv["id"]]) == 2


# -- CLI -------------------------------------------------------------------------------------------

def _cli_env(monkeypatch, tmp_path, url=""):
    monkeypatch.chdir(tmp_path)
    for k, v in {"MEKO_URL": url, "MEKO_TOKEN": "", "MEKO_BILLING_TOKEN": "", "MODEL_BACKEND": "local",
                 "LOCAL_MODEL_URL": "", "LOCAL_MODEL_NAME": "", "ANTHROPIC_API_KEY": ""}.items():
        monkeypatch.setenv(k, v)


def test_parse_patients():
    assert P.parse_patients("1-3") == ["A01", "A02", "A03"]
    assert P.parse_patients("2,5-6") == ["A02", "A05", "A06"]
    for bad in ("0-2", "39-41", "x", "3-1"):
        with pytest.raises(ValueError):
            P.parse_patients(bad)


def test_cli_seed_and_run_on_fake_stack(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    fake = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    models = plain(2)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models)
    res = CliRunner().invoke(cli.app, ["seed", "--prefix", "demo"])
    assert res.exit_code == 0, res.output
    assert "demo-guidelines" in fake.datapacks
    res = CliRunner().invoke(cli.app, ["run", "--arm", "isolated", "--patients", "1-2", "--run-id", "t1"])
    assert res.exit_code == 0, res.output
    assert "t1-isolated-clinical" in fake.datapacks
    out = tmp_path / "runs" / "t1" / "isolated"
    assert [json.loads(x)["admission_id"] for x in (out / "results.jsonl").read_text().splitlines()] == ["A01", "A02"]
    assert (out / "db" / "A02.sqlite").exists()


def test_cli_cloud_requires_token(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path, url="https://mcp.mekodata.ai/mcp")
    monkeypatch.setattr(cli, "transport_factory", FakeMeko().transport)
    res = CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "1", "--run-id", "c1", "--cloud"])
    assert res.exit_code != 0 and "MEKO_TOKEN" in res.output


def test_cli_refuses_cloud_url_without_cloud_flag(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path, url="https://mcp.mekodata.ai/mcp")
    monkeypatch.setenv("MEKO_TOKEN", "fake-token-for-test")
    monkeypatch.setattr(cli, "transport_factory", FakeMeko().transport)
    res = CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "1", "--run-id", "c1"])
    assert res.exit_code != 0 and "--cloud" in res.output


def test_cli_cloud_run_uses_showcase_prefix_and_budget(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path, url="https://mcp.mekodata.ai/mcp")
    monkeypatch.setenv("MEKO_TOKEN", "fake-token-for-test")
    fake = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: plain(1))
    res = CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "1", "--run-id", "c1", "--cloud"])
    assert res.exit_code == 0, res.output
    assert "showcase-clinical" in fake.datapacks
    usage = json.loads((tmp_path / ".meko_usage.json").read_text())
    assert usage["conversations"] >= 4 and usage["datapacks"] == 5


# -- fix round 1 -------------------------------------------------------------------------------------

def test_rerun_after_budget_stop_completes_only_the_rest(world, tmp_path):
    env = world.env(arm="isolated", models=plain(4))
    real_ops = env.ops
    env.ops = make_ops(tmp_path, world.fake, budget=CallBudget({"conversations": 6}, tmp_path / "usage.json"))
    env.queue = MemoryQueue(env.ops, env.log)
    P.run_arm(env, ["A01", "A02", "A03"])
    env.ops, env.queue = real_ops, MemoryQueue(real_ops, env.log)
    again = P.run_arm(env, ["A01", "A02", "A03"])
    assert [r.admission_id for r in again] == ["A02", "A03"]
    assert sum(c["title"] == "r1/isolated/A01/intake" for c in world.fake.conversations.values()) == 1
    latest = P.latest_results(env.out_dir / "results.jsonl")
    assert sorted(latest) == ["A01", "A02", "A03"]
    assert all(r.status == "ok" for r in latest.values())
    assert len(results_lines(env)) == 5  # first: A01 ok, A02 and A03 budget; rerun: A02, A03
    assert P.latest_results(tmp_path / "missing.jsonl") == {}


def test_shared_arm_refuses_other_runs_learnings(world):
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag())])
    first = world.env(models=models, run_id="r1")
    P.run_arm(first, ["A01"])
    # a second run reusing the same datapacks (same prefix) sees r1's learning
    second = world.env(models=plain(1), run_id="r2")
    second.ids = first.ids
    with pytest.raises(P.ExistingLearnings) as e:
        P.run_arm(second, ["A01"])
    assert "learning-r1-L001" in str(e.value)
    assert not (second.out_dir / "results.jsonl").exists()
    second.allow_existing_learnings = True
    assert [r.status for r in P.run_arm(second, ["A01"])] == ["ok"]


def test_same_run_learnings_do_not_block_a_resume(world):
    models = plain(2)
    models["pharmacist"] = ScriptedModel([submit(flag()), submit()])
    env = world.env(models=models)
    P.run_arm(env, ["A01"])
    assert [r.admission_id for r in P.run_arm(env, ["A01", "A02"])] == ["A02"]


def test_isolated_arm_tool_schema_has_no_shared_learnings(world):
    from handover.agents.tools import tools_for
    for role in ("intake", "pharmacist", "discharge"):
        spec = next(t.spec for t in tools_for(role, shared_enabled=False) if t.spec.name == "search_context")
        assert spec.input_schema["properties"]["datapack"]["enum"] == ["guidelines"]
        assert "shared_learnings" not in spec.description and "approved" not in spec.description.lower()
        shared = next(t.spec for t in tools_for(role) if t.spec.name == "search_context")
        assert "shared_learnings" in shared.input_schema["properties"]["datapack"]["enum"]
    env = world.env(arm="isolated", models=plain(1))
    P.run_patient("A01", env)
    enum = env.model["intake"].tools_seen[0]
    sc = next(t for t in enum if t.name == "search_context")
    assert sc.input_schema["properties"]["datapack"]["enum"] == ["guidelines"]


def test_budget_inside_approve_stops_the_arm(world, tmp_path):
    models = plain(3)
    models["pharmacist"] = ScriptedModel([submit(flag()), submit(), submit()])
    env = world.env(models=models)

    def broke(*a, **k):
        raise P.BudgetExceeded("memory_adds", 0)

    import handover.pipeline as pipeline_mod
    orig = pipeline_mod.approve
    pipeline_mod.approve = broke
    try:
        P.run_arm(env, ["A01", "A02", "A03"])
    finally:
        pipeline_mod.approve = orig
    lines = results_lines(env)
    assert [(x["admission_id"], x["status"], x["reason"]) for x in lines] == [
        ("A01", "incomplete", "budget"), ("A02", "incomplete", "budget"), ("A03", "incomplete", "budget")]
    assert [s["role"] for s in lines[0]["stages"]] == ["intake", "pharmacist"]
    assert env.ledger.get("L001")["status"] == "pending"


def test_cli_cloud_seed_forces_showcase_prefix(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path, url="https://mcp.mekodata.ai/mcp")
    monkeypatch.setenv("MEKO_TOKEN", "fake-token-for-test")
    fake = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    res = CliRunner().invoke(cli.app, ["seed", "--prefix", "demo"])
    assert res.exit_code != 0 and "showcase" in res.output
    assert "datapack_create" not in [c for c, _ in fake.calls]
    res = CliRunner().invoke(cli.app, ["seed", "--prefix", "showcase"])
    assert res.exit_code == 0, res.output
    assert "showcase-clinical" in fake.datapacks


def test_cli_allow_existing_learnings_flag(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    fake = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: plain(1))
    # plant another run's learning in this run's shared_learnings datapack
    ops = make_ops(tmp_path, fake, registry="runs/.kb_registry.json")
    dp = ops.ensure_datapack("t1-shared-shared-learnings")
    ops.upload_knowledge(dp, "learning-old-L001", "Document: learning-old-L001\nold", {})
    res = CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "1", "--run-id", "t1"])
    assert res.exit_code != 0 and "learning-old-L001" in res.output
    res = CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "1", "--run-id", "t1",
                                       "--allow-existing-learnings"])
    assert res.exit_code == 0, res.output


# -- transport failures are MekoErrors (final fix wave) ------------------------------------------

def flaky_ops(world, fail) -> MekoOps:
    """Ops on the same fake whose tools/call raises ConnectError when ``fail(tool, args)`` says so."""
    from handover.meko.fake import S3_HOST

    def handle(req):
        if req.url.host != S3_HOST:
            body = json.loads(req.content)
            if body.get("method") == "tools/call" and fail(body["params"]["name"], body["params"].get("arguments", {})):
                raise httpx.ConnectError("connection reset by peer")
        return world.fake._handle(req)

    t = httpx.MockTransport(handle)
    return MekoOps(MekoClient("http://fake/mcp", None, transport=t), registry_path=world.tmp_path / "kb.json",
                   sleep=lambda s: None, http=httpx.Client(transport=t))


def test_connect_error_mid_patient_marks_it_incomplete_meko_error(world):
    ops = flaky_ops(world, lambda tool, a: tool == "conversation_create" and str(a.get("title", "")).endswith("/discharge"))
    env = world.env(ops=ops)
    res = P.run_patient("A01", env)
    assert res.status == "incomplete" and res.reason == "meko_error"
    assert [s.role for s in res.stages] == ["intake", "pharmacist"]
    assert any(e["kind"] == "patient_failed" and "ConnectError" in e["error"] for e in env.log.events())


def test_connect_error_on_the_final_message_keeps_the_findings(world):
    ops = flaky_ops(world, lambda tool, a: tool == "conversation_add_message" and a.get("agent_id") == "billing")
    env = world.env(ops=ops)
    res = P.run_patient("A01", env)
    assert res.status == "ok" and res.stages[-1].status == "ok"
    assert [e["role"] for e in env.log.events() if e["kind"] == "final_message_failed"] == ["billing"]


def test_connect_error_during_approval_leaves_the_learning_pending(world):
    ops = flaky_ops(world, lambda tool, a: tool == "memory_add" and "candidate_id" in str(a.get("metadata")))
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag())])
    env = world.env(ops=ops, models=models)
    res = P.run_patient("A01", env)
    assert res.status == "ok" and res.candidates == ["L001"]
    assert env.ledger.get("L001")["status"] == "pending"
    assert any(e["kind"] == "learning_failed" and "ConnectError" in e["error"] for e in env.log.events())
