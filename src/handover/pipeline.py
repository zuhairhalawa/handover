"""Seed the datapacks and run patients through the four agents, per arm. Synthetic data only.

Per patient: intake -> pharmacist -> discharge -> billing. Each agent gets its own Meko
conversation in its home datapack (``agent_id=role``, ``session_id="{run_id}/{arm}/{admission}"``)
and a database scoped to this patient's stays so far. In the shared arm, flags from the pharmacist
and discharge agents go through the learning loop (code rule -> reviewer -> approve/reject); the
isolated arm hides shared_learnings and never learns. A Meko Cloud budget refusal anywhere stops the
arm cleanly; results are appended to ``out_dir/results.jsonl`` after every patient.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Literal

from handover.access import HOME_DATAPACK, GuardedMeko
from handover.agents.runner import run_agent
from handover.agents.tools import PIPELINE, system_prompt, task_for, tools_for
from handover.agents.types import AgentContext, AgentResult, Findings, Role
from handover.data.generate import Dataset
from handover.events import EventLog
from handover.learning import (LEARNING_ROLES, Candidate, Ledger, Reviewer, approve, candidates_from,
                               learning_doc_run, reject)
from handover.meddb.base import MedDB
from handover.meko.budget import BudgetExceeded
from handover.meko.client import MekoError
from handover.meko.ops import MekoOps
from handover.meko.queue import MemoryQueue
from handover.models.base import ModelClient

Arm = Literal["isolated", "shared"]
LOGICAL: tuple[str, ...] = ("clinical", "pharmacy", "billing", "shared_learnings", "guidelines")
N_ADMISSIONS = 40
SHOWCASE_PREFIX = "showcase"
BUDGET = "budget"
MAX_DATAPACK_NAME = 60  # Meko: "a datapack name is 3 to 60 characters"
MAX_RUN_ID = MAX_DATAPACK_NAME - len("-isolated-shared-learnings")


def datapack_name(prefix: str, logical: str) -> str:
    return f"{prefix}-{logical.replace('_', '-')}"


def arm_prefix(run_id: str, arm: str, cloud: bool = False) -> str:
    """Local runs get their own datapacks per run and arm; the Cloud showcase reuses one fixed set."""
    if cloud:
        return SHOWCASE_PREFIX
    if len(run_id) > MAX_RUN_ID:  # checked against the longer arm, so an eval never fails halfway
        raise ValueError(f"run id {run_id!r} is too long: keep run ids to {MAX_RUN_ID} characters "
                         f"(Meko caps datapack names at {MAX_DATAPACK_NAME})")
    return f"{run_id}-{arm}"


def guideline_docs() -> dict[str, str]:
    """Guideline name (file stem, also its ``Document:`` line) -> text."""
    root = resources.files("handover.data").joinpath("guidelines")
    files = sorted((p for p in root.iterdir() if p.name.endswith(".md")), key=lambda p: p.name)
    return {p.name[:-3]: p.read_text(encoding="utf-8") for p in files}


def seed(ops: MekoOps, db: MedDB | None, dataset: Dataset, prefix: str,
         billing_ops: MekoOps | None = None) -> dict[str, str]:
    """Ensure the five datapacks and upload the guidelines; load ``db`` when given. Idempotent.

    Datapacks are listed once and created only when absent; ``upload_knowledge`` skips a guideline
    already registered with the same content. With ``billing_ops`` (a second Meko account) the
    billing datapack lives on that account only. Nothing patient-specific goes to Meko here.
    """
    listing = ops.list_datapacks()
    ids: dict[str, str] = {}
    for name in LOGICAL:
        if name == "billing" and billing_ops is not None:
            ids[name] = billing_ops.ensure_datapack(datapack_name(prefix, name))
        else:
            ids[name] = ops.ensure_datapack(datapack_name(prefix, name), known=listing)
    for name, text in guideline_docs().items():
        ops.upload_knowledge(ids["guidelines"], name, text, {"kind": "guideline", "name": name})
    if db is not None:
        db.load(dataset.tables())
    return ids


@dataclass
class RunEnv:
    run_id: str
    arm: Arm
    ops: MekoOps
    billing_ops: MekoOps | None
    ids: dict[str, str]
    scoped_db: Callable[[str], MedDB]  # admission id -> a MedDB holding only that patient's scope
    model: ModelClient | Mapping[str, ModelClient]  # one client, or one per role
    reviewer: Reviewer
    ledger: Ledger
    log: EventLog
    queue: MemoryQueue
    out_dir: Path
    billing_queue: MemoryQueue | None = None  # defaults to a queue on billing_ops
    max_steps: int = 16
    allow_existing_learnings: bool = False  # shared arm: accept learnings from other runs

    def __post_init__(self) -> None:
        if self.arm not in ("isolated", "shared"):
            raise ValueError(f"arm must be 'isolated' or 'shared', got {self.arm!r}")
        self.out_dir = Path(self.out_dir)
        if self.billing_ops is not None and self.billing_queue is None:
            self.billing_queue = MemoryQueue(self.billing_ops, self.log)

    @property
    def shared(self) -> bool:
        return self.arm == "shared"

    def session_id(self, admission_id: str) -> str:
        return f"{self.run_id}/{self.arm}/{admission_id}"

    def model_for(self, role: Role) -> ModelClient:
        return self.model[role] if isinstance(self.model, Mapping) else self.model

    def ops_for(self, role: Role) -> MekoOps:
        return self.billing_ops if role == "billing" and self.billing_ops is not None else self.ops

    def queue_for(self, role: Role) -> MemoryQueue:
        if role == "billing" and self.billing_queue is not None:
            return self.billing_queue
        return self.queue

    def datapacks_for(self, role: Role) -> dict[str, str]:
        if role == "billing" and self.billing_ops is not None:
            return {"billing": self.ids["billing"]}  # the second account holds only billing
        return dict(self.ids)


@dataclass
class PatientResult:
    admission_id: str
    stages: list[AgentResult]
    candidates: list[str]
    status: Literal["ok", "incomplete"]
    reason: str | None
    run_id: str = ""
    arm: str = ""

    def to_dict(self) -> dict:
        return {"admission_id": self.admission_id, "run_id": self.run_id, "arm": self.arm,
                "status": self.status, "reason": self.reason, "candidates": list(self.candidates),
                "stages": [s.to_dict() for s in self.stages]}

    @classmethod
    def from_dict(cls, d: dict) -> "PatientResult":
        return cls(admission_id=d["admission_id"], stages=[AgentResult.from_dict(s) for s in d.get("stages", [])],
                   candidates=list(d.get("candidates", [])), status=d["status"], reason=d.get("reason"),
                   run_id=d.get("run_id", ""), arm=d.get("arm", ""))


# -- helpers -------------------------------------------------------------------------------------

def _map_refs(findings: Findings, hit_docs: Mapping[str, dict], registry: Mapping[str, str]) -> None:
    """Record each flag under the document it cites.

    A ``source_ref`` naming a search hit id seen by this agent (``hit_docs``: hit id -> {document_id, doc})
    becomes that hit's document name (else its Meko document id); a guideline flag citing a registered
    guideline document id becomes the guideline's name. The agent's own value is kept in ``source_ref_raw``.
    """
    names = set(registry.values())
    for f in findings.flags:
        ref = (f.source_ref or "").strip()
        if not ref:
            continue
        hit = hit_docs.get(ref)
        if hit is not None:
            name = hit.get("doc") or registry.get(hit.get("document_id") or "") or hit.get("document_id")
        elif f.source == "guideline" and ref not in names:
            name = registry.get(ref)
        else:
            name = None
        if name and name != ref:
            f.source_ref_raw, f.source_ref = f.source_ref, name


def _review(env: RunEnv, c: Candidate, conversation: tuple[str, str]) -> None:
    ok, who = env.reviewer.review(c)
    try:
        if ok:
            approve(c, who, env.ops, env.ids, conversation, env.ledger, env.log, run_id=env.run_id)
        else:
            reject(c, who, env.ledger, env.log, reason=getattr(env.reviewer, "reason", None))
    except MekoError as e:  # left pending; reviewed again when the arm restarts
        env.log.record("learning_failed", candidate_id=c.id, error=str(e))


def _own_conversation(env: RunEnv, c: Candidate) -> tuple[str, str]:
    """The raising agent's conversation for that admission, or a recovery one owned by the same agent."""
    session = env.session_id(c.admission_id)
    dp = env.ids[HOME_DATAPACK[c.raised_by]]
    title = f"{session}/{c.raised_by}"
    for row in env.ops.list_conversations(dp, session_id=session):
        if row.get("title") == title and row.get("agent_id") in (None, c.raised_by) and row.get("id"):
            return dp, str(row["id"])
    recovery = f"{env.run_id}/{env.arm}/recovery-{c.admission_id}"
    return dp, env.ops.start_conversation(dp, recovery, agent_id=c.raised_by, session_id=recovery)


def review_pending(env: RunEnv) -> None:
    """Review candidates left pending by a crash. BudgetExceeded propagates."""
    for entry in env.ledger.pending():
        c = Candidate(**entry["candidate"])
        try:
            conversation = _own_conversation(env, c)
        except MekoError as e:
            env.log.record("learning_failed", candidate_id=c.id, error=str(e))
            continue
        _review(env, c, conversation)


def _drain(env: RunEnv) -> None:
    for q in {id(q): q for q in (env.queue, env.billing_queue) if q is not None}.values():
        q.drain()


# -- run -----------------------------------------------------------------------------------------

def run_patient(admission_id: str, env: RunEnv) -> PatientResult:
    result = PatientResult(admission_id, [], [], "ok", None, run_id=env.run_id, arm=env.arm)
    session = env.session_id(admission_id)
    upstream: dict[Role, Findings | None] = {}
    try:
        db = env.scoped_db(admission_id)
        registry = {d["id"]: d["name"] for d in env.ops.list_knowledge(env.ids["guidelines"])}
        for role in PIPELINE:
            ops = env.ops_for(role)
            datapacks = env.datapacks_for(role)
            dp = datapacks[HOME_DATAPACK[role]]
            conversation = (dp, ops.start_conversation(dp, session, agent_id=role, session_id=session))
            meko = GuardedMeko(ops, role, datapacks, env.log, conversation=conversation,
                               shared_enabled=env.shared)
            ctx = AgentContext(role=role, admission_id=admission_id, conversation=conversation, meko=meko,
                               db=db.for_role(role), log=env.log, queue=env.queue_for(role))
            ar = run_agent(ctx, env.model_for(role), system_prompt(role), task_for(role, admission_id, upstream),
                           tools_for(role, shared_enabled=env.shared), max_steps=env.max_steps)
            if ar.findings is not None:
                _map_refs(ar.findings, ctx.hit_docs, registry)
            result.stages.append(ar)
            upstream[role] = ar.findings
            if ar.reason == BUDGET:
                result.status, result.reason = "incomplete", BUDGET
                break
            if ar.status != "ok" and result.reason is None:
                result.status, result.reason = "incomplete", f"{role}:{ar.reason}"
            if env.shared and ar.findings is not None and role in LEARNING_ROLES:
                for c in candidates_from(ar.findings, role, admission_id, env.ledger):
                    result.candidates.append(c.id)
                    _review(env, c, conversation)
    except BudgetExceeded as e:
        env.log.record("patient_budget_exceeded", admission_id=admission_id, category=e.category)
        result.status, result.reason = "incomplete", BUDGET
    except MekoError as e:
        env.log.record("patient_failed", admission_id=admission_id, error=str(e))
        result.status, result.reason = "incomplete", "meko_error"
    finally:
        _drain(env)
    env.log.record("patient_done", admission_id=admission_id, arm=env.arm, status=result.status,
                   reason=result.reason, candidates=result.candidates)
    return result


class ExistingLearnings(Exception):
    """The shared_learnings datapack holds learnings from another run (would contaminate the A/B)."""

    def __init__(self, names: list[str]):
        super().__init__(
            "shared_learnings already holds learnings from other runs: " + ", ".join(names)
            + ". Use a new datapack prefix, or allow them explicitly (allow_existing_learnings / "
            "--allow-existing-learnings).")
        self.names = names


def foreign_learnings(env: RunEnv) -> list[str]:
    """Learning documents in shared_learnings (registry) not written by this run."""
    docs = env.ops.list_knowledge(env.ids["shared_learnings"])
    return sorted(d["name"] for d in docs
                  if str(d["name"]).startswith("learning-") and learning_doc_run(d["name"]) != env.run_id)


def latest_results(path: Path) -> dict[str, PatientResult]:
    """Admission id -> its latest line in a results.jsonl (later lines win); {} if the file is absent."""
    out: dict[str, PatientResult] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        if line.strip():
            r = PatientResult.from_dict(json.loads(line))
            out[r.admission_id] = r
    return out


def _append(env: RunEnv, result: PatientResult) -> None:
    env.out_dir.mkdir(parents=True, exist_ok=True)
    with (env.out_dir / "results.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(result.to_dict(), ensure_ascii=False) + "\n")


def run_arm(env: RunEnv, admission_ids: list[str]) -> list[PatientResult]:
    """Run admissions in order; stop on a budget refusal, listing the rest as incomplete/budget.

    Resumes: admissions whose latest results line is "ok" are skipped; incomplete ones run again.
    The shared arm refuses to start (ExistingLearnings) when shared_learnings holds another run's
    learnings, unless ``env.allow_existing_learnings``.
    """
    if env.shared and not env.allow_existing_learnings:
        foreign = foreign_learnings(env)
        if foreign:
            env.log.record("existing_learnings_refused", names=foreign)
            raise ExistingLearnings(foreign)
    done = {aid for aid, r in latest_results(env.out_dir / "results.jsonl").items() if r.status == "ok"}
    skipped = [aid for aid in admission_ids if aid in done]
    if skipped:
        env.log.record("patients_skipped", admission_ids=skipped, why="already ok in results.jsonl")
    results: list[PatientResult] = []
    remaining = [aid for aid in admission_ids if aid not in done]
    stopped = False
    if env.shared:
        try:
            review_pending(env)
        except BudgetExceeded as e:
            env.log.record("arm_budget_exceeded", stage="review_pending", category=e.category)
            stopped = True
    while remaining and not stopped:
        r = run_patient(remaining.pop(0), env)
        _append(env, r)
        results.append(r)
        stopped = r.reason == BUDGET
    for aid in remaining if stopped else []:
        r = PatientResult(aid, [], [], "incomplete", BUDGET, run_id=env.run_id, arm=env.arm)
        _append(env, r)
        results.append(r)
    env.log.record("arm_done", arm=env.arm, patients=len(results), stopped_on_budget=stopped)
    return results


def parse_patients(spec: str, n: int = N_ADMISSIONS) -> list[str]:
    """``"1-40"``, ``"3"`` or ``"2,5-7"`` -> admission ids ``A01``..; each number within 1..n."""
    out: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        lo, sep, hi = part.partition("-")
        try:
            a, b = (int(lo), int(hi)) if sep else (int(part), int(part))
        except ValueError:
            raise ValueError(f"bad patient range {part!r}") from None
        if not 1 <= a <= b <= n:
            raise ValueError(f"patient range {part!r} must lie within 1-{n}, low to high")
        out += [i for i in range(a, b + 1) if i not in out]
    return [f"A{i:02d}" for i in out]
