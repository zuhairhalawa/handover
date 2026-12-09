"""Compare local models on the shared arm. Synthetic data. Not for clinical use.

Each model runs the same admissions in its own run (``bench-<model>``), scored by the rule-based
scorer (no judge, so a quick bench needs no second model). Ranking: fewest incomplete agents, then
highest valid tool-call rate, then conflict recall, then faster. A model that made no tool calls ranks last.
"""
from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime, timezone
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from handover.agents.runner import SUBMIT_FINDINGS
from handover.agents.tools import PIPELINE, tools_for
from handover.eval.score import RULE_LABEL, score_arms
from handover.pipeline import RunEnv, latest_results, run_arm

NOTICE = "Synthetic data. Not for clinical use."
RANK_RULE = ("Ranked by: fewest incomplete agents first, then highest valid tool-call rate, then conflict "
             "recall, then fewer seconds per patient. A model that made no tool calls ranks last.")
# A turn that ended like this carried tool calls the agent could not run.
INVALID_STOPS = ("bad_tool_json", "max_tokens")


@dataclass
class BenchRow:
    model: str
    recall: float                 # conflict recall, shared arm, rule-based
    valid_tool_call_rate: float   # valid tool calls / all tool calls the model made
    incomplete: int               # agents that ended incomplete
    seconds_per_patient: float
    tool_calls: int = 0           # all tool calls the model made


def bench_run_id(model: str, stamp: str = "") -> str:
    """``bench-<model slug>-<4-hex fingerprint>[-<stamp>]``: lower-case letters, digits and dashes only.

    Meko caps datapack names at 60 characters and the longest name adds 24 to the run id, so the slug
    is cut to 14 characters; the fingerprint of the full model name keeps two models apart.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")[:14].strip("-")
    base = f"bench-{slug}-{hashlib.sha1(model.encode()).hexdigest()[:4]}"
    return f"{base}-{stamp}" if stamp else base


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%m%d%H%M")


def known_tool_names() -> set[str]:
    return {SUBMIT_FINDINGS, *(t.spec.name for role in PIPELINE for t in tools_for(role, shared_enabled=True))}


def tool_call_counts(events: list[dict]) -> tuple[int, int]:
    """(valid, total) tool calls in a run's model_turn events.

    A call is invalid when its turn stopped with broken JSON (or was cut off) or it names a tool that
    does not exist.
    """
    known = known_tool_names()
    valid = total = 0
    for e in events:
        if e.get("kind") != "model_turn":
            continue
        names = e.get("tools") or []
        total += len(names)
        if e.get("stop") not in INVALID_STOPS:
            valid += sum(n in known for n in names)
    return valid, total


def rank(rows: list[BenchRow]) -> list[BenchRow]:
    return sorted(rows, key=lambda r: (r.tool_calls == 0, r.incomplete, -r.valid_tool_call_rate, -r.recall,
                                       r.seconds_per_patient))


def bench_models(models: list[str], admission_ids: list[str], make_env: Callable[[str, str], RunEnv],
                 truth, drugs, stamp: Callable[[], str] = utc_stamp) -> list[BenchRow]:
    """Run the shared arm once per model and return the rows, best first.

    ``make_env(model_name, run_id)`` builds that model's RunEnv under the given run id, which is fresh on
    every invocation (``bench-<model>-<UTC time>``), so earlier results are never reused. Scoring is
    rule-based (no judge).
    """
    rows: list[BenchRow] = []
    when = stamp()
    for name in models:
        env = make_env(name, bench_run_id(name, when))
        started = time.monotonic()
        run_arm(env, admission_ids)
        seconds = time.monotonic() - started
        latest = latest_results(env.out_dir / "results.jsonl")
        results = [latest[a] for a in admission_ids if a in latest]
        recall = score_arms({"shared": results}, truth, drugs)["shared"].all.recall
        valid, total = tool_call_counts(env.log.events())
        rows.append(BenchRow(
            model=name, recall=recall or 0.0, valid_tool_call_rate=valid / total if total else 0.0,
            incomplete=sum(s.status != "ok" for r in results for s in r.stages),
            seconds_per_patient=seconds / len(admission_ids) if admission_ids else 0.0, tool_calls=total))
    return rank(rows)


def write_bench_report(rows: list[BenchRow], path: Path, admission_ids: list[str]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    span = f"{admission_ids[0]} to {admission_ids[-1]}" if admission_ids else "none"
    lines = ["# Local model benchmark", "", NOTICE, "",
             f"Shared arm on {len(admission_ids)} admissions ({span}), local Meko. Recall is conflict recall, "
             f"scored {RULE_LABEL} (no judge), so it is a quick comparison, not the final figure.", "",
             "| Rank | Model | Incomplete agents | Tool calls | Valid tool-call rate | Conflict recall | Seconds per patient |",
             "|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        lines.append(f"| {i} | {r.model} | {r.incomplete} | {r.tool_calls} | "
                     f"{r.valid_tool_call_rate:.0%} | {r.recall:.0%} | {r.seconds_per_patient:.1f} |")
    lines += ["", RANK_RULE, "",
              "Valid tool-call rate: tool calls that were well-formed JSON for a tool that exists, divided by "
              "all tool calls the model made. A turn cut off at max_tokens counts all its calls as invalid; "
              "calls with arguments that fail the tool's schema are not counted as invalid.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
