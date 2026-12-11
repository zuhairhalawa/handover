"""Command line entry point: `uv run handover <command>`."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

import httpx
import typer

from handover.config import Settings
from handover.events import EventLog
from handover.meko.budget import CLOUD_LIMITS, CallBudget
from handover.meko.client import MekoClient, MekoError
from handover.meko.ops import MekoOps
from handover.paths import billing_usage_file, research_dir, usage_file
from handover.probe import run_probe

if TYPE_CHECKING:
    from handover.models.base import ModelClient


def transport_factory() -> httpx.BaseTransport | None:
    """Hook for tests: return a transport (e.g. FakeMeko's) to keep the CLI off the network."""
    return None


def billing_transport_factory() -> httpx.BaseTransport | None:
    """Hook for tests: the transport for the second (billing) Meko account."""
    return None


def model_factory(settings: Settings) -> "ModelClient":
    """Hook for tests: the model client for ``settings.model_backend``."""
    if settings.model_backend == "claude":
        from handover.models.claude import ClaudeModel
        return ClaudeModel(effort=settings.claude_effort)
    from handover.models.local import LocalModel
    return LocalModel(settings.local_model_url, settings.local_model_name)


JUDGE_BACKENDS = ("claude", "local", "none")


def judge_factory(settings: Settings, backend: str) -> tuple["ModelClient", str]:
    """Hook for tests: the judge model client for hospital-specific scoring, and its model name."""
    if backend == "claude":
        from handover.models.claude import MODEL, ClaudeModel
        return ClaudeModel(effort=settings.claude_effort), MODEL
    from handover.eval.judge import JUDGE_MAX_TOKENS
    from handover.models.local import LocalModel
    return (LocalModel(settings.local_model_url, settings.local_model_name, max_tokens=JUDGE_MAX_TOKENS),
            settings.local_model_name)


def _judge_backend(settings: Settings, judge_backend: str | None) -> str:
    backend = judge_backend or settings.model_backend
    if backend not in JUDGE_BACKENDS:
        _fail(f"--judge-backend must be one of {', '.join(JUDGE_BACKENDS)} (got {backend!r}).")
    return backend


BUDGET_RESET_HELP = ("Meko Cloud: run although the lifetime usage file (.meko_usage.json) is missing and the "
                     "account was used before; counting restarts at zero.")
RESET_OPTION = typer.Option(False, "--i-know-budget-reset", help=BUDGET_RESET_HELP)

JUDGE_HELP = "Judge for hospital-specific flags: claude, local or none (rule-based). Default: MODEL_BACKEND."

app = typer.Typer(help="Handover engine. Synthetic data only.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Handover engine. Synthetic data only."""


@app.command()
def probe(i_know_budget_reset: bool = typer.Option(False, "--i-know-budget-reset", help=BUDGET_RESET_HELP)) -> None:
    """List what the configured Meko server offers and check our expected tools."""
    settings = Settings.from_env()
    cloud = settings.meko_target == "cloud"
    budget = CallBudget(CLOUD_LIMITS, usage_file()) if cloud else None
    client = MekoClient(
        settings.meko_url,
        settings.meko_token,
        log=EventLog(settings.runs_dir / "probe-events.jsonl"),
        budget=budget,
        transport=transport_factory(),
    )
    target = settings.meko_target
    ops = MekoOps(client, registry_path=settings.runs_dir / ".kb_registry.json")
    if cloud:
        _check_budget_file(ops, usage_file(), i_know_budget_reset)
    try:
        report = run_probe(ops, client, research_dir(), target)
    except MekoError as e:
        typer.echo(f"probe failed: {e}", err=True)
        raise typer.Exit(1)
    typer.echo(f"target: {target} ({settings.meko_url})")
    typer.echo(f"tools: {len(report.tools)}")
    typer.echo(f"missing expected: {', '.join(report.missing_expected) or 'none'}")
    typer.echo(f"amp: present={report.has_amp} usable={report.amp_usable}")
    typer.echo(f"selflearning: present={report.has_selflearning} usable={report.selflearning_usable}")
    for note in report.notes:
        typer.echo(f"note: {note}")
    typer.echo(f"wrote research/meko-tools-{target}.json and research/meko-probe-{target}.md")


# -- seed / run ----------------------------------------------------------------------------------

def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _check_budget_file(ops: MekoOps, usage: Path, allow_reset: bool) -> None:
    """Refuse a Cloud command when the lifetime usage file is missing but the account was used before
    (it lists ``showcase-*`` datapacks): starting from zero would let the budget overspend the plan."""
    if allow_reset or usage.exists():
        return
    try:
        names = [str(dp.get("datapack_name", "")) for dp in ops.list_datapacks() if isinstance(dp, dict)]
    except MekoError as e:
        usage.unlink(missing_ok=True)  # the listing's own count must not look like a restored file
        _fail(f"Could not check the Meko account before a Cloud run: {e}")
    if any(n.startswith("showcase-") for n in names):
        usage.unlink(missing_ok=True)
        _fail(f"The lifetime budget file is missing ({usage}) but this Meko account already has showcase-* "
              "datapacks; restore it or pass --i-know-budget-reset.")


def _make_ops(settings: Settings, token: str | None, transport, cloud: bool, usage: Path, registry: Path,
              log: EventLog) -> MekoOps:
    budget = CallBudget(CLOUD_LIMITS, usage) if cloud else None
    client = MekoClient(settings.meko_url, token, log=log, budget=budget, transport=transport)
    http = httpx.Client(transport=transport) if transport is not None else None
    amp_state = registry.with_name(".amp_admin" + ("_billing" if "billing" in registry.name else "") + ".json")
    return MekoOps(client, registry_path=registry, http=http, amp_state_path=amp_state)


def _accounts(settings: Settings, cloud: bool, log: EventLog | None,
              allow_budget_reset: bool = False) -> tuple[MekoOps, MekoOps | None]:
    """The main account's ops and, when MEKO_BILLING_TOKEN is set, the billing account's. On Cloud, each
    account's lifetime usage file must exist once the account has been used (see _check_budget_file)."""
    ops = _make_ops(settings, settings.meko_token, transport_factory(), cloud, usage_file(),
                    settings.runs_dir / ".kb_registry.json", log)  # type: ignore[arg-type]
    if cloud:
        _check_budget_file(ops, usage_file(), allow_budget_reset)
    billing = None
    if settings.meko_billing_token:
        billing = _make_ops(settings, settings.meko_billing_token, billing_transport_factory(), cloud,
                            billing_usage_file(), settings.runs_dir / ".kb_registry_billing.json", log)  # type: ignore[arg-type]
        if cloud:
            _check_budget_file(billing, billing_usage_file(), allow_budget_reset)
    return ops, billing


@app.command("seed")
def seed_cmd(prefix: str = typer.Option(..., "--prefix", help="Datapack name prefix."),
             i_know_budget_reset: bool = RESET_OPTION) -> None:
    """Ensure the five datapacks and upload the guidelines (idempotent)."""
    from handover.data.generate import generate
    from handover.meddb.sqlite import SQLiteMedDB
    from handover.pipeline import seed

    from handover.pipeline import SHOWCASE_PREFIX

    settings = Settings.from_env()
    cloud = settings.meko_target == "cloud"
    if cloud and not settings.meko_token:
        _fail("Meko Cloud needs MEKO_TOKEN.")
    if cloud and prefix != SHOWCASE_PREFIX:
        # Cloud datapack slots are lifetime: only the fixed showcase set is ever created there.
        _fail(f"On Meko Cloud the prefix must be {SHOWCASE_PREFIX!r} (got {prefix!r}).")
    log = EventLog(settings.runs_dir / f"seed-{prefix}-events.jsonl")
    ops, billing = _accounts(settings, cloud, log, i_know_budget_reset)
    dataset, _ = generate()
    try:
        ids = seed(ops, SQLiteMedDB(settings.runs_dir / prefix / "med.sqlite"), dataset, prefix,
                   billing_ops=billing)
    except MekoError as e:
        _fail(f"seed failed: {e}")
    for name in sorted(ids):
        typer.echo(f"{name}: {ids[name]}")


def _check_target(settings: Settings, cloud: bool) -> None:
    if cloud and not settings.meko_token:
        _fail("--cloud requires MEKO_TOKEN.")
    if cloud and settings.meko_target != "cloud":
        _fail("--cloud requires MEKO_URL to point at Meko Cloud.")
    if not cloud and settings.meko_target == "cloud":
        _fail("MEKO_URL points at Meko Cloud: pass --cloud so the call budget applies.")


def _write_run_meta(settings: Settings, out_dir: Path, patients: str) -> None:
    """Record the facts the report needs, at run start (the report must not read today's environment)."""
    import inspect
    import json
    from datetime import datetime, timezone

    from handover.data.generate import generate
    from handover.models.claude import MODEL

    path = out_dir / "run_meta.json"
    claude = settings.model_backend == "claude"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    current = {"model_backend": settings.model_backend, "model": MODEL if claude else settings.local_model_name,
               "effort": settings.claude_effort if claude else None, "meko_target": settings.meko_target,
               "patients": patients}
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = None
    if meta is None:
        meta = {**current, "seed": inspect.signature(generate).parameters["seed"].default, "started_at": now}
    elif {k: meta.get(k) for k in current} != current:  # a resume with other settings: keep the original, note this
        meta.setdefault("resumed_with", []).append({**current, "at": now})
    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


def _build_env(settings: Settings, arm: str, run_id: str, cloud: bool, allow_existing_learnings: bool,
               patients: str = "", dataset=None, allow_budget_reset: bool = False):
    """Seed the datapacks and build the RunEnv for one arm of one run (writes run_meta.json first)."""
    from handover.data.generate import generate
    from handover.learning import Ledger, ScriptedReviewer
    from handover.meko.queue import MemoryQueue
    from handover.pipeline import RunEnv, arm_prefix, guideline_docs, seed
    from handover.pipeline_scope import sqlite_scoper

    out_dir = settings.runs_dir / run_id / arm
    _write_run_meta(settings, out_dir, patients)
    log = EventLog(out_dir / "events.jsonl")
    ops, billing = _accounts(settings, cloud, log, allow_budget_reset)
    if dataset is None:
        dataset, _ = generate()
    try:
        ids = seed(ops, None, dataset, arm_prefix(run_id, arm, cloud), billing_ops=billing)
    except MekoError as e:
        _fail(f"seed failed: {e}")
    ledger = Ledger(out_dir / "ledger.json")
    return RunEnv(
        run_id=run_id, arm=arm, ops=ops, billing_ops=billing, ids=ids,  # type: ignore[arg-type]
        scoped_db=sqlite_scoper(dataset.tables(), out_dir / "db"), model=model_factory(settings),
        reviewer=ScriptedReviewer(set(guideline_docs()), ledger), ledger=ledger, log=log,
        queue=MemoryQueue(ops, log), out_dir=out_dir, allow_existing_learnings=allow_existing_learnings,
    )


def _run_one_arm(settings: Settings, arm: str, admissions: list[str], run_id: str, cloud: bool,
                 allow_existing_learnings: bool, patients: str = "", allow_budget_reset: bool = False) -> list:
    from handover.pipeline import ExistingLearnings, run_arm

    env = _build_env(settings, arm, run_id, cloud, allow_existing_learnings, patients,
                     allow_budget_reset=allow_budget_reset)
    out_dir = env.out_dir
    try:
        results = run_arm(env, admissions)
    except ExistingLearnings as e:
        _fail(str(e))
    done = sum(r.status == "ok" for r in results)
    typer.echo(f"{arm}: {done}/{len(results)} complete; results in {out_dir / 'results.jsonl'}")
    for r in results:
        if r.status != "ok":
            typer.echo(f"  {r.admission_id}: incomplete ({r.reason})")
    return results


@app.command("run")
def run_cmd(
    arm: str = typer.Option(..., "--arm", help="shared or isolated."),
    patients: str = typer.Option("1-40", "--patients", help="Admissions, e.g. 1-40 or 2,5-7."),
    run_id: str = typer.Option(..., "--run-id", help="Name of this run (local datapack prefix)."),
    cloud: bool = typer.Option(False, "--cloud", help="Run on Meko Cloud with the call budget."),
    allow_existing_learnings: bool = typer.Option(
        False, "--allow-existing-learnings", help="Shared arm: accept learnings left by other runs."),
    i_know_budget_reset: bool = RESET_OPTION,
) -> None:
    """Run admissions through the four agents for one arm."""
    from handover.pipeline import parse_patients

    if arm not in ("shared", "isolated"):
        _fail("--arm must be shared or isolated.")
    try:
        admissions = parse_patients(patients)
    except ValueError as e:
        _fail(f"--patients: {e}")
    settings = Settings.from_env()
    _check_target(settings, cloud)
    _run_one_arm(settings, arm, admissions, run_id, cloud, allow_existing_learnings, patients, i_know_budget_reset)


# -- eval / score --------------------------------------------------------------------------------

def _score_run(settings: Settings, run_id: str, judge_backend: str = "none") -> Path:
    """Score the arms' results.jsonl under runs/<run_id>/ and write scores.json + report.md.

    Model, effort, Meko target and start time come from each arm's run_meta.json, never from today's environment.
    """
    import inspect
    import json
    from datetime import datetime, timezone

    from handover.data.generate import generate
    from handover.eval.report import write_report
    from handover.eval.score import OwnRecord, score_arms
    from handover.learning import SCRIPTED_REVIEWER_RULE, approved_lessons
    from handover.pipeline import arm_prefix, latest_results

    run_dir = settings.runs_dir / run_id
    dataset, truth = generate()
    results, mtimes, metas = {}, [], {}
    lessons = {arm: approved_lessons(run_dir / arm / "ledger.json", run_id) for arm in ("isolated", "shared")}
    for arm in ("isolated", "shared"):
        path = run_dir / arm / "results.jsonl"
        rs = list(latest_results(path).values())
        if not rs:
            continue
        results[arm] = rs
        mtimes.append(path.stat().st_mtime)
        try:
            metas[arm] = json.loads((run_dir / arm / "run_meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metas[arm] = {}
    if not results:
        _fail(f"No results found under {run_dir}. Run `handover eval` or `handover run` first.")
    judge, judge_model = judge_factory(settings, judge_backend) if judge_backend != "none" else (None, "")
    scores = score_arms(results, truth, dataset.drugs, judge=judge, judge_model=judge_model,
                        cache_path=run_dir / "judge_cache.json", own=OwnRecord(dataset.notes, dataset.admissions),
                        lessons=lessons)
    note = "not recorded (no run_meta.json)"
    models = {m.get("model") or note for m in metas.values()}
    efforts = {(m.get("effort") or ("not applicable (local model)" if m.get("model") else note)) for m in metas.values()}
    targets = {m.get("meko_target") or note for m in metas.values()}
    starts = [m["started_at"] for m in metas.values() if m.get("started_at")]
    cloud = "cloud" in targets
    meta = {
        "run_id": run_id,
        "run_started": min(starts) if starts else note,
        "results_last_written": datetime.fromtimestamp(max(mtimes), timezone.utc).date().isoformat() + " (UTC date)",
        "patients": ", ".join(f"{a}: {m.get('patients') or note}" for a, m in metas.items()),
        "resume_warnings": [f"{a} was resumed with different settings ({', '.join(sorted({k for r in m['resumed_with'] for k in r if k != 'at' and r[k] != m.get(k)}))}); the figures above use the original run's record."
                            for a, m in metas.items() if m.get("resumed_with")],
        "seed": inspect.signature(generate).parameters["seed"].default,
        "model": ", ".join(sorted(models)),
        "effort": ", ".join(sorted(efforts)),
        "meko_target": ", ".join(sorted(targets)),
        "reviewer_rule": SCRIPTED_REVIEWER_RULE,
        "datapack_prefixes": {a: arm_prefix(run_id, a, cloud) for a in results},
    }
    write_report(scores, run_dir, meta)
    return run_dir


@app.command("score")
def score_cmd(run_id: str = typer.Option(..., "--run-id", help="Run to score."),
              judge_backend: str | None = typer.Option(None, "--judge-backend", help=JUDGE_HELP)) -> None:
    """Score existing results for a run (no agents are run) and write the report."""
    settings = Settings.from_env()
    run_dir = _score_run(settings, run_id, _judge_backend(settings, judge_backend))
    typer.echo(f"wrote {run_dir / 'scores.json'} and {run_dir / 'report.md'}")


@app.command("eval")
def eval_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Name of this run."),
    patients: str = typer.Option("1-40", "--patients", help="Admissions, e.g. 1-40."),
    cloud: bool = typer.Option(False, "--cloud", help="Run on Meko Cloud with the call budget."),
    allow_existing_learnings: bool = typer.Option(
        False, "--allow-existing-learnings", help="Shared arm: accept learnings left by other runs."),
    judge_backend: str | None = typer.Option(None, "--judge-backend", help=JUDGE_HELP),
    i_know_budget_reset: bool = RESET_OPTION,
) -> None:
    """Run both arms (isolated, then shared), then score them and write the report."""
    from handover.pipeline import parse_patients

    try:
        admissions = parse_patients(patients)
    except ValueError as e:
        _fail(f"--patients: {e}")
    settings = Settings.from_env()
    backend = _judge_backend(settings, judge_backend)
    _check_target(settings, cloud)
    for arm in ("isolated", "shared"):
        _run_one_arm(settings, arm, admissions, run_id, cloud, allow_existing_learnings, patients, i_know_budget_reset)
    run_dir = _score_run(settings, run_id, backend)
    typer.echo(f"wrote {run_dir / 'scores.json'} and {run_dir / 'report.md'}")


@app.command("judge-check")
def judge_check_cmd(
    judge_backend: str | None = typer.Option(None, "--judge-backend", help="Judge to check: claude or local. "
                                             "Default: MODEL_BACKEND."),
) -> None:
    """Run the judge on the built-in calibration set and write runs/judge-check.md (agreement per pattern)."""
    from handover.eval.calibration import run_check, summarize, write_check_report
    from handover.eval.judge import HospitalJudge

    settings = Settings.from_env()
    backend = _judge_backend(settings, judge_backend)
    if backend == "none":
        _fail("judge-check needs a judge model: --judge-backend claude or local.")
    client, model_name = judge_factory(settings, backend)
    judge = HospitalJudge(client, model_name, settings.runs_dir / "judge_check_cache.json")
    rows = run_check(judge)
    path = write_check_report(rows, settings.runs_dir / "judge-check.md", model_name)
    a = summarize(rows)["all"]
    typer.echo(f"{model_name}: agreement {a['agree']}/{a['n']} ({a['accuracy']:.0%}), false positives "
               f"{a['false_positives']}, false negatives {a['false_negatives']}, judge errors {a['judge_errors']}")
    typer.echo(f"wrote {path}")


# -- bench-models ------------------------------------------------------------------------------------

@app.command("bench-models")
def bench_models_cmd(
    models: str = typer.Option(..., "--models", help="Local model names, comma separated: a,b,c."),
    patients: str = typer.Option("1-5", "--patients", help="Admissions, e.g. 1-5."),
    cloud: bool = typer.Option(False, "--cloud", help="Not allowed: benchmarks never use Cloud quota."),
) -> None:
    """Compare local models on the shared arm (local Meko, rule-based scoring) and write runs/model-bench.md."""
    import dataclasses

    from handover.bench import bench_models, write_bench_report
    from handover.data.generate import generate
    from handover.pipeline import parse_patients

    if cloud:
        _fail("bench-models runs on local Meko only: benchmarks must not spend Meko Cloud quota.")
    names = [m.strip() for m in models.split(",") if m.strip()]
    if not names:
        _fail("--models needs at least one model name.")
    try:
        admissions = parse_patients(patients)
    except ValueError as e:
        _fail(f"--patients: {e}")
    settings = Settings.from_env()
    if settings.meko_target == "cloud":
        _fail("bench-models runs on local Meko only: MEKO_URL points at Meko Cloud.")
    dataset, truth = generate()

    def make_env(model_name: str, run_id: str):
        # local only: no billing (second) account, whatever MEKO_BILLING_TOKEN says
        s = dataclasses.replace(settings, model_backend="local", local_model_name=model_name,
                                meko_billing_token=None)
        return _build_env(s, "shared", run_id, False, False, patients, dataset)

    from handover.pipeline import ExistingLearnings
    try:
        rows = bench_models(names, admissions, make_env, truth, dataset.drugs)
    except ExistingLearnings as e:
        _fail(str(e))
    path = write_bench_report(rows, settings.runs_dir / "model-bench.md", admissions)
    for i, r in enumerate(rows, 1):
        typer.echo(f"{i}. {r.model}: incomplete {r.incomplete}, valid tool calls {r.valid_tool_call_rate:.0%} "
                   f"of {r.tool_calls}, recall {r.recall:.0%}, {r.seconds_per_patient:.1f} s/patient")
    typer.echo(f"wrote {path}")


# -- audit / export / demo-access ------------------------------------------------------------------

def _existing_ids(ops: MekoOps, billing: MekoOps | None, prefix: str) -> dict[str, str]:
    """Datapack ids by logical name, looked up (never created) by the run's prefix."""
    from handover.pipeline import LOGICAL, datapack_name

    ids: dict[str, str] = {}
    for logical in LOGICAL:
        o = billing if logical == "billing" and billing is not None else ops
        name = datapack_name(prefix, logical)
        found = [dp for dp in o.list_datapacks() if dp.get("datapack_name") == name]
        if not found:
            _fail(f"No datapack named {name!r} on Meko. Check --run-id, --arm and --cloud.")
        ids[logical] = str(found[0]["datapack_id"])
    return ids


def _fresh_accounts(settings: Settings, cloud: bool, allow_budget_reset: bool = False
                    ) -> tuple[MekoOps, MekoOps | None]:
    """New client and ops per call, with no event log: a fresh process by construction."""
    return _accounts(settings, cloud, None, allow_budget_reset)


@app.command("audit")
def audit_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Run to audit."),
    arm: str = typer.Option(..., "--arm", help="shared or isolated."),
    admission: str = typer.Option(..., "--admission", help="Admission, e.g. A08."),
    flag: int | None = typer.Option(None, "--flag", help="Only the recall replay for this flag number."),
    replay: bool = typer.Option(False, "--replay", help="Also search again now (costs searches)."),
    cloud: bool = typer.Option(False, "--cloud", help="Audit on Meko Cloud with the call budget."),
    i_know_budget_reset: bool = RESET_OPTION,
) -> None:
    """Rebuild one patient's story from Meko alone (no local run files)."""
    from handover.audit import audit
    from handover.pipeline import arm_prefix

    if arm not in ("shared", "isolated"):
        _fail("--arm must be shared or isolated.")
    settings = Settings.from_env()
    _check_target(settings, cloud)
    ops, billing = _fresh_accounts(settings, cloud, i_know_budget_reset)
    if cloud:
        typer.echo("Expected Meko calls: about 25 list/get calls (2 conversations, 5 datapack lookups, 3 conversation "
                   "lists, one get per agent, 3 memory lists) plus one search per approved learning"
                   + (" and 2 searches per flag (--replay)." if replay else "."), err=True)
    try:
        ids = _existing_ids(ops, billing, arm_prefix(run_id, arm, cloud))
        text = audit(ops, ids, f"{run_id}/{arm}/{admission}", flag_index=flag, billing_ops=billing, replay=replay)
    except (MekoError, ValueError) as e:
        _fail(f"audit failed: {e}")
    typer.echo(text)


@app.command("export")
def export_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Run to export."),
    out: Path | None = typer.Option(None, "--out", help="Output folder (default runs/<run-id>/bundle)."),
) -> None:
    """Write bundle.json and dataset.json for the replay UI (see docs/bundle-format.md)."""
    from handover.export import export_bundle

    settings = Settings.from_env()
    run_dir = settings.runs_dir / run_id
    if not run_dir.is_dir():
        _fail(f"No run folder {run_dir}.")
    path = export_bundle(run_dir, out or run_dir / "bundle")
    typer.echo(f"wrote {path} and {path.with_name('dataset.json')}")


@app.command("record")
def record_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Scored run, or Meko Cloud showcase run, to record."),
    out: Path | None = typer.Option(None, "--out", help="Output folder (default recorded/<run-id>)."),
) -> None:
    """Write what a reader needs to check a run into recorded/<run-id>/ (no raw event logs, no databases).

    A Meko Cloud showcase run is recorded as one file, cloud.json: counts, times and sentences, no Meko ids."""
    from handover.export import export_record
    from handover.paths import project_root

    run_dir = Settings.from_env().runs_dir / run_id
    target = out or project_root() / "recorded" / run_id
    if (run_dir / "showcase.json").is_file():  # a Meko Cloud showcase run: one summary file, no ids
        import json

        from handover.showcase import cloud_summary
        try:
            summary = cloud_summary(run_dir)
        except ValueError as e:
            _fail(str(e))
        target.mkdir(parents=True, exist_ok=True)
        (target / "cloud.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        typer.echo(f"wrote {target / 'cloud.json'}")
        return
    if not (run_dir / "scores.json").is_file():
        _fail(f"No scored run at {run_dir}: run `handover score` first.")
    try:
        path = export_record(run_dir, target)
    except ValueError as e:
        _fail(str(e))
    typer.echo(f"wrote {path}")


@app.command("site")
def site_cmd(
    run_id: str | None = typer.Option(None, "--run-id", help="Build from runs/<run-id>/ (it must be scored)."),
    bundle: Path | None = typer.Option(None, "--bundle", help="Build from a bundle.json written by `handover export`."),
    out: Path = typer.Option(Path("site"), "--out", help="Folder for the pages (default: site/)."),
    also: list[str] = typer.Option([], "--also", help="Another scored run of the same comparison, as a run id or a "
                                   "path to its scores.json. The results page lists it as a repeat. May be given more than once."),
    cloud: list[str] = typer.Option([], "--cloud", help="A Meko Cloud showcase run for the Meko Cloud page, as a run id "
                                    "or a path to its cloud.json. May be given more than once."),
    second_read: Path | None = typer.Option(None, "--second-read", help="A second reading of the judged flags "
                                            "(recorded/judge-second-read.json). The results page gives its counts."),
) -> None:
    """Build the replay site: seven static pages from one recorded run. No keys, no network."""
    import json
    import tempfile

    from handover.export import export_bundle
    from handover.site.build import build_site
    from handover.site.data import SiteError

    if (run_id is None) == (bundle is None):
        _fail("pass exactly one of --run-id or --bundle.")
    if bundle is None:
        run_dir = Settings.from_env().runs_dir / str(run_id)
        if not run_dir.is_dir():
            _fail(f"no run at {run_dir}")
        with tempfile.TemporaryDirectory() as tmp:
            bundle = export_bundle(run_dir, Path(tmp))
            loaded = json.loads(bundle.read_text(encoding="utf-8"))
    else:
        try:
            loaded = json.loads(bundle.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            _fail(f"cannot read {bundle}: {e}")
    repeats = []
    for item in also:
        scores = Path(item) if item.endswith(".json") else Settings.from_env().runs_dir / item / "scores.json"
        try:
            repeats.append(json.loads(scores.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            _fail(f"cannot read the scores of {item}: {e}")
    cloud_runs = []
    for item in cloud:
        try:
            if item.endswith(".json"):
                cloud_runs.append(json.loads(Path(item).read_text(encoding="utf-8")))
            else:
                from handover.showcase import cloud_summary
                cloud_runs.append(cloud_summary(Settings.from_env().runs_dir / item))
        except (OSError, ValueError) as e:
            _fail(f"cannot read the Cloud run {item}: {e}")
    reading = None
    if second_read is not None:
        try:
            reading = json.loads(second_read.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            _fail(f"cannot read the second reading {second_read}: {e}")
    try:
        path = build_site(loaded, out, repeats, cloud_runs, reading)
    except SiteError as e:
        _fail(str(e))
    typer.echo(f"wrote {path / 'index.html'} (open it in a browser)")


@app.command("demo-access")
def demo_access_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Run whose datapacks to use."),
    arm: str = typer.Option("shared", "--arm", help="shared or isolated."),
    cloud: bool = typer.Option(False, "--cloud", help="Run on Meko Cloud with the call budget."),
    i_know_budget_reset: bool = RESET_OPTION,
) -> None:
    """Show the two access refusals: the billing guard, and Meko's own account separation."""
    from handover.export import demo_access
    from handover.learning import Ledger, ScriptedReviewer
    from handover.meko.queue import MemoryQueue
    from handover.pipeline import RunEnv, arm_prefix

    settings = Settings.from_env()
    _check_target(settings, cloud)
    out_dir = settings.runs_dir / run_id / arm
    log = EventLog(out_dir / "demo-access-events.jsonl")
    ops, billing = _accounts(settings, cloud, log, i_know_budget_reset)
    try:
        ids = _existing_ids(ops, billing, arm_prefix(run_id, arm, cloud))
        env = RunEnv(run_id=run_id, arm=arm, ops=ops, billing_ops=billing, ids=ids,  # type: ignore[arg-type]
                     scoped_db=lambda a: None, model={}, reviewer=ScriptedReviewer(set()),  # type: ignore[arg-type,return-value]
                     ledger=Ledger(out_dir / "demo-ledger.json"), log=log, queue=MemoryQueue(ops, log),
                     out_dir=out_dir)
        events = demo_access(env)
    except MekoError as e:
        _fail(f"demo-access failed: {e}")
    for e in events:
        typer.echo(f"{e['kind']}: " + ", ".join(f"{k}={v}" for k, v in e.items() if k not in ("kind", "seq", "ts")))
    if billing is None:
        typer.echo("No MEKO_BILLING_TOKEN: only the in-code guard was shown, not Meko's own refusal.")


# -- showcase ----------------------------------------------------------------------------------------

SHOWCASE_REVIEWER = "human reviewer (showcase)"


def postgres_factory(dsn: str):
    """Hook for tests: the AMP medicine database for an admin DSN."""
    from handover.meddb.postgres import PostgresMedDB
    return PostgresMedDB(dsn)


def postgres_version(dsn: str) -> str:
    """Hook for tests: the server version an admin DSN reports."""
    import psycopg

    with psycopg.connect(dsn) as conn:
        return str(conn.execute("SHOW server_version").fetchone()[0])


def _probe_usable(text: str, label: str) -> bool:
    """``True`` when the probe report says ``<label> tools present: True; usable: yes``."""
    import re
    m = re.search(rf"{re.escape(label)} tools present: \w+; usable: (\w+)", text)
    return bool(m and m.group(1) == "yes")


def _allowed_cidr(ip: str) -> str:
    """One address as a /32 (IPv4) or /128 (IPv6) allow-list entry."""
    import ipaddress
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        _fail("--my-ip must be one IP address (your own public address), e.g. 203.0.113.7.")
    if addr.is_unspecified or addr.is_loopback or addr.is_link_local or addr.is_multicast:
        _fail("--my-ip must be your public IP address, not a local or special one.")
    return f"{addr}/{addr.max_prefixlen}"


@app.command("cloud-check")
def cloud_check_cmd(
    run_id: str = typer.Option(..., "--run-id", help="The showcase run to check."),
    cloud: bool = typer.Option(False, "--cloud", help="Required: the check runs on Meko Cloud."),
    my_ip: str | None = typer.Option(None, "--my-ip", help="Your public IP: also ask the Postgres database "
                                     "inside Meko three test queries, one per line of the Meko Cloud page."),
    i_know_budget_reset: bool = RESET_OPTION,
) -> None:
    """After a showcase run: search for its revoked learning again and, with --my-ip, test the Postgres roles.

    One context search; with --my-ip the medicine tables are loaded again into the showcase database. The
    answers go to runs/<run-id>/cloud-check.json, which `handover record` puts on the Meko Cloud page."""
    import json
    from datetime import datetime, timezone

    from handover.data.generate import generate
    from handover.learning import Ledger
    from handover.pipeline import SHOWCASE_PREFIX, seed
    from handover.showcase import CHECK_FILE, amp_check, revoke_check

    if not cloud:
        _fail("The check runs on Meko Cloud only: pass --cloud.")
    cidr = _allowed_cidr(my_ip) if my_ip else None
    settings = Settings.from_env()
    _check_target(settings, cloud)
    run_dir = settings.runs_dir / run_id
    if not (run_dir / "showcase.json").is_file():
        _fail(f"No showcase run at {run_dir}.")
    log = EventLog(run_dir / "cloud-check-events.jsonl")
    ops, billing = _accounts(settings, cloud, log, i_know_budget_reset)
    dataset, _ = generate()
    try:
        ids = seed(ops, None, dataset, SHOWCASE_PREFIX, billing_ops=billing)  # finds the datapacks; uploads nothing new
    except MekoError as e:
        _fail(f"seed failed: {e}")
    out: dict = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    revoked = [e for e in Ledger(run_dir / "showcase" / "ledger.json").entries if e["status"] == "revoked"]
    try:
        if revoked:
            out["revoked_search"] = revoke_check(ops, ids["shared_learnings"], revoked[0])
        if cidr:
            dsn = ops.amp_ensure_cluster(ids["clinical"], cidr)
            out["postgres"] = amp_check(postgres_factory(dsn), dataset.tables(), postgres_version(dsn))
    except MekoError as e:
        _fail(f"check failed: {e.message}")
    (run_dir / CHECK_FILE).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    if "revoked_search" in out:
        rs = out["revoked_search"]
        typer.echo(f"revoked learning {rs['learning']}: searched {rs['query']!r}, {rs['hits']} hits, "
                   f"{'STILL FOUND' if rs['still_found'] else 'not found'}")
    for c in out.get("postgres", {}).get("checks", []):
        answer = f"{c['rows']} rows" if "rows" in c else f"refused: {c['refused']}" if "refused" in c else f"error: {c['error']}"
        typer.echo(f"postgres, {c['role']}: {c['query']} -> {answer}")
    typer.echo(f"wrote {run_dir / CHECK_FILE}")


@app.command("showcase")
def showcase_cmd(
    run_id: str = typer.Option(..., "--run-id", help="Name of this showcase run."),
    cloud: bool = typer.Option(False, "--cloud", help="Required: the showcase runs on Meko Cloud."),
    patients: str = typer.Option("1-10", "--patients", help="Admissions, e.g. 1-10."),
    my_ip: str | None = typer.Option(None, "--my-ip", help="Your public IP, allowed to reach AMP Postgres."),
    no_amp: bool = typer.Option(False, "--no-amp", help="Use SQLite even when AMP is usable."),
    no_selflearning: bool = typer.Option(False, "--no-selflearning", help="Skip the self-learning loop."),
    allow_existing_learnings: bool = typer.Option(
        False, "--allow-existing-learnings", help="Accept learnings left by earlier showcase runs."),
    i_know_budget_reset: bool = RESET_OPTION,
) -> None:
    """Cloud showcase: a planted wrong learning revoked, the self-learning loop, AMP Postgres."""
    from handover.data.generate import generate
    from handover.learning import HumanCliReviewer, Ledger
    from handover.meko.queue import MemoryQueue
    from handover.pipeline import SHOWCASE_PREFIX, ExistingLearnings, RunEnv, parse_patients, seed
    from handover.pipeline_scope import sqlite_scoper
    from handover.meko.ops import AMP_CLUSTER_NAME
    from handover.showcase import check_existing_learnings, run_showcase

    if not cloud:
        _fail("The showcase runs on Meko Cloud only: pass --cloud.")
    try:
        admissions = parse_patients(patients)
    except ValueError as e:
        _fail(f"--patients: {e}")
    cidr = _allowed_cidr(my_ip) if my_ip else None
    settings = Settings.from_env()
    _check_target(settings, cloud)
    probe_file = research_dir() / "meko-probe-cloud.md"
    try:
        probe = probe_file.read_text(encoding="utf-8")
    except OSError:
        probe = ""
        typer.echo(f"No {probe_file}: AMP and self-learning are treated as unusable (run `handover probe`).")
    amp_ok, sl_ok = _probe_usable(probe, "AMP"), _probe_usable(probe, "Self-learning")

    out_dir = settings.runs_dir / run_id / "showcase"
    _write_run_meta(settings, out_dir, patients)
    log = EventLog(out_dir / "events.jsonl")
    ops, billing = _accounts(settings, cloud, log, i_know_budget_reset)
    dataset, _ = generate()
    try:
        ids = seed(ops, None, dataset, SHOWCASE_PREFIX, billing_ops=billing)
    except MekoError as e:
        _fail(f"seed failed: {e}")

    env = RunEnv(
        run_id=run_id, arm="shared", ops=ops, billing_ops=billing, ids=ids,
        scoped_db=sqlite_scoper(dataset.tables(), out_dir / "db"), model=model_factory(settings),
        reviewer=HumanCliReviewer(SHOWCASE_REVIEWER, print_fn=typer.echo),
        ledger=Ledger(out_dir / "ledger.json"), log=log, queue=MemoryQueue(ops, log), out_dir=out_dir,
        allow_existing_learnings=allow_existing_learnings,
    )
    try:
        check_existing_learnings(env)  # before any AMP work
    except ExistingLearnings as e:
        _fail(str(e))
    dsn = None
    if cidr and amp_ok and not no_amp:
        try:
            dsn = ops.amp_ensure_cluster(ids["clinical"], cidr)
        except MekoError as e:
            typer.echo(f"AMP not used ({e.message}); the showcase uses SQLite.")
            if ops.amp_cluster_id is not None:  # created (or found) before the failure: it is still running
                typer.echo(f"The AMP cluster {AMP_CLUSTER_NAME!r} exists although AMP was not used; see the "
                           "note at the end on deleting it.")
    elif not no_amp:
        typer.echo("AMP not used: " + ("the probe says it is not usable." if not amp_ok else "no --my-ip given."))
    from handover.showcase import INJECT_AT, default_wrong_learning, plant_check

    warning = plant_check(dataset.tables(), admissions, INJECT_AT if len(admissions) > INJECT_AT else 0,
                          default_wrong_learning().drugs)
    if warning:
        typer.echo(f"warning: {warning}")
    try:
        res = run_showcase(env, admissions, selflearning=sl_ok and not no_selflearning, amp_dsn=dsn,
                           tables=dataset.tables(), pg_factory=postgres_factory)
    except ExistingLearnings as e:
        _fail(str(e))
    done = sum(r.status == "ok" for r in res.patients)
    typer.echo(f"showcase: {done}/{len(res.patients)} complete; wrote {out_dir.parent / 'showcase.json'}")
    typer.echo(f"database: {'AMP Postgres' if res.amp_used else 'SQLite'}")
    typer.echo(f"approved learnings: {', '.join(res.approved_ids) or 'none'}; revoked: {res.revoked_id or 'none'}")
    if res.false_alarm:
        fa = res.false_alarm
        typer.echo(f"false alarm: {fa['admission_id']} ({fa['role']}) cited learning {fa['learning_id']}")
    typer.echo(f"self-learning: {res.selflearning.get('status')}"
               + (f", outcome {res.selflearning['outcome']}" if res.selflearning.get("outcome") else ""))
    for note in res.notes:
        typer.echo(f"note: {note}")
    if dsn is not None or ops.amp_cluster_id is not None:
        typer.echo(f"The AMP cluster {AMP_CLUSTER_NAME!r} stays up and holds the free tier's 0.5 vCPU. Delete it when "
                   "done: Meko tool amp_cluster_delete (cluster id from amp_cluster_list on the showcase-clinical "
                   "datapack), or the datapack's AMP databases page in the Meko Cloud portal.")
    typer.echo("Cloud call usage (lifetime, this machine):")
    for account, used in res.budget_usage.items():
        typer.echo(f"  {account}: " + ", ".join(f"{k} {v}/{CLOUD_LIMITS.get(k, '-')}" for k, v in sorted(used.items())))
