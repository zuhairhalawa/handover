"""Replay bundle export. Synthetic data."""
from __future__ import annotations

import json

from handover import pipeline as P
from handover.data.generate import generate
from handover.eval.report import write_report
from handover.eval.score import score_arms
from handover.export import assert_no_ground_truth, export_bundle, export_record, strip_personal
from tests.test_audit import run_shared
from tests.test_pipeline import world  # noqa: F401
import pytest


def keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from keys(v)


def make_run(world):
    env = run_shared(world)
    (env.out_dir / "run_meta.json").write_text(json.dumps({"model": "scripted", "meko_target": "local"}))
    dataset, truth = generate()
    results = list(P.latest_results(env.out_dir / "results.jsonl").values())
    write_report(score_arms({"shared": results}, truth, dataset.drugs), env.out_dir.parent, {"run_id": "r1"})
    return env


def test_bundle_has_the_required_shape_and_no_ground_truth(world, tmp_path):
    env = make_run(world)
    path = export_bundle(env.out_dir.parent, tmp_path / "out")
    bundle = json.loads(path.read_text())
    assert set(bundle) >= {"run", "patients", "learnings", "scores", "dataset"}
    assert bundle["run"]["run_id"] == "r1" and bundle["run"]["arms"]["shared"]["model"] == "scripted"
    (patient,) = bundle["patients"]["shared"]
    assert patient["admission_id"] == "A08" and patient["status"] == "ok"
    assert [s["role"] for s in patient["stages"]] == ["intake", "pharmacist", "discharge", "billing"]
    stage = patient["stages"][1]
    assert set(stage) >= {"role", "status", "findings", "steps", "tokens", "tool_calls", "seconds", "events"}
    kinds = {e["kind"] for e in stage["events"]}
    assert {"model_turn", "tool_call", "learning_approved"} <= kinds
    statuses = {e["candidate"]["id"]: e["status"] for e in bundle["learnings"]["shared"]}
    assert statuses == {"L001": "rejected", "L002": "approved"}  # the guideline-sourced one is turned down
    assert "hospital_judgments" in bundle["scores"]["arms"]["shared"]
    assert "patients" in bundle["dataset"] and "ground_truth" not in set(keys(bundle))
    assert json.loads((tmp_path / "out" / "dataset.json").read_text()) == bundle["dataset"]
    assert "ground_truth" not in set(keys(json.loads((tmp_path / "out" / "dataset.json").read_text())))


def test_ground_truth_key_is_refused_and_personal_fields_stripped():
    with pytest.raises(AssertionError):
        assert_no_ground_truth({"a": [{"b": {"ground_truth": 1}}]})
    assert strip_personal({"id": 1, "user_id": "u", "x": [{"user_email": "e", "ok": 2}]}) == {"id": 1, "x": [{"ok": 2}]}


def test_stage_events_carry_tool_calls_with_args_and_results(world, tmp_path):
    env = make_run(world)
    bundle = json.loads(export_bundle(env.out_dir.parent, tmp_path / "out").read_text())
    (patient,) = bundle["patients"]["shared"]
    for stage in patient["stages"]:
        calls = [e for e in stage["events"] if e["kind"] == "tool_call"]
        assert calls, stage["role"]
        assert all(e["admission_id"] == "A08" and e["role"] == stage["role"] for e in calls)
        assert all("args" in e and isinstance(e["content"], str) for e in calls)


def test_a_recorded_run_can_be_scored_again_and_leaves_out_the_raw_logs(world, tmp_path):
    run_dir = make_run(world).out_dir.parent
    out = export_record(run_dir, tmp_path / "recorded" / run_dir.name)
    names = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert {"bundle.json", "dataset.json", "scores.json", "report.md", "shared/results.jsonl",
            "shared/run_meta.json"} <= set(names)
    assert not [n for n in names if n.endswith("events.jsonl") or "/db/" in n]
    assert (out / "shared" / "results.jsonl").read_text() == (run_dir / "shared" / "results.jsonl").read_text()


def test_a_result_file_with_a_personal_field_is_not_recorded(world, tmp_path):
    run_dir = make_run(world).out_dir.parent
    meta = run_dir / "shared" / "run_meta.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "user_email": "someone@example.com"}))
    with pytest.raises(ValueError, match="user_email"):
        export_record(run_dir, tmp_path / "recorded" / run_dir.name)
    assert not (tmp_path / "recorded" / run_dir.name / "shared" / "run_meta.json").exists()
