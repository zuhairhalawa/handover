import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from handover import learning
from handover.agents.types import Findings, Flag
from handover.events import EventLog
from handover.learning import (
    SCRIPTED_REVIEWER_RULE, Candidate, HumanCliReviewer, Ledger, ScriptedReviewer,
    approve, candidates_from, reject, revoke,
)
from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.ops import MekoOps

EVIDENCE = "Chart lists warfarin 5 mg daily and ibuprofen 400 mg three times daily."
NOW = lambda: datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)  # noqa: E731


LESSON = "This hospital keeps warfarin patients off ibuprofen on every ward."


def flag(**kw):
    base = dict(kind="warfarin_nsaid", drugs=["Warfarin", "Ibuprofen"], evidence=EVIDENCE,
                source="own_knowledge", source_ref=None, severity="high", lesson=LESSON)
    base.update(kw)
    return Flag(**base)


def findings(*flags):
    return Findings(flags=list(flags), missing_info=[], summary="s")


@pytest.fixture
def env(tmp_path):
    fake = FakeMeko()
    client = MekoClient("http://fake/mcp", None, transport=fake.transport())
    ops = MekoOps(client, registry_path=tmp_path / "kb.json", http=httpx.Client(transport=fake.transport()),
                  sleep=lambda s: None)
    ids = {n: ops.ensure_datapack(n) for n in ("clinical", "pharmacy", "billing", "shared_learnings", "guidelines")}
    conv = ops.start_conversation(ids["pharmacy"], "t", agent_id="pharmacist")
    ledger = Ledger(tmp_path / "ledger.json")
    log = EventLog(tmp_path / "events.jsonl")

    class E:
        pass
    e = E()
    e.fake, e.ops, e.ids, e.conv, e.ledger, e.log = fake, ops, ids, (ids["pharmacy"], conv), ledger, log
    return e


def one_candidate(env, **kw):
    cs = candidates_from(findings(flag(**kw)), "pharmacist", "A01", env.ledger)
    assert len(cs) == 1
    return cs[0]


# -- candidates ------------------------------------------------------------
def test_own_knowledge_high_flag_becomes_candidate(env):
    c = one_candidate(env)
    assert c.id == "L001" and c.raised_by == "pharmacist" and c.admission_id == "A01"
    assert c.kind == "warfarin_nsaid" and c.drugs == ["Warfarin", "Ibuprofen"]
    assert env.ledger.get("L001")["status"] == "pending"


def test_medium_severity_ok_low_not(env):
    assert len(candidates_from(findings(flag(severity="medium")), "discharge", "A01", env.ledger)) == 1
    assert candidates_from(findings(flag(severity="low")), "discharge", "A02", env.ledger) == []


@pytest.mark.parametrize("role", ["intake", "billing"])
def test_other_roles_raise_nothing(env, role):
    assert candidates_from(findings(flag()), role, "A01", env.ledger) == []


def test_empty_evidence_or_drugs_raise_nothing(env):
    for f in (flag(evidence=""), flag(drugs=[])):
        assert candidates_from(findings(f), "pharmacist", "A01", env.ledger) == []


def test_a_flag_that_came_from_a_shared_lesson_is_not_proposed_again(env):
    (c,) = candidates_from(findings(flag()), "pharmacist", "A01", env.ledger)
    approve(c, "reviewer", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    for ref in (env.ledger.get(c.id)["kb_doc_id"], f"learning-r1-{c.id}", c.id):
        again = flag(drugs=["Warfarin", "Ibuprofen", "Aspirin"], source="learning", source_ref=ref)
        assert candidates_from(findings(again), "pharmacist", "A02", env.ledger) == []


def test_a_flag_that_only_claims_a_lesson_is_proposed_as_the_agents_own(env):
    # A local model sometimes writes source "learning" for a rule it read in the notes, with no lesson to cite.
    for n, ref in enumerate((None, "learning-run-L009", "pharmacy_note")):
        f = flag(drugs=[f"drug{n}"], source="learning", source_ref=ref)
        (c,) = candidates_from(findings(f), "pharmacist", f"A0{n + 1}", env.ledger)
        assert (c.source, c.source_ref, c.rule_text) == ("own_knowledge", None, LESSON)


def test_duplicate_of_pending_or_approved_blocked_normalised(env):
    one_candidate(env)
    again = flag(drugs=[" ibuprofen", "WARFARIN "])
    assert candidates_from(findings(again), "pharmacist", "A02", env.ledger) == []
    # a different kind is not a duplicate
    assert len(candidates_from(findings(flag(kind="other")), "pharmacist", "A02", env.ledger)) == 1


def test_duplicate_inside_one_findings_blocked(env):
    cs = candidates_from(findings(flag(), flag()), "pharmacist", "A01", env.ledger)
    assert len(cs) == 1


def test_rejected_does_not_block_but_revoked_does(env):
    c = one_candidate(env)
    env.ledger.set_status(c.id, "rejected", reviewer="r", at="t")
    c2 = candidates_from(findings(flag()), "pharmacist", "A02", env.ledger)
    assert len(c2) == 1
    env.ledger.set_status(c2[0].id, "revoked", reason="x", at="t")
    assert candidates_from(findings(flag()), "pharmacist", "A03", env.ledger) == []


def test_ledger_pending_lists_in_order(env):
    cs = candidates_from(findings(flag(), flag(kind="x", drugs=["A"]), flag(kind="y", drugs=["B"])), "pharmacist", "A01",
                         env.ledger)
    env.ledger.set_status(cs[1].id, "rejected", reviewer="r", at="t")
    assert [e["candidate"]["id"] for e in env.ledger.pending()] == [cs[0].id, cs[2].id]


def test_ids_deterministic_from_fresh_ledger(tmp_path):
    ids = []
    for n in (1, 2):
        led = Ledger(tmp_path / f"l{n}.json")
        cs = candidates_from(findings(flag(), flag(kind="x", drugs=["A"])), "pharmacist", "A01", led)
        ids.append([c.id for c in cs])
    assert ids[0] == ids[1] == ["L001", "L002"]


# -- ledger ----------------------------------------------------------------
def test_ledger_persists_and_corrupt_file_raises(tmp_path):
    p = tmp_path / "l.json"
    led = Ledger(p)
    candidates_from(findings(flag()), "pharmacist", "A01", led)
    assert Ledger(p).get("L001")["status"] == "pending"
    assert not list(tmp_path.glob("*.tmp"))
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        Ledger(p)
    p.write_text('{"a": 1}', encoding="utf-8")
    with pytest.raises(ValueError):
        Ledger(p)


# -- reviewers -------------------------------------------------------------
def test_scripted_reviewer_rules(env):
    r = ScriptedReviewer({"warfarin-nsaids"}, env.ledger)
    ok = one_candidate(env)
    assert r.review(ok) == (True, "scripted reviewer v2") and r.reason is None
    assert SCRIPTED_REVIEWER_RULE
    short = Candidate(**{**ok.__dict__, "evidence": "too short"})
    assert r.review(short)[0] is False and "evidence" in r.reason
    nodrug = Candidate(**{**ok.__dict__, "drugs": []})
    assert r.review(nodrug)[0] is False and "no drug" in r.reason
    # The guideline library already holds these, named or not: a lesson would only repeat it.
    for ref in ("warfarin-nsaids", "made-up", None):
        from_guideline = Candidate(**{**ok.__dict__, "source": "guideline", "source_ref": ref})
        assert r.review(from_guideline)[0] is False and "guideline" in r.reason


def test_scripted_reviewer_refuses_what_an_approved_learning_already_covers(env):
    r = ScriptedReviewer(set(), env.ledger)
    first = one_candidate(env)
    assert r.review(first)[0] is True
    env.ledger.set_status(first.id, "approved", reviewer=r.name, at="t")
    wider = Candidate(**{**first.__dict__, "id": "L900", "drugs": [*first.drugs, "Gastrozen"]})
    assert r.review(wider)[0] is False and first.id in r.reason
    other = Candidate(**{**first.__dict__, "id": "L901", "drugs": ["enoxaparin"]})
    assert r.review(other)[0] is True


def test_rule_text_is_the_agents_own_sentence_when_it_wrote_one(env):
    lesson = "This hospital lowers treatment-dose enoxaparin when the eGFR is below 45, not 30."
    (c,) = candidates_from(findings(flag(lesson=lesson)), "pharmacist", "A01", env.ledger)
    assert c.rule_text == lesson
    # no sentence, no proposal: there is no fact to share
    assert candidates_from(findings(flag(drugs=["midazolam"], lesson=None)), "pharmacist", "A02", env.ledger) == []
    assert candidates_from(findings(flag(drugs=["midazolam"], lesson="  ")), "pharmacist", "A02", env.ledger) == []


def test_the_same_drugs_are_proposed_once_per_admission(env):
    (c,) = candidates_from(findings(flag()), "pharmacist", "A01", env.ledger)
    learning.reject(c, "r", env.ledger, env.log, reason="no")
    assert candidates_from(findings(flag(kind="other")), "discharge", "A01", env.ledger) == []
    assert len(candidates_from(findings(flag(kind="other")), "pharmacist", "A02", env.ledger)) == 1


def test_rejection_reason_is_kept_in_the_ledger_and_the_log(env):
    c = one_candidate(env)
    learning.reject(c, "scripted reviewer v2", env.ledger, env.log, reason="comes from a guideline")
    assert env.ledger.get(c.id)["reason"] == "comes from a guideline"
    assert env.log.events()[-1]["reason"] == "comes from a guideline"


def test_human_cli_reviewer_injectable_input(env):
    c = one_candidate(env)
    out = []
    assert HumanCliReviewer("Dr Test", input_fn=lambda p: "y", print_fn=out.append).review(c) == (True, "Dr Test")
    assert HumanCliReviewer("Dr Test", input_fn=lambda p: "n", print_fn=out.append).review(c) == (False, "Dr Test")
    answers = iter(["maybe", "Y"])
    assert HumanCliReviewer("D", input_fn=lambda p: next(answers), print_fn=out.append).review(c)[0] is True
    assert any(c.rule_text in line for line in out)


def test_learning_module_never_touches_ground_truth():
    src = Path(learning.__file__).read_text(encoding="utf-8")
    assert "ground_truth" not in src


# -- approve / revoke --------------------------------------------------------
def test_approve_makes_learning_findable_and_traces(env):
    c = one_candidate(env)
    approve(c, "scripted reviewer v1", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    entry = env.ledger.get(c.id)
    assert entry["status"] == "approved" and entry["reviewer"] == "scripted reviewer v1"
    assert entry["kb_doc_id"] in env.fake.knowledge and len(entry["memory_ids"]) == 1
    doc = env.fake.knowledge[entry["kb_doc_id"]]
    lines = doc["text"].splitlines()
    assert lines[0] == "Document: learning-r1-L001"
    assert "2026-12-05" in doc["text"] and "scripted reviewer v1" in doc["text"]
    # the shared document holds the sentence, never the line quoted from the patient's record
    assert c.rule_text in doc["text"] and EVIDENCE not in doc["text"] and "Evidence" not in doc["text"]
    assert entry["evidence_shared"] is False and env.ledger.get(c.id)["candidate"]["evidence"] == EVIDENCE
    assert "Synthetic data. Not for clinical use." in doc["text"]
    hits = env.ops.search(env.ids["shared_learnings"], env.conv[1], "warfarin ibuprofen", agent_id="pharmacist")
    assert any(h.source == "knowledge" and "learning-r1-L001" in h.text for h in hits.hits)
    # memory went through the control conversation, no agent id, then promoted
    calls = dict(env.fake.calls)
    assert "memory_promote" in calls
    mem_call = [a for t, a in env.fake.calls if t == "memory_add"][-1]
    assert mem_call["conversation_id"] == env.ops.control_conversation
    assert mem_call["datapack_id"] == env.ids["pharmacy"] and "agent_id" not in mem_call
    # trace message in the raising agent's conversation
    msgs = env.fake.messages[env.conv[1]]
    assert json.loads(msgs[-1]["metadata"]) == {"learning_approved": c.id}
    assert [e for e in env.log.events() if e["kind"] == "learning_approved"]


def test_approve_with_empty_memory_skips_promote_still_uploads(tmp_path, env):
    env.fake.memory_add_empty = True
    c = one_candidate(env)
    approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    entry = env.ledger.get(c.id)
    assert entry["memory_ids"] == [] and entry["kb_doc_id"] in env.fake.knowledge
    assert "memory_promote" not in [t for t, _ in env.fake.calls]
    assert [e for e in env.log.events() if e["kind"] == "learning_memory_empty"]


def test_revoke_makes_unfindable_and_records_reason(env):
    c = one_candidate(env)
    approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    revoke(c.id, "wrong drug pair", env.ops, env.ids, env.conv, env.ledger, env.log,
           agent_id="pharmacist", now=NOW)
    entry = env.ledger.get(c.id)
    assert entry["status"] == "revoked" and entry["reason"] == "wrong drug pair" and entry["at"]
    assert not [d for d in env.fake.knowledge.values() if d.get("name", "").startswith("learning-")]
    assert env.ledger.get(c.id)["kb_doc_id"] not in env.fake.knowledge
    hits = env.ops.search(env.ids["shared_learnings"], env.conv[1], "warfarin ibuprofen", agent_id="pharmacist")
    assert not [h for h in hits.hits if h.source == "knowledge"]
    last = env.fake.messages[env.conv[1]][-1]
    assert json.loads(last["metadata"]) == {"learning_revoked": c.id, "reason": "wrong drug pair"}
    assert [e for e in env.log.events() if e["kind"] == "learning_revoked"]


def test_revoke_unknown_or_not_approved_raises(env):
    with pytest.raises(ValueError):
        revoke("L999", "x", env.ops, env.ids, env.conv, env.ledger, env.log, agent_id="pharmacist")
    c = one_candidate(env)
    with pytest.raises(ValueError):
        revoke(c.id, "x", env.ops, env.ids, env.conv, env.ledger, env.log, agent_id="pharmacist")


def _calls(env):
    return [t for t, _ in env.fake.calls]


def test_approve_unknown_candidate_raises_before_any_meko_call(env):
    c = Candidate("L099", "A01", "pharmacist", "k", ["warfarin"], EVIDENCE, "rule", "own_knowledge", None)
    n = len(env.fake.calls)
    with pytest.raises(ValueError):
        approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    assert len(env.fake.calls) == n and "memory_add" not in _calls(env)


def test_state_guards_double_approve_and_cross_transitions(env):
    c = one_candidate(env)
    approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    n = len(env.fake.calls)
    with pytest.raises(ValueError):
        approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    with pytest.raises(ValueError):
        reject(c, "r", env.ledger, env.log)
    assert len(env.fake.calls) == n
    c2 = candidates_from(findings(flag(kind="other")), "pharmacist", "A02", env.ledger)[0]
    reject(c2, "r", env.ledger, env.log, now=NOW)
    assert env.ledger.get(c2.id)["status"] == "rejected"
    with pytest.raises(ValueError):
        approve(c2, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    with pytest.raises(ValueError):
        reject(c2, "r", env.ledger, env.log)


def test_revoke_deletes_unpromoted_memory(env):
    c = one_candidate(env)
    approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    mid = env.ops.add_memory(env.ids["pharmacy"], env.ops.control_conversation, "plain fact", {})[0]
    env.ledger.set_status(c.id, "approved", memory_ids=[mid])
    revoke(c.id, "bad", env.ops, env.ids, env.conv, env.ledger, env.log, agent_id="pharmacist", now=NOW)
    assert mid not in env.fake.memories
    assert [e for e in env.log.events() if e["kind"] == "memory_deleted"]
    assert "memory_ids_undeleted" not in env.ledger.get(c.id)


def test_revoke_promoted_memory_is_recorded_not_fatal(env):
    c = one_candidate(env)
    approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    mids = env.ledger.get(c.id)["memory_ids"]
    revoke(c.id, "bad", env.ops, env.ids, env.conv, env.ledger, env.log, agent_id="pharmacist", now=NOW)
    e = env.ledger.get(c.id)
    assert e["status"] == "revoked" and e["memory_ids_undeleted"] == mids
    assert "promoted" in e["memory_delete_note"]
    assert [x for x in env.log.events() if x["kind"] == "memory_delete_failed"]
    assert [x for x in env.log.events() if x["kind"] == "learning_revoked"]
    assert e["kb_doc_id"] not in env.fake.knowledge


def test_revoke_non_meko_failure_leaves_entry_revoked_and_doc_gone(env, monkeypatch):
    c = one_candidate(env)
    approve(c, "r", env.ops, env.ids, env.conv, env.ledger, env.log, run_id="r1", now=NOW)
    doc = env.ledger.get(c.id)["kb_doc_id"]

    def boom(*a, **k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(env.ops, "delete_memory", boom)
    with pytest.raises(httpx.ConnectError):
        revoke(c.id, "bad", env.ops, env.ids, env.conv, env.ledger, env.log, agent_id="pharmacist", now=NOW)
    e = env.ledger.get(c.id)
    assert e["status"] == "revoked" and e["reason"] == "bad" and e["at"]
    assert doc not in env.fake.knowledge


def test_learning_doc_names_carry_the_run_id():
    from handover.learning import learning_doc_name, learning_doc_run
    assert learning_doc_name("run-7-shared", "L004") == "learning-run-7-shared-L004"
    assert learning_doc_run("learning-run-7-shared-L004") == "run-7-shared"
    assert learning_doc_run("learning-L001") is None
    assert learning_doc_run("warfarin-nsaids") is None
