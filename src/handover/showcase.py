"""The Meko Cloud showcase run. Synthetic data. Not for clinical use.

One shared-arm run on the fixed ``showcase`` datapacks with a human reviewer, adding what the scored
runs leave out:

- a planted wrong learning: put to the human before the 4th admission, approved, allowed to cause a
  false alarm, then revoked with a reason (the false-alarm flag is linked to the learning id);
- the self-learning loop (if on): read a datapack's shortfalls, upload one short guideline-style
  document that answers a weak search, replay it with ``selflearning_verify`` and record the outcome;
- the medicine database on AMP Postgres when the caller passes an admin DSN (else SQLite).

The result goes to ``runs/<run_id>/showcase.json`` without Meko's personal fields.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from handover.data.catalog import DRUGS
from handover.export import strip_personal
from handover.learning import Candidate, learning_doc_name, revoke
from handover.meddb.base import MedDB, QueryDenied, QueryError
from handover.meko.budget import BudgetExceeded
from handover.meko.client import MekoError
from handover.meko.ops import MekoOps
from handover.pipeline import (BUDGET, ExistingLearnings, PatientResult, RunEnv, _append, _review, foreign_learnings,
                               guideline_docs, run_patient)
from handover.pipeline_scope import loading_scoper

NOTICE = "Synthetic data. Not for clinical use."
ILLUSTRATIVE = "Illustrative rule for a synthetic demo. Not clinical guidance."
REVOKE_REASON = "wrong learning planted for the demo; caused a false alarm"
END_REVOKE_REASON = "planted wrong learning removed at the end of the showcase; no flag cited it"
INJECT_AT = 3  # put the wrong learning to the reviewer before the 4th admission of the run
PLANTED_ADMISSION = "showcase-planted"
SELFLEARNING_PACKS = ("guidelines", "shared_learnings")
MAX_TODOS = 3  # selflearning_shortfalls calls per datapack at most
FIX_PREFIX = "selflearning-fix-"
OUTCOMES = ("improved", "no_change", "worse", "no_baseline")


def default_wrong_learning() -> Candidate:
    """A clearly wrong but plausible-sounding rule about two background medicines.

    Levothyroxine and macrogol are both in the catalog's FILLER list (home medicines that interact with
    nothing planted), so the rule matches no planted danger. It claims the osmotic laxative stops
    levothyroxine working; macrogol is barely absorbed and this combination is routine. The id is
    assigned from the ledger when it is planted.
    """
    return Candidate(
        id="", admission_id=PLANTED_ADMISSION, raised_by="pharmacist", kind="absorption_interaction",
        drugs=["levothyroxine", "macrogol"],
        evidence="Planted for the showcase: an earlier patient on levothyroxine with macrogol was said to be "
                 "under-replaced.",
        rule_text="When levothyroxine and macrogol appear together, flag a dangerous interaction: macrogol "
                  "binds levothyroxine in the gut and causes loss of thyroid control.",
        source="own_knowledge", source_ref=None,
    )


@dataclass
class ShowcaseResult:
    patients: list[PatientResult]
    approved_ids: list[str]
    revoked_id: str | None
    false_alarm: dict | None
    selflearning: dict
    amp_used: bool
    budget_usage: dict
    wrong_learning_id: str | None = None
    revoked_at_end: bool = False  # revoked after the run because no flag cited it
    plant_warning: str | None = None  # no admission at or after the plant point holds both drugs
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return strip_personal({
            "notice": NOTICE, "wrong_learning_id": self.wrong_learning_id, "approved_ids": list(self.approved_ids),
            "revoked_id": self.revoked_id, "revoked_at_end": self.revoked_at_end,
            "plant_warning": self.plant_warning, "false_alarm": self.false_alarm, "selflearning": self.selflearning,
            "amp_used": self.amp_used, "budget_usage": self.budget_usage, "notes": list(self.notes),
            "patients": [p.to_dict() for p in self.patients],
        })


# -- wrong learning --------------------------------------------------------------------------------

def _with_id(env: RunEnv, c: Candidate) -> Candidate:
    return c if c.id and env.ledger.get(c.id) is None else replace(c, id=env.ledger.next_id())


def _plant(env: RunEnv, wrong: Candidate, before: str) -> tuple[str, str]:
    """Add the wrong learning to the ledger as pending and put it to the reviewer; its conversation."""
    env.ledger.add_pending(wrong)
    env.log.record("showcase_wrong_learning_planted", candidate_id=wrong.id, before_admission=before,
                   rule_text=wrong.rule_text)
    session = env.session_id(wrong.admission_id)
    dp = env.ids["pharmacy"]  # the raising agent's home datapack
    conversation = (dp, env.ops.start_conversation(dp, session, agent_id=wrong.raised_by, session_id=session))
    _review(env, wrong, conversation)
    return conversation


def cites_learning(flag, candidate_id: str, run_id: str, kb_doc_id: str | None) -> bool:
    """Does a flag cite this learning: its document name ``learning-{run}-{id}``, its Meko document id, or
    the candidate id? The pipeline has already mapped a cited search-hit id to the hit's document name
    (``source_ref``), keeping the hit id in ``source_ref_raw``.

    The source label is not checked: a flag that names the learning's document under another label
    still came from it.
    """
    name = learning_doc_name(run_id, candidate_id)
    for ref in (flag.source_ref, flag.source_ref_raw):
        r = (ref or "").strip()
        if not r:
            continue
        if r == candidate_id or name in r or (kb_doc_id and r == kb_doc_id):
            return True
    return False


def _false_alarm(r: PatientResult, env: RunEnv, candidate_id: str) -> dict | None:
    """The first flag of this patient that comes from the planted learning, or ``None``.

    A flag counts when it cites the learning (``cites_learning``). A model can miscopy the id of the search
    hit it cites (seen on Meko Cloud: one character missing), so a flag sourced from a learning that names
    every medicine of the planted learning counts too: ``plant_check`` keeps real dangers off that pair.
    ``matched_by`` says which of the two it was.
    """
    entry = env.ledger.get(candidate_id) or {}
    drugs = {str(d).lower() for d in (entry.get("candidate") or {}).get("drugs") or []}
    for stage in r.stages:
        for f in (stage.findings.flags if stage.findings else []):
            if cites_learning(f, candidate_id, env.run_id, entry.get("kb_doc_id")):
                by = "reference"
            elif f.source == "learning" and drugs and drugs <= {str(d).lower() for d in f.drugs}:
                by = "medicines"
            else:
                continue
            return {"admission_id": r.admission_id, "role": stage.role, "learning_id": candidate_id,
                    "matched_by": by,
                    "flag": {"kind": f.kind, "drugs": list(f.drugs), "evidence": f.evidence,
                             "source": f.source, "source_ref": f.source_ref, "severity": f.severity}}
    return None


def _drugs_by_admission(tables: Mapping[str, list[dict]]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for t in ("home_meds", "inpatient_orders"):
        for r in tables.get(t, []):
            out.setdefault(r["admission_id"], set()).add(str(r["drug"]).strip().lower())
    return out


def plant_check(tables: Mapping[str, list[dict]], admission_ids: list[str], inject_at: int,
                drugs: list[str]) -> str | None:
    """A warning when no admission at or after the plant point holds all the learning's drugs, else None."""
    held = _drugs_by_admission(tables)
    want = {d.strip().lower() for d in drugs}
    if any(want <= held.get(aid, set()) for aid in admission_ids[inject_at:]):
        return None
    return (f"No admission from {admission_ids[inject_at]} on holds {' and '.join(sorted(want))}: the planted "
            "learning cannot cause its false alarm in this run.")


def check_existing_learnings(env: RunEnv) -> None:
    """Raise ExistingLearnings (unless allowed) before any Cloud or AMP work, as run_arm does."""
    if env.allow_existing_learnings:
        return
    foreign = foreign_learnings(env)
    if foreign:
        env.log.record("existing_learnings_refused", names=foreign)
        raise ExistingLearnings(foreign)


# -- self-learning ---------------------------------------------------------------------------------

def _fix_todos(status: dict) -> list[str]:
    """Fix to-dos with searches behind them: open_fixes first, then the other non-setup to-dos."""
    out: list[str] = []
    for item in status.get("open_fixes") or []:
        tid = item.get("id") if isinstance(item, dict) else item
        if tid and str(tid) not in out:
            out.append(str(tid))
    for t in status.get("todos") or []:
        if isinstance(t, dict) and t.get("id") and str(t["id"]) not in out \
                and (t.get("searches") or 0) > 0 and t.get("group") != "setup":
            out.append(str(t["id"]))
    return out


def _query(row: dict) -> str:
    return str(row.get("query") or row.get("prompt") or "").strip()


def fix_text(name: str, query: str) -> str:
    """A short guideline-style answer to a weak search, from the drug catalog and the guideline set."""
    q = query.lower()
    drugs = [d for d in DRUGS if re.search(rf"\b{re.escape(d.lower())}\b", q)]
    lines = [f"Document: {name}", ILLUSTRATIVE, "", f"Answers the search: {query}", ""]
    for d in drugs:
        generic, cls, local = DRUGS[d]
        what = f"generic {generic}" if generic else "not mapped to a generic in the formulary"
        lines.append(f"{d}: {what}; class: {cls}" + ("; local supply item." if local else "."))
    for gname, text in guideline_docs().items():
        if drugs and any(re.search(rf"\b{re.escape(d.lower())}\b", text.lower()) for d in drugs):
            rule = [ln for ln in text.splitlines() if ln.startswith(("Risk:", "Flag:"))]
            if rule:
                lines += ["", f"From guideline {gname}:", *rule]
    if not drugs:
        lines.append("No medicine in the catalog matches this search; check the record and ask pharmacy.")
    return "\n".join(lines + ["", NOTICE]) + "\n"


def run_selflearning(ops: MekoOps, ids: Mapping[str, str], log,
                     text_for: Callable[[str, str], str] = fix_text,
                     sleep: Callable[[float], None] | None = None, wait: float = 15.0) -> dict:
    """Find one weak search, upload a document answering it, replay it and record the outcome.

    Looks at guidelines, then shared_learnings. The fix goes to the datapack the shortfall came from
    (normally guidelines), since a replay searches that datapack only. Never fabricates a shortfall.
    """
    checked: list[dict] = []
    pick = None
    for logical in SELFLEARNING_PACKS:
        dp = ids[logical]
        status = ops.selflearning_status(dp)
        for todo_id in _fix_todos(status)[:MAX_TODOS]:
            rows = ops.selflearning_shortfalls(dp, todo_id)
            checked.append({"datapack": logical, "todo_id": todo_id, "searches": len(rows)})
            usable = [r for r in rows if r.get("log_id") and _query(r) and r.get("state") != "verified"]
            row = next((r for r in usable if r.get("state") == "open"), usable[0] if usable else None)
            if row is not None:
                pick = (logical, dp, todo_id, row)
                break
        if pick:
            break
    if pick is None:
        log.record("selflearning_no_shortfall", checked=checked)
        return {"status": "no shortfall to fix", "checked": checked}
    logical, dp, todo_id, row = pick
    n = 1 + sum(str(d["name"]).startswith(FIX_PREFIX) for d in ops.list_knowledge(dp))
    name = f"{FIX_PREFIX}{n}"
    query, log_id = _query(row), str(row["log_id"])
    doc_id = ops.upload_knowledge(dp, name, text_for(name, query),
                                  {"kind": "selflearning_fix", "todo_id": todo_id, "log_id": log_id})
    res = ops.selflearning_verify(dp, log_id=log_id)
    retried = False
    if res.get("indexing"):  # the new document is not searchable yet: replay once more after a wait
        (sleep or getattr(ops, "_sleep", None) or (lambda s: None))(wait)
        res, retried = ops.selflearning_verify(dp, log_id=log_id), True
    outcome = str(res.get("outcome") or "")
    out = {"status": "verified" if outcome == "improved" else "replayed", "retried_for_indexing": retried, "datapack": logical, "todo_id": todo_id, "query": query, "log_id": log_id,
           "band_before": row.get("band"), "document": name, "document_id": doc_id,
           "outcome": outcome if outcome in OUTCOMES else (outcome or "unknown"),
           "indexing": bool(res.get("indexing")),
           "nothing_added": bool(res.get("nothing_added_since_last_run")), "checked": checked}
    log.record("selflearning_verified", **{k: v for k, v in out.items() if k != "checked"})
    return out


def _use_postgres(env: RunEnv, tables, dsn: str, pg_factory, notes: list[str], pg: dict) -> bool:
    """Point env.scoped_db at AMP Postgres, falling back to the caller's SQLite factory on any database
    or connection error (now or at a later patient). After each scoped load an agent role must be able to
    log in (``SELECT 1 AS ok`` as intake), else the fallback applies too. Notes name the error type only,
    never the DSN."""
    import psycopg

    fallback = env.scoped_db
    errors = (psycopg.Error, OSError, QueryError)

    def fail(e: Exception, where: str) -> None:
        pg["used"] = False
        msg = f"AMP Postgres failed {where} ({type(e).__name__}); using SQLite instead."
        notes.append(msg)
        env.log.record("amp_fallback", error_type=type(e).__name__, where=where)

    if pg_factory is None:
        from handover.meddb.postgres import PostgresMedDB
        pg_factory = PostgresMedDB
    try:
        pg_scoped = loading_scoper(tables, pg_factory(dsn))
    except errors as e:
        fail(e, "on connect")
        return False

    def scoped(admission_id: str) -> MedDB:
        if pg["used"]:
            try:
                db = pg_scoped(admission_id)
                # The agents log in as their own roles: check one can, before the patient runs.
                db.for_role("intake").query("SELECT 1 AS ok")
                return db
            except errors as e:
                fail(e, f"at {admission_id}")
        return fallback(admission_id)

    env.scoped_db = scoped
    notes.append("Medicine database: AMP Postgres, reloaded with each patient's scope.")
    return True


# -- run -------------------------------------------------------------------------------------------

def budget_usage(env: RunEnv) -> dict:
    out: dict = {}
    for label, ops in (("main", env.ops), ("billing", env.billing_ops)):
        budget = getattr(getattr(ops, "client", None), "budget", None) if ops is not None else None
        if budget is not None:
            out[label] = budget.usage()
    return out


def run_showcase(
    env: RunEnv, admission_ids: list[str], wrong_learning: Candidate | None = None, *, selflearning: bool,
    amp_dsn: str | None, tables: Mapping[str, list[dict]] | None = None,
    pg_factory: Callable[[str], MedDB] | None = None,
) -> ShowcaseResult:
    """Run the showcase (see the module docstring). ``env`` must be the shared arm with a human reviewer.

    With ``amp_dsn`` the per-patient database is ``pg_factory(amp_dsn)`` (default ``PostgresMedDB``)
    reloaded with each patient's scope; ``tables`` defaults to the generated dataset. The DSN holds a
    password and is never stored or logged here.
    """
    if not env.shared:
        raise ValueError("the showcase runs the shared arm")
    if not admission_ids:
        raise ValueError("no admissions to run")
    wrong_learning = wrong_learning or default_wrong_learning()
    check_existing_learnings(env)
    notes: list[str] = []
    if tables is None:
        from handover.data.generate import generate
        tables = generate()[0].tables()
    inject_at = INJECT_AT if len(admission_ids) > INJECT_AT else 0
    plant_warning = plant_check(tables, admission_ids, inject_at, wrong_learning.drugs)
    if plant_warning:
        notes.append(plant_warning)
        env.log.record("showcase_plant_warning", warning=plant_warning)
    pg = {"used": False}
    if amp_dsn is not None:
        pg["used"] = _use_postgres(env, tables, amp_dsn, pg_factory, notes, pg)
    if not pg["used"]:
        notes.append("Medicine database: SQLite (AMP not used).")
    wrong: Candidate | None = None
    conversation: tuple[str, str] | None = None
    revoked_id: str | None = None
    false_alarm: dict | None = None
    results: list[PatientResult] = []
    stopped = False
    remaining = list(admission_ids)
    while remaining and not stopped:
        aid = remaining[0]
        if wrong is None and len(results) == inject_at:
            wrong = _with_id(env, wrong_learning)
            try:
                conversation = _plant(env, wrong, aid)
            except BudgetExceeded as e:
                env.log.record("arm_budget_exceeded", stage="plant_wrong_learning", category=e.category)
                stopped = True
                break
            except MekoError as e:  # left pending in the ledger
                env.log.record("learning_failed", candidate_id=wrong.id, error=str(e))
                notes.append(f"Wrong learning could not be put to the reviewer: {e}")
            status = (env.ledger.get(wrong.id) or {}).get("status")
            if status != "approved":
                notes.append(f"Wrong learning {wrong.id} was {status or 'not planted'} by the reviewer, "
                             "so no false alarm and no revoke follow.")
        remaining.pop(0)
        r = run_patient(aid, env)
        _append(env, r)
        results.append(r)
        if r.reason == BUDGET:
            stopped = True
            break
        if wrong is not None and false_alarm is None and conversation is not None \
                and (env.ledger.get(wrong.id) or {}).get("status") == "approved":
            hit = _false_alarm(r, env, wrong.id)
            if hit is not None:
                false_alarm = hit
                env.log.record("showcase_false_alarm", **{k: v for k, v in hit.items() if k != "flag"})
                try:
                    revoke(wrong.id, REVOKE_REASON, env.ops, env.ids, conversation, env.ledger, env.log,
                           agent_id=wrong.raised_by)
                    revoked_id = wrong.id
                except BudgetExceeded as e:
                    env.log.record("arm_budget_exceeded", stage="revoke", category=e.category)
                    stopped = True
                except MekoError as e:
                    env.log.record("learning_failed", candidate_id=wrong.id, error=str(e))
                    notes.append(f"Revoking {wrong.id} failed: {e}")
    for aid in remaining if stopped else []:
        r = PatientResult(aid, [], [], "incomplete", BUDGET, run_id=env.run_id, arm=env.arm)
        _append(env, r)
        results.append(r)
    revoked_at_end = False
    if wrong is not None and conversation is not None and false_alarm is None \
            and (env.ledger.get(wrong.id) or {}).get("status") == "approved":
        try:  # never leave the planted wrong learning in shared_learnings
            revoke(wrong.id, END_REVOKE_REASON, env.ops, env.ids, conversation, env.ledger, env.log,
                   agent_id=wrong.raised_by)
            revoked_id, revoked_at_end = wrong.id, True
            notes.append(f"Wrong learning {wrong.id}: no flag cited it, so it was revoked at the end of the run.")
        except (BudgetExceeded, MekoError) as e:
            env.log.record("learning_failed", candidate_id=wrong.id, error=str(e))
            notes.append(f"Wrong learning {wrong.id} is still approved: the end-of-run revoke failed ({e}).")

    if not selflearning:
        sl: dict = {"status": "skipped", "why": "self-learning off (probe says unusable, or --no-selflearning)"}
        env.log.record("selflearning_skipped", why=sl["why"])
    elif stopped:
        sl = {"status": "skipped", "why": "run stopped on the Cloud budget"}
        env.log.record("selflearning_skipped", why=sl["why"])
    else:
        try:
            sl = run_selflearning(env.ops, env.ids, env.log)
        except BudgetExceeded as e:
            sl = {"status": "stopped", "why": f"Cloud budget ({e.category})"}
        except MekoError as e:
            sl = {"status": "failed", "error": str(e)}
            env.log.record("selflearning_failed", error=str(e))

    candidate_ids = [c for r in results for c in r.candidates] + ([wrong.id] if wrong is not None else [])
    approved = [cid for cid in candidate_ids
                if (env.ledger.get(cid) or {}).get("status") in ("approved", "revoked")
                and (env.ledger.get(cid) or {}).get("reviewer")]
    result = ShowcaseResult(
        patients=results, approved_ids=approved, revoked_id=revoked_id, false_alarm=false_alarm,
        selflearning=sl, amp_used=pg["used"], budget_usage=budget_usage(env),
        wrong_learning_id=wrong.id if wrong is not None else None, revoked_at_end=revoked_at_end,
        plant_warning=plant_warning, notes=notes,
    )
    path = Path(env.out_dir).parent / "showcase.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result.to_dict(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    env.log.record("showcase_done", patients=len(results), revoked_id=revoked_id,
                   selflearning=sl.get("status"), amp_used=result.amp_used)
    return result


# -- what the Cloud page shows ---------------------------------------------------------------------

AMP_CHECKS = (  # (role, query): one allowed read per role shown, and the read billing must be refused
    ("pharmacist", "SELECT drug, dose FROM inpatient_orders WHERE admission_id = 'A01'"),
    ("billing", "SELECT code, description FROM procedures WHERE admission_id = 'A01'"),
    ("billing", "SELECT kind, text FROM notes"),
)
# Meko Cloud's free plan, lifetime per account, as listed on mekodata.ai/pricing in December 2026.
FREE_PLAN = {"context_searches": 1000, "conversation_turns": 1000, "knowledge_searches": 1000,
             "memory_adds": 10000, "datapacks": 10}
CHECK_FILE = "cloud-check.json"
# One sentence a line: what a person did to the Meko account before the run, outside the program.
BY_HAND_FILE = "by-hand.txt"


def amp_check(db: MedDB, tables: Mapping[str, list[dict]], server_version: str | None = None) -> dict:
    """Load the medicine tables into ``db`` and ask ``AMP_CHECKS`` as each role: rows, or the database's refusal."""
    db.load(tables)
    checks = []
    for role, query in AMP_CHECKS:
        try:
            checks.append({"role": role, "query": query, "rows": len(db.for_role(role).query(query))})
        except QueryDenied as e:  # the database's own refusal: the role has no right to that table
            checks.append({"role": role, "query": query, "refused": e.detail})
        except QueryError as e:
            checks.append({"role": role, "query": query, "error": e.detail})
    version = (server_version or "").split(" (")[0].strip() or None  # AMP reports "18.2 ()"
    return {"server": version, "tables": sorted(tables), "checks": checks}


def revoke_check(ops: MekoOps, datapack_id: str, entry: Mapping) -> dict:
    """Search the shared-learnings datapack for a revoked learning's medicines, as an agent would, and say
    whether its rule still comes back. One ``context_search``."""
    c = entry["candidate"]
    query = " ".join(c["drugs"])
    conversation = ops.start_conversation(datapack_id, f"check-revoked-{c['id']}", agent_id="pharmacist")
    res = ops.search(datapack_id, conversation, query, agent_id="pharmacist")
    key = _norm(c["rule_text"])
    return {"learning": c["id"], "query": query, "hits": len(res.hits),
            "still_found": any(key in _norm(h.text) for h in res.hits)}


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_IDISH = re.compile(r"\b[0-9a-f]{6,}(?:-[0-9a-f]{2,}){2,}\b")  # also an id a model copied with a character missing


def _norm(text: str) -> str:
    return " ".join(str(text).lower().split())


def _distance(a: str, b: str) -> int:
    """Edit distance between two short strings."""
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[:], i
        for j, cb in enumerate(b, 1):
            row[j] = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (ca != cb))
    return row[-1]


def _hit_ids(content: str, key: str) -> set[str]:
    """Ids of the hits in one search_context result whose text holds ``key`` (a normalised rule)."""
    try:
        hits = json.loads(content).get("hits") or []
    except (ValueError, AttributeError):
        return set()
    return {str(h.get("id")) for h in hits if isinstance(h, dict) and key in _norm(h.get("text") or "") and h.get("id")}


def _hhmmss(ts: str | None) -> str | None:
    return ts[11:19] if ts and len(ts) >= 19 else None


def cloud_summary(run_dir: Path) -> dict:
    """What the Cloud page says about one showcase run, from ``showcase.json``, the ledger, the result file
    and the event log under ``run_dir``. Counts, times and sentences only: no Meko ids, no personal fields.

    ``alarms`` is read from the flags themselves (a learning-sourced flag naming every medicine of the
    planted learning), not from the run's own false-alarm check, so a check that missed one still shows.
    """
    run_dir = Path(run_dir)
    show = json.loads((run_dir / "showcase.json").read_text(encoding="utf-8"))
    arm = run_dir / "showcase"
    meta = json.loads((arm / "run_meta.json").read_text(encoding="utf-8"))
    ledger = json.loads((arm / "ledger.json").read_text(encoding="utf-8"))
    ledger = ledger if isinstance(ledger, list) else ledger.get("entries", [])
    events = [json.loads(line) for line in (arm / "events.jsonl").read_text(encoding="utf-8").splitlines() if line]
    results = [json.loads(line) for line in (arm / "results.jsonl").read_text(encoding="utf-8").splitlines() if line]
    kinds: dict[str, int] = {}
    tools: dict[str, int] = {}
    sql: dict[str, int] = {}
    sql_errors = 0
    searches = []  # every search an agent made: (admission, role, time, store, query, text of the hits)
    raw_hits: list[str] = []  # the same searches' results as logged, for the ids of their hits
    for e in events:
        kinds[e.get("kind")] = kinds.get(e.get("kind"), 0) + 1
        if e.get("kind") == "meko_call":
            tools[e.get("tool")] = tools.get(e.get("tool"), 0) + 1
        if e.get("kind") != "tool_call":
            continue
        if e.get("tool") == "sql":
            sql[e.get("role")] = sql.get(e.get("role"), 0) + 1
            sql_errors += bool(e.get("is_error"))
        elif e.get("tool") == "search_context":
            args = e.get("args") or {}
            searches.append((e.get("admission_id"), e.get("role"), _hhmmss(e.get("ts")), args.get("datapack"),
                             args.get("query"), _norm(e.get("content") or "")))
            raw_hits.append(e.get("content") or "")
    refusals = {}  # learning id -> Meko's error code when it would not delete the promoted memory
    for e in events:
        if e.get("kind") == "memory_delete_failed":
            m = re.match(r"\w+: (\w+)", str(e.get("error") or ""))
            refusals[e.get("candidate_id")] = m.group(1) if m else "refused"
    order = [p["admission_id"] for p in show["patients"]]
    done = {e.get("admission_id"): _hhmmss(e.get("ts")) for e in events if e.get("kind") == "patient_done"}
    approved_at = {e.get("candidate_id"): e.get("ts") for e in events if e.get("kind") == "learning_approved"}
    by_text: dict[str, str] = {}  # rule text -> the id of the first learning of this run with that text
    # the admission that had just finished when each lesson was revoked
    revoked_after: dict[str, str | None] = {}
    last_done = None
    for e in events:
        if e.get("kind") == "patient_done":
            last_done = e.get("admission_id")
        elif e.get("kind") == "learning_revoked":
            revoked_after[e.get("candidate_id")] = last_done
    lessons = []
    for entry in ledger:
        c = entry["candidate"]
        planted = c["admission_id"] == PLANTED_ADMISSION
        key = _norm(c["rule_text"])
        by_text.setdefault(key, c["id"])
        found = [{"admission": a, "role": r, "time": t, "query": q} for a, r, t, dp, q, text in searches
                 if dp == "shared_learnings" and key in text]
        lessons.append({
            "id": c["id"], "admission": None if planted else c["admission_id"], "planted": planted,
            "raised_by": c["raised_by"], "drugs": list(c["drugs"]), "rule": c["rule_text"],
            "status": entry["status"], "reviewer": entry.get("reviewer"),
            "approved_at": approved_at.get(c["id"]), "revoked_at": entry.get("at") if entry["status"] == "revoked" else None,
            "reason": entry.get("reason"), "memory_kept": bool(entry.get("memory_ids_undeleted")),
            "memory_refusal": refusals.get(c["id"]), "found": found,
            "revoked_after": revoked_after.get(c["id"]) if entry["status"] == "revoked" else None,
        })
    planted_entry = next((x for x in lessons if x["planted"]), None)
    alarms = []
    if planted_entry is not None:
        pair = {d.lower() for d in planted_entry["drugs"]}
        hit_ids = set().union(*(_hit_ids(c, _norm(planted_entry["rule"])) for c in raw_hits)) if raw_hits else set()
        for r in results:
            for st in r.get("stages") or []:
                for f in ((st.get("findings") or {}).get("flags") or []):
                    if f.get("source") == "learning" and pair <= {str(d).lower() for d in f.get("drugs") or []}:
                        refs = [str(x) for x in (f.get("source_ref_raw"), f.get("source_ref")) if x]
                        # how far the reference the flag gave is from the id of a search hit holding the rule:
                        # 0 is an exact copy, 1 is one character off, None when there is nothing to compare
                        off = min((_distance(x, h) for x in refs for h in hit_ids), default=None)
                        if refs and any(x == learning_doc_name(run_dir.name, planted_entry["id"]) for x in refs):
                            off = 0
                        alarms.append({"admission": r["admission_id"], "role": st["role"], "kind": f.get("kind"),
                                       "drugs": list(f.get("drugs") or []), "severity": f.get("severity"),
                                       "evidence": f.get("evidence"), "reference_off_by": off})
    # A lesson of an earlier run that an agent found before this run approved its own copy of it.
    earlier = []
    for a, r, t, dp, q, text in searches:
        if dp != "shared_learnings":
            continue
        for lesson in lessons:
            if lesson["planted"] or _norm(lesson["rule"]) not in text:
                continue
            ap = _hhmmss(lesson["approved_at"])
            if ap is None or (t is not None and t < ap):
                earlier.append({"admission": a, "role": r, "time": t, "query": q, "rule": lesson["rule"],
                                "approved_here": lesson["id"], "approved_time": ap})
    sl = show.get("selflearning") or {}
    usage = show.get("budget_usage", {}).get("main", {})
    served = sorted({str(e["model"]) for e in events if e.get("kind") == "model_turn" and e.get("model")})
    out = {
        "notice": NOTICE, "run": run_dir.name, "started": meta.get("started_at"),
        # the name the model server gave in its own answers; the run's label only when no turn was logged
        "model": ", ".join(served) or meta.get("model"),
        "admissions": order, "done": [done.get(a) for a in order],
        "complete": sum(p["status"] == "ok" for p in show["patients"]),
        "database": "postgres" if show.get("amp_used") else "sqlite",
        "database_fallback": kinds.get("amp_fallback", 0) > 0,
        "lessons": lessons, "wrong": show.get("wrong_learning_id"), "revoked": show.get("revoked_id"),
        "alarms": alarms, "alarm_seen_by_run": bool(show.get("false_alarm")),
        "planted_before": order[INJECT_AT] if len(order) > INJECT_AT else order[0],
        "earlier_lessons_found": earlier,
        "selflearning": {k: sl.get(k) for k in ("status", "datapack", "todo_id", "query", "band_before", "document",
                                                "outcome")}
        | {"searches_checked": sum(c.get("searches", 0) for c in sl.get("checked") or []),
           "at": _hhmmss(next((e.get("ts") for e in events if e.get("kind") == "selflearning_verified"), None))},
        "meko_calls": dict(sorted(tools.items())),
        "sql": {"by_role": sql, "total": sum(sql.values()), "errors": sql_errors},
        "searches": {"total": len(searches),
                     "by_store": {dp: sum(1 for x in searches if x[3] == dp) for dp in sorted({x[3] for x in searches})}},
        "messages": {"agents": kinds.get("agent_done", 0), "not_stored": kinds.get("final_message_failed", 0),
                     "without_query_text": kinds.get("sql_text_dropped", 0)},
        "usage": usage, "allowance": {k: v for k, v in FREE_PLAN.items() if k in usage}, "notes": show.get("notes", []),
    }
    by_hand = run_dir / BY_HAND_FILE
    if by_hand.is_file():
        out["by_hand"] = [x.strip() for x in by_hand.read_text(encoding="utf-8").splitlines() if x.strip()]
    check = run_dir / CHECK_FILE
    if check.is_file():
        out["check"] = json.loads(check.read_text(encoding="utf-8"))
    text = json.dumps(strip_personal(out))
    if _UUID.search(text) or _IDISH.search(text):
        raise ValueError(f"the Cloud summary of {run_dir.name} holds a Meko id; not written")
    return json.loads(text)
