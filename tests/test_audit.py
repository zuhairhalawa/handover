"""Fresh-process auditor and access demo on the fake stack. Synthetic data."""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

from handover import audit as audit_module
from handover import pipeline as P
from handover.access import GuardedMeko
from handover.audit import audit
from handover.export import demo_access
from handover.meko.fake import FOREIGN_ACCOUNT, FakeMeko
from handover.models.scripted import ScriptedModel
from tests.test_pipeline import ROLES, World, flag, make_ops, plain, submit, turn, world  # noqa: F401

SESSION = "r1/shared/A08"


def run_shared(world: World, billing_ops=None):
    models = plain(1)
    models["pharmacist"] = ScriptedModel([
        turn(("search_context", {"datapack": "guidelines", "query": "warfarin ibuprofen bleeding"})),
        submit(flag(source="guideline", source_ref="warfarin-nsaids"), flag(kind="duplicate", drugs=["Velantrix", "apixaban"])),
    ])
    env = world.env("shared", models=models, billing_ops=billing_ops)
    (result,) = P.run_arm(env, ["A08"])
    assert result.status == "ok" and result.candidates == ["L001", "L002"]  # L001 cites a guideline and is refused
    return env


def refuse_billing(env):
    """A billing agent in this patient's billing conversation asks for the clinical datapack."""
    ops, dps = env.ops_for("billing"), env.datapacks_for("billing")
    row = next(r for r in ops.list_conversations(dps["billing"], env.session_id("A08")) if r["agent_id"] == "billing")
    guard = GuardedMeko(ops, "billing", dps, env.log, conversation=(dps["billing"], row["id"]))
    with pytest.raises(Exception):
        guard.search("clinical", "clinical notes")


def test_fresh_ops_rebuild_the_story(world, tmp_path):
    env = run_shared(world)
    refuse_billing(env)
    # brand-new client and ops on the same Meko state, with an EMPTY registry (no local file helps)
    fresh = make_ops(tmp_path, world.fake, registry="empty-registry.json")
    assert fresh is not world.ops
    before = [n for n, _ in world.fake.calls]
    text = audit(fresh, env.ids, SESSION)
    new = [n for n, _ in world.fake.calls][len(before):]
    assert new.count("knowledgebase_search") + new.count("context_search") == 1  # one search per approval
    assert not (tmp_path / "empty-registry.json").exists()
    print(text)
    assert "scripted reviewer v2" in text                      # the approving reviewer
    assert "## Recalled at decision time" in text
    assert re.search(r"searched guidelines for .*match band \*\*(high|mid|low)\*\*", text)  # the search band
    assert "warfarin-nsaids" in text and "<- cited by the flag" in text
    assert "Replayed now" not in text
    assert "(from the final message metadata)" in text  # tokens come from the final messages
    assert "REFUSED" in text and "billing was refused to read datapack 'clinical'" in text
    assert "learning-r1-L002" in text and "Date" not in text.split("## Learnings")[0]
    for role in ROLES:
        assert f"### {role} (conversation" in text
    assert "- pharmacist: 6 in / 4 out (from the final message metadata)" in text
    assert "Synthetic data. Not for clinical use." in text
    assert "synthetic@example.invalid" not in text and "u-1" not in text  # no personal fields


def test_audit_says_when_meko_returned_no_band(world, tmp_path):
    world.fake.omit_band = True  # local Meko returns scores without a match band
    env = run_shared(world)
    text = audit(make_ops(tmp_path, world.fake), env.ids, SESSION, flag_index=0, replay=True)
    assert "match band **" not in text and "None" not in text
    assert re.search(r"searched guidelines for .*no match band returned, \d+ hits", text)
    assert re.search(r"- guidelines: no match band returned, \d+ hits", text)


def test_audit_reads_meko_only(world, tmp_path):
    env = run_shared(world)
    # No event log or ledger on disk: delete them, the audit still works.
    for f in (env.out_dir / "events.jsonl", env.ledger.path):
        f.unlink(missing_ok=True)
    text = audit(make_ops(tmp_path, world.fake), env.ids, SESSION)
    assert "scripted reviewer v2" in text


def test_flag_index_limits_the_recall_replay(world, tmp_path):
    env = run_shared(world)
    ops = make_ops(tmp_path, world.fake)
    assert "Replayed now" not in audit(ops, env.ids, SESSION, flag_index=0)
    replayed = audit(ops, env.ids, SESSION, flag_index=0, replay=True)
    assert "## Replayed now (not what the agent saw)" in replayed and "### Flag #0 by pharmacist" in replayed
    with pytest.raises(ValueError):
        audit(ops, env.ids, SESSION, flag_index=5)


def test_audit_module_imports_neither_events_nor_learning():
    tree = ast.parse(Path(audit_module.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not {m for m in imported if m.startswith(("handover.events", "handover.learning"))}
    # and nothing it imports pulls them in either
    code = ("import sys, handover.audit; "
            "assert 'handover.events' not in sys.modules and 'handover.learning' not in sys.modules")
    src = str(Path(audit_module.__file__).parents[1])
    r = subprocess.run([sys.executable, "-c", code], env={"PYTHONPATH": src, "PATH": ""}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_billing_conversation_is_read_through_billing_ops(world, tmp_path):
    fake2 = FakeMeko(strict_datapacks=True, id_prefix="acct2-")
    ops2 = make_ops(tmp_path, fake2, registry="kb2.json")
    env = run_shared(world, billing_ops=ops2)
    fresh, fresh2 = make_ops(tmp_path, world.fake), make_ops(tmp_path, fake2, registry="kb2.json")
    text = audit(fresh, env.ids, SESSION, billing_ops=fresh2)
    assert "### billing (conversation" in text
    assert "billing: no conversation found" not in audit(fresh, env.ids, SESSION, billing_ops=fresh2)
    # without the second account the main account finds no billing conversation
    assert "billing: no conversation found" in audit(fresh, env.ids, SESSION)


def test_demo_access_returns_both_refusals(world, tmp_path):
    fake2 = FakeMeko(strict_datapacks=True, id_prefix="acct2-")
    ops2 = make_ops(tmp_path, fake2, registry="kb2.json")
    env = world.env("shared", billing_ops=ops2)
    events = demo_access(env)
    assert [e["kind"] for e in events] == ["access_denied", "meko_refused"]
    assert events[0]["role"] == "billing" and events[0]["datapack"] == "clinical"
    assert events[1]["account"] == "billing" and "datapack_access_denied" in events[1]["error"]
    assert FOREIGN_ACCOUNT not in str(events) and "<account>" in events[1]["error"]
    assert FOREIGN_ACCOUNT not in env.log.path.read_text()
    # the guard's refusal is traced in Meko, on the billing account
    refused = [m for msgs in fake2.messages.values() for m in msgs if "refused" in str(m.get("metadata"))]
    assert refused


def test_audit_redacts_account_ids_from_refusals(world, tmp_path):
    env = run_shared(world)
    foreign = make_ops(tmp_path, FakeMeko(strict_datapacks=True, id_prefix="acct2-"), registry="kb3.json")
    text = audit(foreign, env.ids, SESSION)
    assert "Meko refused or failed the read" in text and FOREIGN_ACCOUNT not in text and "<account>" in text


def test_demo_access_without_second_account_shows_only_the_guard(world):
    events = demo_access(world.env("shared"))
    assert [e["kind"] for e in events] == ["access_denied"]


def test_cli_audit_export_and_demo_access(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    import handover.cli as cli
    from tests.test_pipeline import _cli_env

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setenv("MEKO_BILLING_TOKEN", "fake-billing-token")
    fake, fake2 = FakeMeko(), FakeMeko(strict_datapacks=True, id_prefix="acct2-")
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "billing_transport_factory", fake2.transport)
    models = plain(1)
    models["pharmacist"] = ScriptedModel([submit(flag())])
    monkeypatch.setattr(cli, "model_factory", lambda settings: models)
    run = CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "8", "--run-id", "c1"])
    assert run.exit_code == 0, run.output
    res = CliRunner().invoke(cli.app, ["audit", "--run-id", "c1", "--arm", "shared", "--admission", "A08"])
    assert res.exit_code == 0, res.output
    assert "scripted reviewer v2" in res.output and "### billing (conversation" in res.output
    res = CliRunner().invoke(cli.app, ["export", "--run-id", "c1"])
    assert res.exit_code == 0, res.output
    bundle = json.loads((tmp_path / "runs" / "c1" / "bundle" / "bundle.json").read_text())
    assert bundle["patients"]["shared"][0]["admission_id"] == "A08"
    res = CliRunner().invoke(cli.app, ["demo-access", "--run-id", "c1"])
    assert res.exit_code == 0, res.output
    assert "access_denied" in res.output and "meko_refused" in res.output
    for text in (res.output, *(f.read_text() for f in (tmp_path / "runs" / "c1").rglob("*.json*"))):
        assert FOREIGN_ACCOUNT not in text


def test_isolated_arm_records_no_shared_learnings_recall(world, tmp_path):
    models = plain(1)
    models["pharmacist"] = ScriptedModel([
        turn(("search_context", {"datapack": "guidelines", "query": "warfarin ibuprofen"})),
        turn(("search_context", {"datapack": "shared_learnings", "query": "warfarin ibuprofen"})),  # refused tool call
        submit(flag(source="guideline", source_ref="warfarin-nsaids"), flag(kind="duplicate", drugs=["Velantrix", "apixaban"])),
    ])
    env = world.env("isolated", models=models)
    P.run_arm(env, ["A08"])
    text = audit(make_ops(tmp_path, world.fake), env.ids, "r1/isolated/A08")
    recalled = text.split("## Recalled at decision time")[1].split("## Learnings")[0]
    assert "searched guidelines" in recalled and "shared_learnings" not in recalled
