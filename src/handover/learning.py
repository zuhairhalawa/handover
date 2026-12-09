"""Human-gated learning loop.

Code (not a model) decides which flags become learning candidates: only a flag whose agent wrote a
lesson sentence, a fact about this hospital that does not name the patient. A reviewer approves or
rejects each one; approval writes a memory and a shared knowledge document, revoke removes
the document again. The shared document holds the lesson sentence only. The line quoted from the
patient's record stays in the ledger, for the reviewer, and is never shared with other admissions.
Every step is traced in Meko and recorded in a JSON ledger.
No personal data is stored here. Synthetic data. Not for clinical use.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol

from handover.agents.types import Findings, Role
from handover.events import EventLog
from handover.meko.client import MekoError
from handover.meko.ops import MekoOps

LEARNING_ROLES: frozenset[str] = frozenset({"pharmacist", "discharge"})
LEARNING_SEVERITIES: frozenset[str] = frozenset({"high", "medium"})
MIN_EVIDENCE_CHARS = 20
SCRIPTED_REVIEWER_NAME = "scripted reviewer v2"
SCRIPTED_REVIEWER_RULE = (
    "Approve a learning candidate if and only if it names at least one drug, quotes record evidence of at "
    f"least {MIN_EVIDENCE_CHARS} characters, does not come from a guideline (the guideline library already "
    "holds those), and no approved learning already names the same drugs or a subset of them. The reviewer "
    "reads only the candidate and the list of approved learnings."
)
SYNTHETIC = "Synthetic data. Not for clinical use."
ACTIVE_STATUSES = frozenset({"pending", "approved", "revoked"})  # revoked blocks re-proposal; rejected does not


@dataclass
class Candidate:
    id: str
    admission_id: str
    raised_by: Role
    kind: str
    drugs: list[str]
    evidence: str
    rule_text: str
    source: str
    source_ref: str | None


def drug_key(drugs: list[str]) -> tuple[str, ...]:
    return tuple(sorted({d.strip().lower() for d in drugs if d.strip()}))


def _iso(now: Callable[[], datetime]) -> str:
    return now().isoformat()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Ledger:
    """JSON list of {candidate, status, reviewer, at, memory_ids, kb_doc_id[, reason]}; atomic writes."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.entries: list[dict] = self._load()

    def _load(self) -> list[dict]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        try:
            data = json.loads(raw)
        except ValueError as e:
            raise ValueError(f"corrupt learning ledger {self.path}: {e}") from e
        if not isinstance(data, list) or not all(isinstance(x, dict) and "candidate" in x for x in data):
            raise ValueError(f"corrupt learning ledger {self.path}: expected a list of entries")
        return data

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.entries, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def __len__(self) -> int:
        return len(self.entries)

    def get(self, candidate_id: str) -> dict | None:
        return next((e for e in self.entries if e["candidate"]["id"] == candidate_id), None)

    def add_pending(self, c: Candidate) -> None:
        self.entries.append({"candidate": asdict(c), "status": "pending", "reviewer": None, "at": None,
                             "memory_ids": [], "kb_doc_id": None})
        self._save()

    def pending(self) -> list[dict]:
        return [e for e in self.entries if e["status"] == "pending"]

    def has_active(self, kind: str, drugs: list[str]) -> bool:
        key = drug_key(drugs)
        return any(e["status"] in ACTIVE_STATUSES and e["candidate"]["kind"] == kind
                   and drug_key(e["candidate"]["drugs"]) == key for e in self.entries)

    def asked_here(self, admission_id: str, drugs: list[str]) -> bool:
        """Was a lesson on these drugs already proposed on this admission, whatever was decided?"""
        key = drug_key(drugs)
        return any(e["candidate"]["admission_id"] == admission_id and drug_key(e["candidate"]["drugs"]) == key
                   for e in self.entries)

    def shared_as(self, ref: str | None) -> bool:
        """Does ``ref`` name a lesson this ledger has shared: its document id, or a name ending in its id?"""
        ref = (ref or "").strip()
        return bool(ref) and any(e.get("kb_doc_id") and (ref == e["kb_doc_id"] or ref.endswith("-" + e["candidate"]["id"])
                                                         or ref == e["candidate"]["id"]) for e in self.entries)

    def set_status(self, candidate_id: str, status: str, **fields) -> None:
        e = self.get(candidate_id)
        if e is None:
            raise ValueError(f"unknown learning candidate {candidate_id!r}")
        e["status"] = status
        e.update(fields)
        self._save()

    def next_id(self) -> str:
        return f"L{len(self.entries) + 1:03d}"


def candidates_from(findings: Findings, role: Role, admission_id: str, ledger: Ledger) -> list[Candidate]:
    """Code rule deciding which flags are worth a human review; new candidates are stored as pending.

    A flag is proposed only when its agent wrote a lesson sentence: without one there is no fact to share.
    A later agent on the same admission does not propose the same drugs again. A flag that came from a shared
    lesson is not proposed again; one that only says so, and cites no lesson this ledger shared, is treated as
    the agent's own finding."""
    if role not in LEARNING_ROLES:
        return []
    out: list[Candidate] = []
    for f in findings.flags:
        if (f.severity not in LEARNING_SEVERITIES or not f.evidence.strip() or not drug_key(f.drugs)
                or not (f.lesson or "").strip() or (f.source == "learning" and ledger.shared_as(f.source_ref))
                or ledger.has_active(f.kind, f.drugs) or ledger.asked_here(admission_id, f.drugs)):
            continue
        mislabelled = f.source == "learning"  # it cites no shared lesson, so it did not come from one
        c = Candidate(id=ledger.next_id(), admission_id=admission_id, raised_by=role, kind=f.kind,
                      drugs=list(f.drugs), evidence=f.evidence,
                      rule_text=f.lesson.strip(),  # the agent's own sentence
                      source="own_knowledge" if mislabelled else f.source,
                      source_ref=None if mislabelled else f.source_ref)
        ledger.add_pending(c)
        out.append(c)
    return out


class Reviewer(Protocol):
    def review(self, c: Candidate) -> tuple[bool, str]: ...


class ScriptedReviewer:
    """Published rule (SCRIPTED_REVIEWER_RULE); never reads ground truth."""

    name = SCRIPTED_REVIEWER_NAME

    def __init__(self, guideline_names: set[str], ledger: "Ledger | None" = None):
        self.guideline_names = set(guideline_names)  # kept for callers; a guideline source is now always refused
        self.ledger = ledger
        self.reason: str | None = None  # why the last candidate was refused (None when approved)

    def review(self, c: Candidate) -> tuple[bool, str]:
        drugs = set(drug_key(c.drugs))
        covered = None
        if self.ledger is not None:
            covered = next((e["candidate"]["id"] for e in self.ledger.entries
                            if e["status"] == "approved" and e["candidate"]["id"] != c.id
                            and set(drug_key(e["candidate"]["drugs"])) <= drugs), None)
        if not drugs:
            self.reason = "names no drug"
        elif len(c.evidence.strip()) < MIN_EVIDENCE_CHARS:
            self.reason = f"quotes fewer than {MIN_EVIDENCE_CHARS} characters of evidence"
        elif c.source == "guideline":
            self.reason = "comes from a guideline the library already holds"
        elif covered is not None:
            self.reason = f"approved learning {covered} already names these drugs"
        else:
            self.reason = None
        return self.reason is None, self.name


class HumanCliReviewer:
    def __init__(self, name: str, input_fn: Callable[[str], str] = input, print_fn: Callable[[str], None] = print):
        self.name = name
        self._input = input_fn
        self._print = print_fn

    def review(self, c: Candidate) -> tuple[bool, str]:
        self._print(f"Learning candidate {c.id} raised by {c.raised_by} (admission {c.admission_id})")
        self._print(f"  Rule: {c.rule_text}")
        self._print(f"  Evidence: {c.evidence}")
        self._print(f"  Source: {c.source} {c.source_ref or ''}".rstrip())
        while True:
            ans = self._input("Approve this learning? [y/n] ").strip().lower()
            if ans in ("y", "n"):
                return ans == "y", self.name


def _require_pending(ledger: Ledger, candidate_id: str, action: str) -> None:
    e = ledger.get(candidate_id)
    if e is None or e["status"] != "pending":
        raise ValueError(f"cannot {action} {candidate_id!r}: not a pending candidate")


_DOC_NAME = re.compile(r"^learning-(?:(?P<run>.+)-)?(?P<id>L\d+)$")


def learning_doc_name(run_id: str, candidate_id: str) -> str:
    return f"learning-{run_id}-{candidate_id}"


def approved_lessons(ledger_path: Path | str, run_id: str) -> dict[str, str]:
    """Document name -> lesson text, for every lesson a reviewer approved in this run (a missing ledger is empty).

    A lesson revoked later is kept: agents could cite it while it was shared."""
    try:
        entries = Ledger(ledger_path).entries
    except ValueError:
        return {}
    return {learning_doc_name(run_id, e["candidate"]["id"]): e["candidate"]["rule_text"]
            for e in entries if e.get("kb_doc_id")}


def learning_doc_run(name: str) -> str | None:
    """Run id encoded in a learning document name (None for an old-style ``learning-L001`` name)."""
    m = _DOC_NAME.match(name)
    return m.group("run") if m else None


def reject(c: Candidate, reviewer: str, ledger: Ledger, log: EventLog, now: Callable[[], datetime] = _utcnow,
           reason: str | None = None) -> None:
    _require_pending(ledger, c.id, "reject")
    extra = {"reason": reason} if reason else {}
    ledger.set_status(c.id, "rejected", reviewer=reviewer, at=_iso(now), **extra)
    log.record("learning_rejected", candidate_id=c.id, reviewer=reviewer, **extra)


def approve(
    c: Candidate, reviewer: str, ops: MekoOps, ids: dict[str, str], conversation: tuple[str, str],
    ledger: Ledger, log: EventLog, *, run_id: str, now: Callable[[], datetime] = _utcnow,
) -> None:
    """Write the learning to pharmacy memory (control conversation), the shared knowledge base, ledger and trace.

    The knowledge document is named ``learning-{run_id}-{candidate id}`` (see ``learning_doc_name``) so
    runs never overwrite each other's documents.
    ``conversation`` must be the raising agent's own ``(datapack_id, conversation_id)`` (created with
    ``agent_id=c.raised_by``). Raises ValueError, before any Meko call, unless the candidate is pending.
    """
    _require_pending(ledger, c.id, "approve")
    when = now()
    meta = {"candidate_id": c.id, "reviewer": reviewer, "run_id": run_id}
    name = learning_doc_name(run_id, c.id)
    memory_ids = ops.add_memory(ids["pharmacy"], ops.control_conversation, c.rule_text, meta)
    if memory_ids:
        ops.promote_memories(ids["pharmacy"], memory_ids)
    else:
        log.record("learning_memory_empty", candidate_id=c.id)
    text = "\n".join([
        f"Document: {name}", "", c.rule_text, "",  # the sentence only: no line from the patient's record
        f"Reviewed by: {reviewer}", f"Date: {when.date().isoformat()}", "", SYNTHETIC,
    ])
    doc_id = ops.upload_knowledge(ids["shared_learnings"], name, text, meta)
    ledger.set_status(c.id, "approved", reviewer=reviewer, at=when.isoformat(), memory_ids=list(memory_ids),
                      kb_doc_id=doc_id, evidence_shared=False)
    dp, conv = conversation
    ops.add_message(dp, conv, c.raised_by, input=f"learning {c.id} approved",
                    output=f"{c.rule_text} Approved by {reviewer}.", metadata={"learning_approved": c.id})
    log.record("learning_approved", candidate_id=c.id, reviewer=reviewer, kb_doc_id=doc_id, memory_ids=memory_ids)


def revoke(
    candidate_id: str, reason: str, ops: MekoOps, ids: dict[str, str], conversation: tuple[str, str],
    ledger: Ledger, log: EventLog, *, agent_id: str, now: Callable[[], datetime] = _utcnow,
) -> None:
    # Real Meko: a promoted memory cannot be deleted (promotion is one-way), so revoke removes the
    # knowledge document and records any undeleted memory ids on the ledger entry.
    entry = ledger.get(candidate_id)
    if entry is None or entry["status"] != "approved":
        raise ValueError(f"cannot revoke {candidate_id!r}: not an approved learning")
    ops.delete_knowledge(ids["shared_learnings"], entry["kb_doc_id"])
    ledger.set_status(candidate_id, "revoked", reason=reason, at=_iso(now))  # before the best-effort memory loop
    undeleted: list[str] = []
    for mid in entry.get("memory_ids") or []:  # best effort: a failed memory delete must not abort the revoke
        try:
            ops.delete_memory(ids["pharmacy"], mid)
            log.record("memory_deleted", candidate_id=candidate_id, memory_id=mid)
        except MekoError as e:
            undeleted.append(mid)
            log.record("memory_delete_failed", candidate_id=candidate_id, memory_id=mid, error=str(e))
    if undeleted:
        ledger.set_status(candidate_id, "revoked", memory_ids_undeleted=undeleted,
                          memory_delete_note="promoted memory cannot be deleted on Meko; removed from retrieval via shared_learnings")
    dp, conv = conversation
    ops.add_message(dp, conv, agent_id, input=f"learning {candidate_id} revoked", output=f"Revoked: {reason}",
                    metadata={"learning_revoked": candidate_id, "reason": reason})
    log.record("learning_revoked", candidate_id=candidate_id, reason=reason)
