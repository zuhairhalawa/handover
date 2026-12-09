"""Local model benchmark on the fake stack: ScriptedModel stand-ins, FakeMeko. Synthetic data."""
from __future__ import annotations

import json
import re

import pytest

from handover import bench as B
from handover.data.generate import generate
from handover.events import EventLog
from handover.learning import Ledger, ScriptedReviewer
from handover.meko.fake import FakeMeko
from handover.meko.queue import MemoryQueue
from handover.models.base import ModelTurn, ToolCall
from handover.models.scripted import ScriptedModel
from handover import pipeline as P
from handover.pipeline_scope import sqlite_scoper
from tests.test_pipeline import ROLES, World, plain, submit


def bad_json_turn() -> ModelTurn:
    return ModelTurn(text="", tool_calls=[ToolCall("b0", "submit_findings", {})], input_tokens=1,
                     output_tokens=1, model="scripted", stop="bad_tool_json")


def unknown_tool_turn() -> ModelTurn:
    return ModelTurn(text="", tool_calls=[ToolCall("u0", "launch_missiles", {})], input_tokens=1,
                     output_tokens=1, model="scripted", stop="tool_use")


def broken(n: int) -> dict[str, ScriptedModel]:
    """Every role sends bad JSON three times (two bad turns end the agent), for n patients."""
    return {r: ScriptedModel([bad_json_turn() for _ in range(2 * n)]) for r in ROLES}


def make_world_env(world: World, scripts: dict):
    def make_env(model: str, run_id: str) -> P.RunEnv:
        return world.env(arm="shared", models=scripts[model], run_id=run_id)
    return make_env


def test_run_id_is_safe_and_unique_per_model():
    rid = B.bench_run_id("Qwen/Qwen3 8B:q4")
    assert re.fullmatch(r"bench-qwen-qwen3-8b-[0-9a-f]{4}", rid)  # slug cut to 14 characters
    assert B.bench_run_id("Qwen/Qwen3 8B:q4", "12051015") == rid + "-12051015"
    assert B.bench_run_id("a/b") != B.bench_run_id("a-c")
    a = B.bench_run_id("gemma-4-26b-a4b-it-qat-mlx", "12051950")
    b = B.bench_run_id("gemma-4-26b-a4b-it-qat-mlx-8bit", "12051950")
    assert a != b and re.fullmatch(r"[a-z0-9-]+", a)


def test_bench_run_ids_fit_meko_datapack_names():
    for model in ("gemma-4-26b-a4b-it-qat-mlx", "qwen3.8-27b-mlx", "gpt-oss-20b", "x" * 80):
        prefix = P.arm_prefix(B.bench_run_id(model, B.utc_stamp()), "isolated")
        assert len(P.datapack_name(prefix, "shared_learnings")) <= 60


def test_overlong_run_id_is_refused_before_meko():
    with pytest.raises(ValueError, match="too long"):
        P.arm_prefix("r" * (P.MAX_RUN_ID + 1), "shared")  # refused for both arms, so eval never half-runs
    assert P.arm_prefix("r" * P.MAX_RUN_ID, "isolated")


def test_bench_ranks_the_clean_model_first_and_reports_valid_tool_call_rate(tmp_path):
    world = World(tmp_path)
    _, truth = generate()
    scripts = {"bad-json": broken(2), "clean": plain(2)}
    rows = B.bench_models(["bad-json", "clean"], ["A01", "A02"], make_world_env(world, scripts), truth,
                          world.dataset.drugs, stamp=lambda: "S1")
    assert [r.model for r in rows] == ["clean", "bad-json"]
    clean, bad = rows
    assert clean.valid_tool_call_rate == 1.0 and clean.incomplete == 0
    assert bad.valid_tool_call_rate == 0.0 and bad.incomplete == 8
    assert clean.seconds_per_patient >= 0 and 0.0 <= clean.recall <= 1.0
    # separate runs, never mixed
    assert (tmp_path / B.bench_run_id("clean", "S1") / "shared" / "results.jsonl").exists()
    assert (tmp_path / B.bench_run_id("bad-json", "S1") / "shared" / "results.jsonl").exists()


def test_unknown_tool_calls_count_as_invalid(tmp_path):
    world = World(tmp_path)
    _, truth = generate()
    one = {r: ScriptedModel([unknown_tool_turn(), submit()]) for r in ROLES}
    rows = B.bench_models(["m"], ["A01"], make_world_env(world, {"m": one}), truth, world.dataset.drugs,
                          stamp=lambda: "S1")
    # per agent: 1 unknown (invalid) + 1 submit (valid) -> 4 of 8
    assert rows[0].valid_tool_call_rate == 0.5 and rows[0].incomplete == 0


def test_ranking_ties_break_on_recall_then_incomplete_then_speed():
    R = B.BenchRow
    rows = [R("slow", 0.5, 1.0, 0, 9.0, 10), R("fast", 0.5, 1.0, 0, 1.0, 10), R("lessrecall", 0.2, 1.0, 0, 0.1, 10),
            R("incomplete", 0.5, 1.0, 2, 0.1, 10), R("badjson", 0.9, 0.5, 0, 0.1, 10)]
    assert [r.model for r in B.rank(rows)] == ["fast", "slow", "lessrecall", "badjson", "incomplete"]


def test_completing_every_agent_beats_one_valid_call_with_many_incomplete():
    R = B.BenchRow
    rows = [R("one-valid", 0.9, 1.0, 7, 0.1, 1), R("steady", 0.3, 0.95, 0, 5.0, 40)]
    assert [r.model for r in B.rank(rows)] == ["steady", "one-valid"]


def test_text_only_model_ranks_last_and_does_not_crash(tmp_path):
    world = World(tmp_path)
    _, truth = generate()
    text = ModelTurn(text="I think it is fine.", tool_calls=[], input_tokens=1, output_tokens=1,
                     model="scripted", stop="end")
    chatty = {r: ScriptedModel([text] * 4) for r in ROLES}
    rows = B.bench_models(["chatty", "ok"], ["A01"], make_world_env(world, {"chatty": chatty, "ok": plain(1)}),
                          truth, world.dataset.drugs, stamp=lambda: "S1")
    assert [r.model for r in rows] == ["ok", "chatty"]
    assert rows[1].tool_calls == 0 and rows[1].valid_tool_call_rate == 0.0 and rows[1].incomplete == 4
    assert rows[0].tool_calls == 4


def test_second_invocation_gets_fresh_run_dirs_and_numbers(tmp_path):
    world = World(tmp_path)
    _, truth = generate()
    first = B.bench_models(["m"], ["A01"], make_world_env(world, {"m": plain(1)}), truth, world.dataset.drugs,
                           stamp=lambda: "T1")
    second = B.bench_models(["m"], ["A01"], make_world_env(world, {"m": broken(1)}), truth, world.dataset.drugs,
                            stamp=lambda: "T2")
    assert (tmp_path / B.bench_run_id("m", "T1")).is_dir() and (tmp_path / B.bench_run_id("m", "T2")).is_dir()
    assert first[0].valid_tool_call_rate == 1.0 and first[0].incomplete == 0
    assert second[0].valid_tool_call_rate == 0.0 and second[0].incomplete == 4


def test_report_has_table_rule_and_notice(tmp_path):
    rows = [B.BenchRow("clean", 0.25, 1.0, 0, 2.5, 4), B.BenchRow("bad", 0.0, 0.0, 8, 0.1, 6)]
    path = B.write_bench_report(rows, tmp_path / "runs" / "model-bench.md", ["A01", "A02"])
    text = path.read_text(encoding="utf-8")
    assert text.index("clean") < text.index("bad")
    assert "Synthetic data. Not for clinical use." in text
    assert "rule-based (unjudged)" in text and "valid tool-call rate" in text.lower()
    assert "Tool calls" in text and "fewest incomplete agents first" in text
    assert "max_tokens" in text and "schema" in text
    assert "A01" in text and "100%" in text


def _cli_env(monkeypatch, tmp_path, url="http://127.0.0.1:7777/mcp"):
    monkeypatch.chdir(tmp_path)
    for k, v in {"MEKO_URL": url, "MEKO_TOKEN": "", "MEKO_BILLING_TOKEN": "", "MODEL_BACKEND": "local",
                 "LOCAL_MODEL_URL": "", "LOCAL_MODEL_NAME": "", "ANTHROPIC_API_KEY": ""}.items():
        monkeypatch.setenv(k, v)


def test_cli_bench_models_on_fake_stack(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "transport_factory", FakeMeko().transport)
    scripts = {"bad": broken(1), "good": plain(1)}
    monkeypatch.setattr(cli, "model_factory", lambda settings: scripts[settings.local_model_name])
    res = CliRunner().invoke(cli.app, ["bench-models", "--models", "bad,good", "--patients", "1"])
    assert res.exit_code == 0, res.output
    text = (tmp_path / "runs" / "model-bench.md").read_text(encoding="utf-8")
    assert text.index("good") < text.index("bad")
    good_run = next((tmp_path / "runs").glob("bench-good-*"))
    assert (good_run / "shared" / "results.jsonl").exists()
    meta = json.loads((good_run / "shared" / "run_meta.json").read_text())
    assert meta["model"] == "good"


def test_cli_bench_builds_no_billing_account(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setenv("MEKO_BILLING_TOKEN", "billing-token-for-test")
    fake = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    calls = []
    monkeypatch.setattr(cli, "billing_transport_factory", lambda: calls.append(1))
    monkeypatch.setattr(cli, "model_factory", lambda settings: plain(1))
    res = CliRunner().invoke(cli.app, ["bench-models", "--models", "m", "--patients", "1"])
    assert res.exit_code == 0, res.output
    assert not calls


def test_cli_bench_reports_existing_learnings_cleanly(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setattr(cli, "transport_factory", FakeMeko().transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: plain(1))
    monkeypatch.setattr(P, "foreign_learnings", lambda env: ["learning-old-L001"])
    res = CliRunner().invoke(cli.app, ["bench-models", "--models", "m", "--patients", "1"])
    assert res.exit_code == 1 and "learning-old-L001" in res.output and "Traceback" not in res.output


def test_cli_bench_models_refuses_cloud(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import handover.cli as cli

    _cli_env(monkeypatch, tmp_path)
    res = CliRunner().invoke(cli.app, ["bench-models", "--models", "a", "--cloud"])
    assert res.exit_code != 0 and "Cloud" in res.output
    _cli_env(monkeypatch, tmp_path, url="https://mcp.mekodata.ai/mcp")
    res = CliRunner().invoke(cli.app, ["bench-models", "--models", "a"])
    assert res.exit_code != 0 and "local Meko" in res.output
    assert not (tmp_path / "runs" / "model-bench.md").exists()
