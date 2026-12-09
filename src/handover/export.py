"""Replay bundle for the UI, and the access demo. Synthetic data only.

``export_bundle`` turns a finished run directory (``runs/<run_id>/<arm>/...`` plus ``scores.json``) into
``bundle.json`` and ``dataset.json``; the format is described in docs/bundle-format.md.
``demo_access`` shows the two access refusals: the in-code guard and Meko's own account separation.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from handover.access import AccessDenied, GuardedMeko
from handover.events import EventLog
from handover.meko.client import MekoError
from handover.meko.redact import PERSONAL_FIELDS as PERSONAL

if TYPE_CHECKING:
    from handover.pipeline import RunEnv

ARMS = ("isolated", "shared")
NOTICE = "Synthetic data. Not for clinical use."
LEARNING_EVENTS = ("learning_approved", "learning_rejected", "learning_revoked", "learning_failed")


def strip_personal(value):
    """Copy of ``value`` without Meko's personal fields at any depth."""
    if isinstance(value, dict):
        return {k: strip_personal(v) for k, v in value.items() if k not in PERSONAL}
    if isinstance(value, list):
        return [strip_personal(v) for v in value]
    return value


def assert_no_ground_truth(value, path: str = "$") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "ground_truth":
                raise AssertionError(f"key 'ground_truth' found at {path}")
            assert_no_ground_truth(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            assert_no_ground_truth(v, f"{path}[{i}]")


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _events_for(events: list[dict], admission_id: str, role: str, ledger: list[dict]) -> list[dict]:
    """Events of one stage: those tagged with the admission and role, plus its learning decisions."""
    mine = {e["candidate"]["id"] for e in ledger
            if e["candidate"].get("admission_id") == admission_id and e["candidate"].get("raised_by") == role}
    return [e for e in events
            if (e.get("admission_id") == admission_id and e.get("role") == role)
            or (e.get("kind") in LEARNING_EVENTS and e.get("candidate_id") in mine)]


def _access_record(run_dir: Path) -> dict:
    """What the run shows about access: every guard refusal per arm, and the recorded demo refusal.

    ``demo`` is a summary of ``<arm>/demo-access-events.jsonl`` (written by ``handover demo-access``), or
    None when that command has not been run for this run."""
    out: dict = {"denied": {}, "demo": None}
    for arm in ARMS:
        path = run_dir / arm / "events.jsonl"
        if path.exists():
            out["denied"][arm] = [{k: e.get(k) for k in ("role", "action", "datapack")}
                                  for e in EventLog(path).events() if e["kind"] == "access_denied"]
    for arm in reversed(ARMS):  # the shared arm's demo first
        path = run_dir / arm / "demo-access-events.jsonl"
        if not path.exists():
            continue
        demo = EventLog(path).events()
        denied = next((e for e in demo if e["kind"] == "access_denied"), None)
        if denied is None:
            continue
        msg = next((e for e in demo if e["kind"] == "meko_call" and e.get("tool") == "conversation_add_message"
                    and e["seq"] > denied["seq"]), None)
        out["demo"] = strip_personal({
            "arm": arm, "at": denied["ts"], "role": denied.get("role"), "action": denied.get("action"),
            "datapack": denied.get("datapack"),
            "searches": sum(1 for e in demo if e["kind"] == "meko_call" and "search" in e.get("tool", "")),
            "message": {k: msg["args"].get(k) for k in ("input", "output", "metadata")} if msg else None,
            "message_ms": msg.get("ms") if msg else None,
            "meko_refused": any(e["kind"] == "meko_refused" for e in demo),
        })
        break
    return out


def export_bundle(run_dir: Path, out_dir: Path) -> Path:
    from handover.data.generate import generate
    from handover.pipeline import latest_results

    run_dir, out_dir = Path(run_dir), Path(out_dir)
    metas, patients, learnings = {}, {}, {}
    for arm in ARMS:
        arm_dir = run_dir / arm
        results = latest_results(arm_dir / "results.jsonl")
        if not results:
            continue
        metas[arm] = strip_personal(_read_json(arm_dir / "run_meta.json", {}))
        ledger = _read_json(arm_dir / "ledger.json", [])
        learnings[arm] = strip_personal(ledger)
        events = EventLog(arm_dir / "events.jsonl").events()
        rows = []
        for aid in sorted(results):
            r = results[aid]
            stages = []
            for s in r.stages:
                d = s.to_dict()
                stages.append({
                    "role": s.role, "status": s.status, "reason": s.reason, "findings": d["findings"],
                    "steps": s.steps, "tokens": {"input": s.input_tokens, "output": s.output_tokens},
                    "tool_calls": s.tool_calls, "seconds": s.seconds,
                    "events": strip_personal(_events_for(events, aid, s.role, ledger)),
                })
            rows.append({"admission_id": aid, "status": r.status, "reason": r.reason,
                         "candidates": list(r.candidates), "stages": stages})
        patients[arm] = rows
    seed = next((m["seed"] for m in metas.values() if isinstance(m.get("seed"), int)), None)
    dataset, _ = generate(seed) if seed is not None else generate()
    tables = strip_personal(dataset.tables())
    bundle = {
        "run": {"run_id": run_dir.name, "arms": metas},
        "patients": patients,
        "learnings": learnings,
        "scores": strip_personal(_read_json(run_dir / "scores.json", None)),
        "dataset": tables,
        "access": _access_record(run_dir),
        "notice": NOTICE,
    }
    assert_no_ground_truth(bundle)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "dataset.json").write_text(json.dumps(tables, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    path = out_dir / "bundle.json"
    path.write_text(json.dumps(bundle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


RECORD_RUN_FILES = ("scores.json", "report.md", "judge_cache.json")
RECORD_ARM_FILES = ("results.jsonl", "ledger.json", "run_meta.json")


def _personal_keys(value, found: set[str]) -> set[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            if k in PERSONAL:
                found.add(k)
            _personal_keys(v, found)
    elif isinstance(value, list):
        for v in value:
            _personal_keys(v, found)
    return found


def export_record(run_dir: Path, out_dir: Path) -> Path:
    """Write what a reader needs to check a run, for keeping in the repository: the replay bundle, the
    scores and report, the judge's saved verdicts and each arm's result files. Copied to ``runs/<run_id>/``
    they are enough for ``handover score``. The raw event logs and databases are left out: the bundle
    carries the events the pages show, without Meko's personal fields.

    A result file holding one of Meko's personal fields stops the export."""
    run_dir, out_dir = Path(run_dir), Path(out_dir)
    export_bundle(run_dir, out_dir)
    pairs = [(run_dir / n, out_dir / n) for n in RECORD_RUN_FILES]
    pairs += [(run_dir / arm / n, out_dir / arm / n) for arm in ARMS for n in RECORD_ARM_FILES]
    for src, dst in pairs:
        if not src.is_file():
            continue
        text = src.read_text(encoding="utf-8")
        if src.suffix in (".json", ".jsonl"):
            rows = [json.loads(line) for line in text.splitlines() if line.strip()] if src.suffix == ".jsonl" \
                else [json.loads(text)]
            found = _personal_keys(rows, set())
            if found:
                raise ValueError(f"{src} holds personal fields ({', '.join(sorted(found))}); not exported")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8")
    return out_dir


def demo_access(env: "RunEnv") -> list[dict]:
    """Two refusals. (1) A billing agent asks to search "clinical": the guard refuses and traces it.
    (2) When a second account holds billing, that account asks Meko directly for the main account's
    clinical datapack: Meko refuses. Returns the logged events."""
    events: list[dict] = []
    session = f"{env.run_id}/{env.arm}/demo-access"
    ops = env.ops_for("billing")
    datapacks = env.datapacks_for("billing")
    conversation = (datapacks["billing"], ops.start_conversation(datapacks["billing"], session, agent_id="billing",
                                                                 session_id=session))
    guard = GuardedMeko(ops, "billing", datapacks, env.log, conversation=conversation, shared_enabled=env.shared)
    try:
        guard.search("clinical", "clinical notes")
    except AccessDenied:
        events.append(next(e for e in reversed(env.log.events()) if e["kind"] == "access_denied"))
    else:
        raise RuntimeError("access demo failed: the billing guard did not refuse a clinical search")
    if env.billing_ops is not None:
        try:
            env.billing_ops.search(env.ids["clinical"], env.billing_ops.control_conversation, "clinical notes")
            raise RuntimeError("access demo failed: Meko let the billing account read the clinical datapack")
        except MekoError as e:
            events.append(env.log.record("meko_refused", account="billing", action="search", datapack="clinical",
                                         tool=e.tool, error=e.message))
    return events
