"""Cloud showcase tests on the fake stack: CloudFakeMeko, ScriptedModel, SQLite or a fake Postgres. Synthetic data."""
from __future__ import annotations

import json

import httpx
import pytest

from handover import pipeline as P
from handover import showcase as S
from handover.data.catalog import FILLER
from handover.data.generate import generate
from handover.events import EventLog
from handover.learning import Candidate, HumanCliReviewer, Ledger, drug_key
from handover.meko.budget import CLOUD_LIMITS, CallBudget
from handover.meko.client import MekoClient, MekoError
from handover.meko.fake import CloudFakeMeko, FakeMeko
from handover.meko.ops import CLOUD_TOOLS, MekoOps
from handover.meko.queue import MemoryQueue
from handover.models.base import ModelTurn, ToolCall
from handover.models.scripted import ScriptedModel
from handover.pipeline_scope import loading_scoper, scope_tables, sqlite_scoper

ROLES = ("intake", "pharmacist", "discharge", "billing")
RUN = "s1"
DOC = f"learning-{RUN}-L001"


def make_ops(tmp_path, fake, registry="kb.json", budget=None, log=None, sleep=lambda s: None) -> MekoOps:
    client = MekoClient("http://fake/mcp", None, transport=fake.transport(), budget=budget, log=log)
    return MekoOps(client, registry_path=tmp_path / registry, sleep=sleep,
                   http=httpx.Client(transport=fake.transport()), amp_state_path=tmp_path / "amp.json")


def turn(*calls) -> ModelTurn:
    tcs = [ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(calls)]
    return ModelTurn(text="", tool_calls=tcs, input_tokens=3, output_tokens=2, model="scripted",
                     stop="tool_use" if tcs else "end")


def submit(*flags) -> ModelTurn:
    return turn(("submit_findings", {"flags": list(flags), "missing_info": [], "summary": "Done."}))


def learning_flag(ref: str = DOC) -> dict:
    return dict(kind="absorption_interaction", drugs=["levothyroxine", "macrogol"],
                evidence="Home list: levothyroxine 75 micrograms daily and macrogol 1 sachet daily.",
                source="learning", source_ref=ref, severity="high")


def models(n: int, pharmacist: dict[int, ModelTurn] | None = None) -> dict[str, ScriptedModel]:
    """Every role submits empty findings for n patients; ``pharmacist`` overrides turns by patient index."""
    out = {r: ScriptedModel([submit() for _ in range(n)]) for r in ROLES}
    for i, t in (pharmacist or {}).items():
        out["pharmacist"].turns[i] = t
    return out


class World:
    def __init__(self, tmp_path, fake=None):
        self.tmp_path = tmp_path
        self.dataset, self.truth = generate()
        self.fake = fake or CloudFakeMeko()
        self.ops = make_ops(tmp_path, self.fake, budget=CallBudget(CLOUD_LIMITS, tmp_path / "usage.json"))
        self.answers: list[str] = []

    def env(self, model, answers=("y",)) -> P.RunEnv:
        ids = P.seed(self.ops, None, self.dataset, P.SHOWCASE_PREFIX)
        out = self.tmp_path / "runs" / RUN / "showcase"
        log = EventLog(out / "events.jsonl")
        it = iter(answers)
        self.prompts: list[str] = []
        reviewer = HumanCliReviewer("showcase reviewer", input_fn=lambda p: next(it, "n"),
                                    print_fn=self.prompts.append)
        return P.RunEnv(run_id=RUN, arm="shared", ops=self.ops, billing_ops=None, ids=ids,
                        scoped_db=sqlite_scoper(self.dataset.tables(), out / "db"), model=model,
                        reviewer=reviewer, ledger=Ledger(out / "ledger.json"), log=log,
                        queue=MemoryQueue(self.ops, log), out_dir=out)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


FIVE = ["A01", "A02", "A03", "A04", "A05"]


# -- the planted wrong learning -------------------------------------------------------------------

def test_default_wrong_learning_is_plausible_but_matches_no_planted_danger():
    dataset, truth = generate()
    c = S.default_wrong_learning()
    filler = {f[0] for f in FILLER}
    assert set(c.drugs) <= filler  # background medicines that interact with nothing planted
    assert all(d in {r["name"] for r in dataset.tables()["drugs"]} for d in c.drugs)
    planted = {drug_key(list(d.drugs)) for d in truth}
    assert drug_key(c.drugs) not in planted
    assert not any(set(drug_key(c.drugs)) & set(drug_key(list(d.drugs))) for d in truth)
    assert c.raised_by == "pharmacist" and c.source == "own_knowledge"
    assert "levothyroxine" in c.rule_text and "macrogol" in c.rule_text


def test_wrong_learning_approved_causes_false_alarm_then_revoked(world):
    env = world.env(models(5, pharmacist={3: submit(learning_flag())}))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    # put to the human before admission 4 (A04), approved, then revoked after A04's false alarm
    assert any("levothyroxine" in p for p in world.prompts)
    entry = env.ledger.get("L001")
    assert entry["status"] == "revoked" and entry["reviewer"] == "showcase reviewer"
    assert entry["reason"] == S.REVOKE_REASON == "wrong learning planted for the demo; caused a false alarm"
    assert res.approved_ids == ["L001"] and res.revoked_id == "L001"
    assert res.false_alarm["learning_id"] == "L001" and res.false_alarm["admission_id"] == "A04"
    assert res.false_alarm["role"] == "pharmacist" and res.false_alarm["flag"]["source_ref"] == DOC
    kinds = [e["kind"] for e in env.log.events()]
    assert kinds.index("learning_approved") < kinds.index("learning_revoked")
    planted = next(e for e in env.log.events() if e["kind"] == "showcase_wrong_learning_planted")
    before_a04 = next(e for e in env.log.events() if e["kind"] == "patient_done" and e["admission_id"] == "A03")
    assert planted["seq"] > before_a04["seq"]
    # the knowledge document is gone; the run went on to A05
    assert DOC not in {d["name"] for d in env.ops.list_knowledge(env.ids["shared_learnings"])}
    assert [p.admission_id for p in res.patients] == FIVE
    assert res.amp_used is False and res.budget_usage["main"]["conversations"] >= 20


def test_flag_citing_the_kb_document_id_counts_as_the_false_alarm(world):
    env = world.env(models(5))
    wrong = S.default_wrong_learning()
    # the pharmacist cites the Meko document id of the learning (known only after approval)
    def cite_doc_id(system, history, tools, _orig=env.model["pharmacist"].complete):
        t = _orig(system, history, tools)
        entry = env.ledger.get("L001")
        if entry and entry["status"] == "approved" and len(env.model["pharmacist"].seen) == 4:
            return submit(learning_flag(ref=entry["kb_doc_id"]))
        return t
    env.model["pharmacist"].complete = cite_doc_id
    res = S.run_showcase(env, FIVE, wrong, selflearning=False, amp_dsn=None)
    assert res.revoked_id == "L001" and res.false_alarm["admission_id"] == "A04"


def test_flag_citing_a_search_hit_id_counts_as_the_false_alarm(world):
    from tests.test_pipeline import LiveModel, first_hit_id
    ms = models(5)
    turns = ms["pharmacist"].turns
    ms["pharmacist"] = LiveModel(turns[:3] + [
        turn(("search_context", {"datapack": "shared_learnings", "query": "levothyroxine macrogol"})),
        lambda h: submit(learning_flag(ref=first_hit_id(h))),
    ] + turns[4:])
    env = world.env(ms)
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.revoked_id == "L001" and res.false_alarm["admission_id"] == "A04"
    assert res.false_alarm["flag"]["source_ref"] == DOC


def test_cites_learning_matches_name_document_id_and_candidate_id():
    from handover.agents.types import Flag
    def f(ref, raw=None):
        return Flag("k", [], "e", "learning", ref, "high", raw)
    assert S.cites_learning(f(DOC), "L001", RUN, "doc-uuid")
    assert S.cites_learning(f("doc-uuid"), "L001", RUN, "doc-uuid")
    assert S.cites_learning(f(DOC, "chunk-xyz"), "L001", RUN, "doc-uuid")
    assert S.cites_learning(f("L001"), "L001", RUN, None)
    assert not S.cites_learning(f("doc-uuid#0"), "L001", RUN, "doc-uuid")  # no chunk-id format is assumed
    assert not S.cites_learning(f("chunk-xyz"), "L001", RUN, "doc-uuid")
    assert not S.cites_learning(f(None), "L001", RUN, "doc-uuid")


def test_rejected_wrong_learning_is_not_revoked(world):
    env = world.env(models(5), answers=("n",))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert env.ledger.get("L001")["status"] == "rejected"
    assert res.approved_ids == [] and res.revoked_id is None and res.false_alarm is None
    assert any("rejected" in n for n in res.notes)


def test_showcase_json_written_without_personal_fields(world):
    env = world.env(models(5, pharmacist={3: submit(learning_flag())}))
    S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    path = env.out_dir.parent / "showcase.json"
    data = json.loads(path.read_text())
    text = path.read_text()
    assert data["revoked_id"] == "L001" and data["false_alarm"]["learning_id"] == "L001"
    for bad in ("user_id", "user_email", "user_name", "owner_email", "synthetic@example.invalid"):
        assert bad not in text
    assert data["notice"] == "Synthetic data. Not for clinical use."


def test_showcase_requires_the_shared_arm(world):
    env = world.env(models(1))
    env.arm = "isolated"
    with pytest.raises(ValueError):
        S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=False, amp_dsn=None)


def test_unused_wrong_learning_is_revoked_at_the_end(world):
    env = world.env(models(5))  # no flag ever cites the learning
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    entry = env.ledger.get("L001")
    assert entry["status"] == "revoked" and entry["reason"] == S.END_REVOKE_REASON
    assert S.END_REVOKE_REASON == "planted wrong learning removed at the end of the showcase; no flag cited it"
    assert res.revoked_id == "L001" and res.revoked_at_end is True and res.false_alarm is None
    assert DOC not in {d["name"] for d in env.ops.list_knowledge(env.ids["shared_learnings"])}
    data = json.loads((env.out_dir.parent / "showcase.json").read_text())
    assert data["revoked_at_end"] is True


def test_false_alarm_revoke_is_not_marked_as_end_revoke(world):
    env = world.env(models(5, pharmacist={3: submit(learning_flag())}))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.revoked_at_end is False and env.ledger.get("L001")["reason"] == S.REVOKE_REASON


def test_default_plant_point_admission_holds_both_drugs():
    tables = generate()[0].tables()
    aid = P.parse_patients("1-10")[S.INJECT_AT]
    held = S._drugs_by_admission(tables)[aid]
    assert set(S.default_wrong_learning().drugs) <= held
    assert S.plant_check(tables, P.parse_patients("1-10"), S.INJECT_AT, S.default_wrong_learning().drugs) is None


def test_plant_warning_when_no_later_admission_holds_both_drugs(world):
    env = world.env(models(2))
    res = S.run_showcase(env, ["A01", "A02"], S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.plant_warning and "cannot cause its false alarm" in res.plant_warning
    assert res.plant_warning in res.notes


def test_citation_counts_regardless_of_the_source_label(world):
    env = world.env(models(5, pharmacist={3: submit(dict(learning_flag(), source="guideline"))}))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.false_alarm["admission_id"] == "A04" and res.revoked_at_end is False


# -- self-learning --------------------------------------------------------------------------------

def test_selflearning_skipped_when_off(world):
    env = world.env(models(1))
    res = S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.selflearning["status"] == "skipped"
    assert not [c for c, _ in world.fake.calls if c.startswith("selflearning_")]


def _plant_shortfall(fake: CloudFakeMeko, datapack_id: str, query: str) -> str:
    return fake.add_shortfall(datapack_id, "add_context", query)


def test_selflearning_fix_uploaded_and_verify_outcome_recorded(world):
    env = world.env(models(1))
    log_id = _plant_shortfall(world.fake, env.ids["guidelines"], "levothyroxine timing with other medicines")
    res = S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=True, amp_dsn=None)
    sl = res.selflearning
    assert sl["status"] == "verified" and sl["outcome"] == "improved"
    assert sl["log_id"] == log_id and sl["todo_id"] == "add_context" and sl["datapack"] == "guidelines"
    assert sl["document"] == "selflearning-fix-1"
    doc = next(d for d in world.fake.knowledge.values() if d["text"].startswith("Document: selflearning-fix-1"))
    assert doc["datapack_id"] == env.ids["guidelines"]
    assert "levothyroxine" in doc["text"] and "Not clinical guidance" in doc["text"]
    assert "Synthetic data. Not for clinical use." in doc["text"]
    verify = [a for c, a in world.fake.calls if c == "selflearning_verify"]
    assert verify == [{"datapack_id": env.ids["guidelines"], "log_id": log_id,
                       "conversation_id": env.ops.control_conversation}]
    # verify replays count as searches against the Cloud budget
    assert res.budget_usage["main"]["context_searches"] >= 1


def test_selflearning_with_no_shortfall_records_it_and_uploads_nothing(world):
    env = world.env(models(1))
    res = S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=True, amp_dsn=None)
    assert res.selflearning["status"] == "no shortfall to fix"
    assert not [d for d in world.fake.knowledge.values() if "selflearning-fix" in d["text"]]
    assert not [c for c, _ in world.fake.calls if c == "selflearning_shortfalls"]
    assert not [c for c, _ in world.fake.calls if c == "selflearning_verify"]


def test_selflearning_prefers_open_rows_and_reports_replayed_when_not_improved(world, monkeypatch):
    env = world.env(models(1))
    world.fake.add_shortfall(env.ids["guidelines"], "add_context", "older unverified search", state="unverified")
    open_id = world.fake.add_shortfall(env.ids["guidelines"], "add_context", "warfarin with naproxen")
    monkeypatch.setattr(CloudFakeMeko, "_tool_selflearning_verify",
                        lambda self, **_: {"outcome": "no_change", "indexing": False})
    res = S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=True, amp_dsn=None)
    assert res.selflearning["log_id"] == open_id
    assert res.selflearning["status"] == "replayed" and res.selflearning["outcome"] == "no_change"


def test_selflearning_replays_once_more_while_indexing(tmp_path):
    fake = CloudFakeMeko(verify_indexing_once=True)
    w = World(tmp_path, fake=fake)
    env = w.env(models(1))
    fake.add_shortfall(env.ids["guidelines"], "add_context", "levothyroxine")
    res = S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=True, amp_dsn=None)
    assert [c for c, _ in fake.calls].count("selflearning_verify") == 2
    assert res.selflearning["outcome"] == "improved" and res.selflearning["retried_for_indexing"] is True


def test_selflearning_falls_back_to_shared_learnings(world):
    env = world.env(models(1))
    _plant_shortfall(world.fake, env.ids["shared_learnings"], "penicillin allergy cross reaction")
    res = S.run_showcase(env, ["A01"], S.default_wrong_learning(), selflearning=True, amp_dsn=None)
    assert res.selflearning["datapack"] == "shared_learnings" and res.selflearning["outcome"] == "improved"


# -- MekoOps additions ----------------------------------------------------------------------------

def test_selflearning_ops_use_the_real_argument_names(tmp_path):
    fake = CloudFakeMeko()
    ops = make_ops(tmp_path, fake)
    log_id = fake.add_shortfall("dp-x", "add_context", "warfarin dosing")
    status = ops.selflearning_status("dp-x")
    assert [t["id"] for t in status["todos"]][:1] == ["add_context"]
    rows = ops.selflearning_shortfalls("dp-x", "add_context")
    assert rows[0]["log_id"] == log_id and rows[0]["query"] == "warfarin dosing"
    out = ops.selflearning_verify("dp-x", log_id=log_id)
    assert out["outcome"] == "no_change"  # nothing added since
    args = {c: a for c, a in fake.calls}
    assert args["selflearning_status"] == {"datapack_id": "dp-x", "conversation_id": ops.control_conversation}
    assert args["selflearning_shortfalls"] == {"datapack_id": "dp-x", "todo_id": "add_context",
                                               "conversation_id": ops.control_conversation}
    with pytest.raises(ValueError):
        ops.selflearning_verify("dp-x")
    with pytest.raises(ValueError):
        ops.selflearning_verify("dp-x", log_id="a", test_prompt_id="b")


def test_probe_style_status_call_without_datapack_still_works(tmp_path):
    fake = CloudFakeMeko()
    ops = make_ops(tmp_path, fake)
    ops.selflearning_status()
    assert fake.calls[-1] == ("selflearning_status", {"conversation_id": ops.control_conversation})


def test_cloud_tools_are_named_in_ops_and_served_by_the_cloud_fake():
    assert {"selflearning_status", "selflearning_shortfalls", "selflearning_verify", "amp_cluster_list",
            "amp_cluster_create", "amp_branch_list", "amp_compute_list"} == set(CLOUD_TOOLS)
    assert all(hasattr(CloudFakeMeko, f"_tool_{n}") for n in CLOUD_TOOLS)
    assert not any(hasattr(FakeMeko, f"_tool_{n}") for n in CLOUD_TOOLS)  # local Meko has none of them


CIDR = "203.0.113.7/32"


def _saved_password(tmp_path) -> str:
    return json.loads((tmp_path / "amp.json").read_text())["dp-clin/showcase-meddb"]["password"]


def test_amp_ensure_cluster_creates_waits_for_address_and_returns_admin_dsn(tmp_path, monkeypatch):
    fake = CloudFakeMeko(compute_address_after=2)
    log = EventLog(tmp_path / "events.jsonl")
    sleeps: list[float] = []
    ops = make_ops(tmp_path, fake, log=log, sleep=sleeps.append)
    state_at_create: list[dict] = []
    real = CloudFakeMeko._tool_amp_cluster_create

    def spy(self, **args):  # the password is on disk before the create is sent
        state_at_create.append(json.loads((tmp_path / "amp.json").read_text()))
        return real(self, **args)

    monkeypatch.setattr(CloudFakeMeko, "_tool_amp_cluster_create", spy)
    dsn = ops.amp_ensure_cluster("dp-clin", CIDR)
    create = [a for c, a in fake.calls if c == "amp_cluster_create"]
    assert len(create) == 1
    assert create[0]["with_writer"] is True and create[0]["connectivity_mode"] == "ingress_external"
    assert create[0]["allowed_cidrs"] == [CIDR] and create[0]["cpu"] == "500m" and create[0]["memory"] == "4Gi"
    assert create[0]["datapack_id"] == "dp-clin"
    password = create[0]["password"]
    assert len(password) >= 30 and password == _saved_password(tmp_path)
    assert state_at_create[0]["dp-clin/showcase-meddb"]["password"] == password
    assert "cluster_id" not in state_at_create[0]["dp-clin/showcase-meddb"]
    saved = json.loads((tmp_path / "amp.json").read_text())["dp-clin/showcase-meddb"]
    assert saved["cluster_id"] in fake.clusters
    # one long per-call timeout on the create, other calls keep the client default
    timeouts = dict(fake.http_timeouts)
    assert timeouts["amp_cluster_create"]["read"] >= 400 and timeouts["amp_cluster_list"]["read"] < 400
    assert len(sleeps) == 2  # two polls without an address
    from psycopg.conninfo import conninfo_to_dict
    info = conninfo_to_dict(dsn)
    assert info["sslmode"] == "require" and info["host"] == fake.AMP_HOST and info["port"] == "5432"
    assert info["user"] == "admin" and info["password"] == password and info["dbname"] == "postgres"
    # the credential and the caller's IP never reach the event log
    text = (tmp_path / "events.jsonl").read_text()
    assert password not in text and "203.0.113.7" not in text and dsn not in text
    assert oct((tmp_path / "amp.json").stat().st_mode & 0o777) == "0o600"


def test_amp_create_is_not_retried_on_503(tmp_path):
    fake = CloudFakeMeko()
    sent: list[str] = []

    def handler(request):
        body = json.loads(request.content)
        if body.get("method") == "tools/call" and body["params"]["name"] == "amp_cluster_create":
            sent.append("create")
            return httpx.Response(503, text="busy")
        return fake._handle(request)

    client = MekoClient("http://fake/mcp", None, transport=httpx.MockTransport(handler), sleep=lambda s: None)
    ops = MekoOps(client, registry_path=tmp_path / "kb.json", amp_state_path=tmp_path / "amp.json")
    with pytest.raises(MekoError):
        ops.amp_ensure_cluster("dp-clin", CIDR)
    assert sent == ["create"]
    assert _saved_password(tmp_path)  # kept for a rerun


def test_amp_create_error_text_never_carries_the_password(tmp_path, monkeypatch):
    def echo(self, password=None, **_):
        return {"error": "VALIDATION_ERROR", "detail": f"rejected password {password} for this tier"}

    monkeypatch.setattr(CloudFakeMeko, "_tool_amp_cluster_create", echo)
    with pytest.raises(MekoError) as e:
        make_ops(tmp_path, CloudFakeMeko()).amp_ensure_cluster("dp-clin", CIDR)
    password = _saved_password(tmp_path)
    assert password not in str(e.value) and password not in e.value.message and "<redacted>" in str(e.value)


def test_amp_already_exists_uses_the_listing_and_the_saved_password(tmp_path, monkeypatch):
    fake = CloudFakeMeko()
    ops = make_ops(tmp_path, fake)
    real = CloudFakeMeko._tool_amp_cluster_create
    calls = {"n": 0}

    def created_but_lost(self, **args):  # the first reply was lost: the cluster exists, the list missed it
        calls["n"] += 1
        real(self, **args)
        return {"error": "ALREADY_EXISTS", "detail": "cluster showcase-meddb exists"}

    monkeypatch.setattr(CloudFakeMeko, "_tool_amp_cluster_create", created_but_lost)
    dsn = ops.amp_ensure_cluster("dp-clin", CIDR)
    from psycopg.conninfo import conninfo_to_dict
    assert conninfo_to_dict(dsn)["password"] == _saved_password(tmp_path) and calls["n"] == 1


def test_amp_ensure_cluster_reuses_an_existing_cluster(tmp_path):
    fake = CloudFakeMeko()
    first = make_ops(tmp_path, fake).amp_ensure_cluster("dp-clin", CIDR)
    fake.calls.clear()
    again = make_ops(tmp_path, fake).amp_ensure_cluster("dp-clin", CIDR)  # a new process, same state file
    names = [c for c, _ in fake.calls]
    assert "amp_cluster_create" not in names and "amp_cluster_list" in names
    assert again == first


def test_amp_reuse_without_a_stored_password_fails_clearly(tmp_path):
    fake = CloudFakeMeko()
    make_ops(tmp_path, fake).amp_ensure_cluster("dp-clin", CIDR)
    password = _saved_password(tmp_path)
    (tmp_path / "amp.json").unlink()
    with pytest.raises(MekoError) as e:
        make_ops(tmp_path, fake).amp_ensure_cluster("dp-clin", CIDR)
    assert "password" in str(e.value) and password not in str(e.value)


def test_amp_times_out_when_no_address_appears(tmp_path):
    fake = CloudFakeMeko(compute_address_after=10_000)
    ops = make_ops(tmp_path, fake)
    with pytest.raises(MekoError) as e:
        ops.amp_ensure_cluster("dp-clin", CIDR, poll_interval=100.0, timeout=600.0)
    assert "600" in str(e.value)
    assert [c for c, _ in fake.calls].count("amp_compute_list") == 7
    assert ops.amp_cluster_id is not None  # the CLI uses it to print the "cluster stays up" hint


def test_amp_create_timeout_becomes_a_clear_meko_error(tmp_path, monkeypatch):
    def slow(self, **_):
        raise httpx.ReadTimeout("read timed out")

    monkeypatch.setattr(CloudFakeMeko, "_tool_amp_cluster_create", slow)
    with pytest.raises(MekoError) as e:
        make_ops(tmp_path, CloudFakeMeko()).amp_ensure_cluster("dp-clin", CIDR)
    assert "may still be created" in str(e.value) and _saved_password(tmp_path)


def test_amp_refuses_a_broad_allow_list(tmp_path):
    with pytest.raises(ValueError):
        make_ops(tmp_path, CloudFakeMeko()).amp_ensure_cluster("dp-clin", "0.0.0.0/0")


# -- Postgres scoping -----------------------------------------------------------------------------

class FakePG:
    def __init__(self, dsn: str = ""):
        self.dsn = dsn
        self.loads: list[dict] = []

    def load(self, tables):
        self.loads.append({t: list(rows) for t, rows in tables.items()})

    def for_role(self, role):
        from handover.meddb.sqlite import SQLiteMedDB
        import tempfile, pathlib
        db = SQLiteMedDB(pathlib.Path(tempfile.mkdtemp()) / "x.sqlite")
        db.load(self.loads[-1])
        return db.for_role(role)


def test_loading_scoper_loads_only_that_patients_tables():
    tables = generate()[0].tables()
    pg = FakePG()
    scoped = loading_scoper(tables, pg)
    assert scoped("A08") is pg
    assert pg.loads == [scope_tables(tables, "A08")]
    assert {a["id"] for a in pg.loads[0]["admissions"]} == {"A02", "A08"}


def test_showcase_with_amp_dsn_uses_postgres_per_patient(world):
    env = world.env(models(2))
    made: list[FakePG] = []

    def factory(dsn):
        made.append(FakePG(dsn))
        return made[-1]

    res = S.run_showcase(env, ["A01", "A02"], S.default_wrong_learning(), selflearning=False,
                         amp_dsn=f"host=h port=5432 dbname=postgres user=cloud_admin password={SECRET} sslmode=require",
                         pg_factory=factory, tables=world.dataset.tables())
    assert res.amp_used is True and len(made) == 1
    assert [sorted(a["id"] for a in load["admissions"]) for load in made[0].loads] == [["A01"], ["A02"]]
    assert SECRET not in (env.out_dir.parent / "showcase.json").read_text()
    assert SECRET not in env.log.path.read_text()


SECRET = "Zq8-distinctive-Fake-Amp-Secret-4471"
DSN = f"host=h port=5432 dbname=postgres user=cloud_admin password={SECRET} sslmode=require"


class BrokenPG(FakePG):
    def load(self, tables):
        import psycopg
        raise psycopg.OperationalError(f"connection to server failed: {DSN}")


@pytest.mark.parametrize("where", ["factory", "load"])
def test_postgres_errors_fall_back_to_sqlite_without_the_dsn(world, where):
    import psycopg

    env = world.env(models(2))

    def factory(dsn):
        if where == "factory":
            raise psycopg.OperationalError(f"could not connect: {dsn}")
        return BrokenPG(dsn)

    res = S.run_showcase(env, ["A01", "A02"], S.default_wrong_learning(), selflearning=False, amp_dsn=DSN,
                         pg_factory=factory, tables=world.dataset.tables())
    assert res.amp_used is False and all(p.status == "ok" for p in res.patients)
    assert any("AMP Postgres failed" in n and "OperationalError" in n for n in res.notes)
    assert (env.out_dir / "db" / "A02.sqlite").exists()
    for path in (env.out_dir.parent / "showcase.json", env.log.path):
        assert SECRET not in path.read_text()


class NoLoginPG(FakePG):
    """Loads fine as admin, but an agent role cannot log in."""

    def for_role(self, role):
        from handover.meddb.base import QueryError

        class Refused:
            def query(self, sql, params=()):
                raise QueryError(role, f"password authentication failed ({DSN})")
        return Refused()


def test_a_role_that_cannot_log_in_falls_back_to_sqlite(world):
    env = world.env(models(2))
    made: list[FakePG] = []
    res = S.run_showcase(env, ["A01", "A02"], S.default_wrong_learning(), selflearning=False, amp_dsn=DSN,
                         pg_factory=lambda dsn: made.append(NoLoginPG(dsn)) or made[-1],
                         tables=world.dataset.tables())
    assert res.amp_used is False and all(p.status == "ok" for p in res.patients)
    assert len(made[0].loads) == 1  # the first load, then the login check failed and SQLite took over
    assert any("AMP Postgres failed at A01 (QueryError)" in n for n in res.notes)
    assert (env.out_dir / "db" / "A01.sqlite").exists()
    for path in (env.out_dir.parent / "showcase.json", env.log.path):
        assert SECRET not in path.read_text()


def test_the_login_check_runs_after_every_load(world):
    env = world.env(models(2))
    checks: list[str] = []

    class CountingPG(FakePG):
        def for_role(self, role):
            inner = super().for_role(role)

            class Spy:
                def query(self, sql, params=()):
                    checks.append(sql)
                    return inner.query(sql, params)
            return Spy()

    res = S.run_showcase(env, ["A01", "A02"], S.default_wrong_learning(), selflearning=False, amp_dsn=DSN,
                         pg_factory=lambda dsn: CountingPG(dsn), tables=world.dataset.tables())
    assert res.amp_used is True and checks.count("SELECT 1 AS ok") == 2


# -- CLI -------------------------------------------------------------------------------------------

def _cli_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for k, v in {"MEKO_URL": "https://mcp.mekodata.ai/mcp", "MEKO_TOKEN": "fake-token-for-test",
                 "MEKO_BILLING_TOKEN": "", "MODEL_BACKEND": "local", "LOCAL_MODEL_URL": "",
                 "LOCAL_MODEL_NAME": "", "ANTHROPIC_API_KEY": ""}.items():
        monkeypatch.setenv(k, v)


def _probe_file(tmp_path, amp="yes", sl="yes"):
    (tmp_path / "research").mkdir(exist_ok=True)
    (tmp_path / "research" / "meko-probe-cloud.md").write_text(
        f"- AMP tools present: True; usable: {amp}\n- Self-learning tools present: True; usable: {sl}\n")


def test_cli_showcase_requires_cloud(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "transport_factory", CloudFakeMeko().transport)
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc"])
    assert res.exit_code != 0 and "--cloud" in res.output


def test_cli_showcase_runs_with_amp_and_selflearning(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path)
    fake = CloudFakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(4, pharmacist={3: submit(learning_flag(
        "learning-sc-L001"))}))
    pgs: list[FakePG] = []
    monkeypatch.setattr(cli, "postgres_factory", lambda dsn: pgs.append(FakePG(dsn)) or pgs[-1])
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1-4",
                                       "--my-ip", "203.0.113.7"], input="y\n")
    assert res.exit_code == 0, res.output
    assert "showcase-clinical" in fake.datapacks
    data = json.loads((tmp_path / "runs" / "sc" / "showcase.json").read_text())
    assert data["amp_used"] is True and data["revoked_id"] == "L001"
    assert data["selflearning"]["status"] == "no shortfall to fix"
    assert len(pgs) == 1 and len(pgs[0].loads) == 4
    assert "Cloud call usage" in res.output and "conversations" in res.output
    assert "stays up" in res.output and "amp_cluster_delete" in res.output
    password = next(iter(json.loads((tmp_path / "runs" / ".amp_admin.json").read_text()).values()))["password"]
    assert password not in res.output and "203.0.113.7" not in res.output
    for f in tmp_path.rglob("*.jsonl"):
        assert password not in f.read_text() and "203.0.113.7" not in f.read_text()


def test_cli_showcase_checks_existing_learnings_before_any_amp_work(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path)
    fake = CloudFakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(1))
    monkeypatch.setattr(S, "foreign_learnings", lambda env: ["learning-old-L001"])
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1",
                                       "--my-ip", "203.0.113.7"], input="y\n")
    assert res.exit_code != 0 and "learning-old-L001" in res.output
    assert not [c for c, _ in fake.calls if c.startswith("amp_")]


def test_cli_showcase_warns_when_the_plant_cannot_fire(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path, amp="no", sl="no")
    monkeypatch.setattr(cli, "transport_factory", CloudFakeMeko().transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(1))
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1"], input="y\n")
    assert res.exit_code == 0, res.output
    assert "warning:" in res.output and "cannot cause its false alarm" in res.output


def test_cli_showcase_without_ip_or_with_no_amp_uses_sqlite(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path)
    fake = CloudFakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(1))
    monkeypatch.setattr(cli, "postgres_factory", lambda dsn: pytest.fail("AMP must not be used"))
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1",
                                       "--my-ip", "203.0.113.7", "--no-amp", "--no-selflearning"], input="y\n")
    assert res.exit_code == 0, res.output
    data = json.loads((tmp_path / "runs" / "sc" / "showcase.json").read_text())
    assert data["amp_used"] is False and data["selflearning"]["status"] == "skipped"
    assert not [c for c, _ in fake.calls if c.startswith(("amp_", "selflearning_"))]


def test_cli_showcase_skips_amp_when_probe_says_unusable(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path, amp="no", sl="no")
    fake = CloudFakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(1))
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1",
                                       "--my-ip", "203.0.113.7"], input="y\n")
    assert res.exit_code == 0, res.output
    assert not [c for c, _ in fake.calls if c.startswith(("amp_", "selflearning_"))]


def test_cli_showcase_rejects_a_bad_ip(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path)
    monkeypatch.setattr(cli, "transport_factory", CloudFakeMeko().transport)
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--my-ip", "10.0.0.0/8"])
    assert res.exit_code != 0 and "--my-ip" in res.output


def test_cli_showcase_prints_the_cluster_hint_when_amp_fails_after_create(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path)
    fake = CloudFakeMeko()
    # the cluster is created, then its branch cannot be read
    monkeypatch.setattr(CloudFakeMeko, "_tool_amp_branch_list", lambda self, **_: {"error": "branch_unavailable"})
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(1))
    res = CliRunner().invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1",
                                       "--my-ip", "203.0.113.7"], input="n\n")
    assert res.exit_code == 0, res.output
    assert "AMP not used" in res.output and "database: SQLite" in res.output
    assert "stays up" in res.output and "amp_cluster_delete" in res.output


# -- a miscopied reference, and what the Meko Cloud page reads -------------------------------------------

def test_a_learning_flag_with_a_miscopied_reference_still_counts_as_the_false_alarm(world):
    # seen on Meko Cloud: the model copied the search hit's id with one character missing
    env = world.env(models(5, pharmacist={3: submit(learning_flag(ref="acb17e53-b20-miscopied"))}))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.false_alarm["admission_id"] == "A04" and res.false_alarm["matched_by"] == "medicines"
    assert res.revoked_at_end is False and env.ledger.get("L001")["reason"] == S.REVOKE_REASON


def test_a_cited_reference_is_reported_as_matched_by_reference(world):
    env = world.env(models(5, pharmacist={3: submit(learning_flag())}))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.false_alarm["matched_by"] == "reference"


@pytest.mark.parametrize("flag", [
    dict(learning_flag(ref="x-miscopied"), source="own_knowledge"),  # the model's own idea, not a learning
    dict(learning_flag(ref="x-miscopied"), drugs=["levothyroxine"]),  # only one of the two medicines
])
def test_a_flag_that_is_not_from_the_planted_learning_is_no_false_alarm(world, flag):
    env = world.env(models(5, pharmacist={3: submit(flag)}))
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.false_alarm is None and res.revoked_at_end is True


def test_amp_check_reports_rows_and_the_databases_own_refusal():
    tables = scope_tables(generate()[0].tables(), "A01")
    out = S.amp_check(FakePG(), tables, "18.2 ()")
    assert out["server"] == "18.2" and "notes" in out["tables"]
    by = {(c["role"], c["query"]): c for c in out["checks"]}
    assert by[("pharmacist", S.AMP_CHECKS[0][1])]["rows"] >= 1
    assert "rows" in by[("billing", S.AMP_CHECKS[1][1])]
    refused = by[("billing", "SELECT kind, text FROM notes")]
    assert refused["refused"] and "rows" not in refused and "error" not in refused  # SQLite's wording here


def test_revoke_check_finds_a_shared_learning_and_not_a_revoked_one(world):
    env = world.env(models(5))
    wrong = S.default_wrong_learning()
    dp = env.ids["shared_learnings"]
    S.run_showcase(env, FIVE, wrong, selflearning=False, amp_dsn=None)  # plants, approves and revokes L001
    after = S.revoke_check(world.ops, dp, env.ledger.get("L001"))
    assert after == {"learning": "L001", "query": "levothyroxine macrogol", "hits": 0, "still_found": False}
    # the same rule put back under another name is found again
    world.ops.upload_knowledge(dp, "learning-x-L009", f"Document: learning-x-L009\n{wrong.rule_text}\n", {"kind": "learning"})
    again = S.revoke_check(world.ops, dp, env.ledger.get("L001"))
    assert again["still_found"] is True and again["hits"] >= 1


def _showcase_with_a_missed_alarm(world):
    """Five admissions; at A04 the pharmacist searches, finds the planted learning and flags it with a
    miscopied id. The run's own check is switched off, as if it had missed the flag (the first Cloud run)."""
    from tests.test_pipeline import LiveModel, first_hit_id
    ms = models(5)
    turns = ms["pharmacist"].turns
    ms["pharmacist"] = LiveModel(turns[:3] + [
        turn(("search_context", {"datapack": "shared_learnings", "query": "levothyroxine macrogol"})),
        lambda h: submit(learning_flag(ref=first_hit_id(h)[:-1])),
    ] + turns[4:])
    env = world.env(ms)
    (env.out_dir / "run_meta.json").parent.mkdir(parents=True, exist_ok=True)
    (env.out_dir / "run_meta.json").write_text(json.dumps({"started_at": "2026-12-08T09:49:59+00:00", "model": "scripted"}))
    return env


def test_cloud_summary_reads_the_false_alarm_from_the_flags_even_when_the_run_missed_it(world, monkeypatch):
    env = _showcase_with_a_missed_alarm(world)
    monkeypatch.setattr(S, "_false_alarm", lambda r, env, cid: None)
    res = S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    assert res.false_alarm is None and res.revoked_at_end is True
    out = S.cloud_summary(env.out_dir.parent)
    assert out["run"] == RUN and out["admissions"] == FIVE and out["complete"] == 5 and out["database"] == "sqlite"
    assert out["alarm_seen_by_run"] is False
    assert [(a["admission"], a["role"], a["severity"]) for a in out["alarms"]] == [("A04", "pharmacist", "high")]
    assert out["alarms"][0]["reference_off_by"] == 1  # the hit's id with its last character dropped
    lesson = out["lessons"][0]
    assert lesson["planted"] and lesson["admission"] is None and lesson["status"] == "revoked"
    assert lesson["approved_at"] < lesson["revoked_at"] and lesson["reason"] == S.END_REVOKE_REASON
    assert lesson["revoked_after"] == "A05"  # this run missed the alarm, so the revoke came after the last admission
    assert [(f["admission"], f["role"], f["query"]) for f in lesson["found"]] == [("A04", "pharmacist", "levothyroxine macrogol")]
    assert out["searches"] == {"total": 1, "by_store": {"shared_learnings": 1}}
    assert out["sql"] == {"by_role": {}, "total": 0, "errors": 0} and out["meko_calls"] == {}  # this client keeps no call log
    assert out["messages"] == {"agents": 20, "not_stored": 0, "without_query_text": 0}
    assert out["allowance"]["context_searches"] == 1000 and out["usage"]["context_searches"] >= 1
    text = json.dumps(out)
    assert not S._UUID.search(text) and "source_ref" not in text and "kb_doc_id" not in text


def test_cloud_summary_names_the_model_that_answered_not_the_label_the_run_was_started_with(world):
    env = _showcase_with_a_missed_alarm(world)
    S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    arm = env.out_dir
    meta = json.loads((arm / "run_meta.json").read_text())
    (arm / "run_meta.json").write_text(json.dumps({**meta, "model": "local-model"}))
    assert S.cloud_summary(arm.parent)["model"] == "scripted"  # what every model turn in the event log reports


def test_cloud_summary_carries_what_was_done_by_hand_before_the_run(world):
    env = _showcase_with_a_missed_alarm(world)
    S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    run_dir = env.out_dir.parent
    assert "by_hand" not in S.cloud_summary(run_dir)
    (run_dir / S.BY_HAND_FILE).write_text("The store was emptied of earlier lessons.\n\n")
    assert S.cloud_summary(run_dir)["by_hand"] == ["The store was emptied of earlier lessons."]


def test_cloud_summary_refuses_to_carry_a_meko_id(world):
    env = _showcase_with_a_missed_alarm(world)
    S.run_showcase(env, FIVE, S.default_wrong_learning(), selflearning=False, amp_dsn=None)
    path = env.out_dir.parent / "showcase.json"
    data = json.loads(path.read_text())
    data["notes"].append("see document 00000000-0000-0000-0000-00000000002a")
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Meko id"):
        S.cloud_summary(env.out_dir.parent)


def test_cli_cloud_check_and_record_write_the_cloud_file(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    _probe_file(tmp_path)
    fake = CloudFakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: models(4))
    monkeypatch.setattr(cli, "postgres_factory", lambda dsn: FakePG(dsn))
    monkeypatch.setattr(cli, "postgres_version", lambda dsn: "18.2")
    run = CliRunner()
    assert run.invoke(cli.app, ["showcase", "--run-id", "sc", "--cloud", "--patients", "1-4", "--my-ip",
                                "203.0.113.7", "--no-selflearning"], input="y\n").exit_code == 0
    res = run.invoke(cli.app, ["cloud-check", "--run-id", "sc"])
    assert res.exit_code != 0 and "--cloud" in res.output
    res = run.invoke(cli.app, ["cloud-check", "--run-id", "sc", "--cloud", "--my-ip", "203.0.113.7"])
    assert res.exit_code == 0, res.output
    assert "not found" in res.output and "refused" in res.output
    check = json.loads((tmp_path / "runs" / "sc" / "cloud-check.json").read_text())
    assert check["revoked_search"]["still_found"] is False and check["postgres"]["server"] == "18.2"
    out = tmp_path / "rec"
    res = run.invoke(cli.app, ["record", "--run-id", "sc", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert sorted(p.name for p in out.iterdir()) == ["cloud.json"]
    text = (out / "cloud.json").read_text()
    data = json.loads(text)
    assert data["database"] == "postgres" and data["check"]["postgres"]["checks"][2]["refused"]
    assert data["lessons"][0]["planted"] and data["revoked"] == "L001"
    password = next(iter(json.loads((tmp_path / "runs" / ".amp_admin.json").read_text()).values()))["password"]
    assert password not in text and "203.0.113.7" not in text and "fake-token-for-test" not in text
