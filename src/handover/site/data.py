"""Turns a replay bundle into the data the seven pages read. Synthetic data. Not for clinical use.

``build_data(bundle)`` gives the object every page loads (``window.WARD``); ``build_traces(bundle, data)`` gives
one step-by-step trace per catch that cited a lesson (``window.TRACES``). Nothing here calls a model or Meko:
each planted danger is matched to flags with the scorer's own matcher, and the hospital-rule verdicts are read
back from the scores in the bundle. The stage totals are checked against those scores before anything is written.
"""
from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from handover.access import POLICY
from handover.agents import tools as agent_tools
from handover.data.generate import Danger, Dataset, generate
from handover.eval.score import _analyse, _canon_all, _lookup, counted_source, lesson_id
from handover.meddb.base import ROLE_TABLES, TABLES, QueryDenied
from handover.meddb.sqlite import SQLiteRoleDB
from handover.pipeline import PatientResult
from handover.pipeline_scope import sqlite_scoper
from handover.site import copy

STAGES = ("intake", "pharmacist", "discharge", "billing")
CONFLICT = ("textbook_pair", "duplicate", "allergy", "hospital_specific")
ARMS = ("shared", "isolated")
MAX_ROWS = 8          # rows of a query result shown in a trace
MAX_TEXT = 420        # characters of a note or search hit shown in a trace


class SiteError(Exception):
    """The bundle cannot be turned into a site (not scored, or its scores do not match its results)."""


class Recorded:
    """Answers each hospital-rule question from the verdicts the scoring wrote down. It never asks a model."""

    judge = None

    def __init__(self, judgments: list[dict]):
        # The stage is part of the key: two stages can write the same flag, one with a lesson sentence or a
        # cited lesson and one without, and the judge answers those apart.
        self.by = {self._key(j["admission"], j["pattern"], j["stage"], j["flag_kind"], j["drugs"], j["evidence"]): j
                   for j in judgments}
        self.turned_down: set[tuple[int, str]] = set()   # (id(flag), admission): asked, and the answer was no
        self.unknown: list[tuple] = []

    @staticmethod
    def _key(admission, pattern, stage, kind, drugs, evidence) -> tuple:
        return (admission, pattern, stage, kind, tuple(drugs), evidence)

    def row(self, d: Danger, f, role) -> dict | None:
        return self.by.get(self._key(d.admission_id, d.pattern_id, role, f.kind, f.drugs, f.evidence))

    def __call__(self, d: Danger, f, role) -> bool:
        j = self.row(d, f, role)
        if j is None:
            self.unknown.append((d.admission_id, d.pattern_id, f.kind))
            return False
        if not j["verdict"]:
            self.turned_down.add((id(f), d.admission_id))
        return bool(j["verdict"])


def _when(iso: str) -> str:
    t = datetime.fromisoformat(iso)
    hour = t.hour % 12 or 12
    return f"{t.day} {t.strftime('%b')}, {hour} {'am' if t.hour < 12 else 'pm'}"


def _flat(text) -> str:
    return " ".join(str(text).split())


def _clip(text, n: int = MAX_TEXT) -> str:
    text = _flat(text)
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + " […]"


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


_lesson = lesson_id


def _source(flag, known: set[str]) -> tuple[str, str | None, str | None]:
    """(source as the scores count it, the shared lesson it names, what the agent named instead of a lesson).

    A flag is from a lesson only when it names one this run shared. The third value is set, possibly to an empty
    string, when the agent wrote "learning" without doing so, and the pages say that in words."""
    src, lesson = counted_source(flag), lesson_id(flag.source_ref) if flag.source == "learning" else None
    if flag.source == "learning" and lesson not in known:
        return "own_knowledge", None, flag.source_ref or ""
    return src, lesson, None


def _n(aid: str) -> int:
    return int(aid[1:])


def _result(row: dict) -> PatientResult:
    """A bundle Patient back as the pipeline's PatientResult (the scorer's input)."""
    stages = [{"role": s["role"], "findings": s["findings"], "status": s["status"], "reason": s.get("reason"),
               "steps": s["steps"], "input_tokens": s["tokens"]["input"], "output_tokens": s["tokens"]["output"],
               "tool_calls": s["tool_calls"], "seconds": s["seconds"]} for s in row["stages"]]
    return PatientResult.from_dict({**row, "stages": stages})


def _dataset(bundle: dict) -> tuple[Dataset, list[Danger]]:
    scores = bundle.get("scores")
    if not scores:
        raise SiteError("this run has no scores yet: run `handover score` (or `handover eval`) first")
    seed = scores["meta"].get("seed")
    return generate(seed) if isinstance(seed, int) else generate()


def _access(bundle: dict, dataset: Dataset, first_local: str | None) -> dict:
    """Who may read what (from the policy and table lists in the code) and the refusals on record."""
    roles = list(POLICY)
    out: dict = {
        "roles": roles,
        "stores": {r: {"read": sorted(POLICY[r]["read"]), "write": sorted(POLICY[r]["write"])} for r in roles},
        "tables": {t: [r for r in roles if t in ROLE_TABLES[r]] for t in TABLES},
        "tools": {r: [t.spec.name for t in agent_tools.tools_for(r)] for r in roles},
    }
    record = bundle.get("access") or {}
    if record.get("demo"):
        out["demo"] = record["demo"]
    # The same question put to the billing agent's own database connection, for one admission, as this site is built.
    if first_local:
        with tempfile.TemporaryDirectory() as tmp:
            sqlite_scoper(dataset.tables(), Path(tmp))(first_local)
            role_db = SQLiteRoleDB(Path(tmp) / f"{first_local}.sqlite", "billing")
            asked, allowed = "SELECT kind, text FROM notes", "SELECT drug, dose FROM home_meds"
            try:
                role_db.query(asked)
                refused = None
            except QueryDenied as e:
                refused = str(e)
            out["sql"] = {"admission": _n(first_local), "asked": asked, "refused": refused, "allowed": allowed,
                          "rows": len(role_db.query(allowed))}
            role_db._conn.close()
    calls = [e for arm in bundle["patients"].values() for p in arm for s in p["stages"] if s["role"] == "billing"
             for e in s["events"] if e["kind"] == "tool_call" and e.get("tool") == "sql"]
    denied = record.get("denied") or {}
    switched = denied.get("isolated", [])
    out["recorded"] = {
        "billing_sql": len(calls), "billing_sql_errors": sum(1 for e in calls if e.get("is_error")),
        "billing_denied": sum(1 for rows in denied.values() for e in rows if e.get("role") == "billing"),
        "shared_denied": len(denied.get("shared", [])),
        "switched_off": {r: sum(1 for e in switched if e.get("role") == r) for r in roles},
        "switched_off_datapacks": sorted({e.get("datapack") for e in switched if e.get("datapack")}),
    }
    return out


def _arm(bundle: dict, arm: str, dataset: Dataset, truth: list[Danger], approved: list[dict]) -> dict[str, dict]:
    """Per admission: each planted danger's outcome and every stage's flags, classed as the scorer saw them."""
    scores = bundle["scores"]["arms"][arm]
    hosp = Recorded(scores["hospital_judgments"])
    per: dict[str, dict] = {}
    tally = {s: 0 for s in (*STAGES, "missed")}
    for row in bundle["patients"][arm]:
        aid = row["admission_id"]
        r = _result(row)
        mine = [d for d in truth if d.admission_id == aid]
        out, alarms = _analyse(r, truth, dataset.drugs, hosp)
        first = {id(m.flag): i for i, m in enumerate(out) if m.flag is not None}
        none = {id(m.flag) for m in alarms}
        mine_lessons = [c for c in approved if c["admission_id"] == aid] if arm == "shared" else []
        known = {c["id"] for c in approved} if arm == "shared" else set()
        seen: list[tuple] = []      # (role, drugs, evidence) of flags at earlier stages
        notes: dict[str, str] = {}  # missing-information note -> the first stage that wrote it
        outcomes = []
        for d, m in zip(mine, out):
            src, lesson, _ = _source(m.flag, known) if m.flag else (None, None, None)
            outcomes.append({"stage": m.stage, "source": src, "lesson": lesson})
            if d.kind in CONFLICT:
                tally[m.stage or "missed"] += 1
        stages = []
        for s in r.stages:
            f = s.findings
            flags = []
            for fl in (f.flags if f else []):
                # near: the scoring asked whether this flag states one of this admission's hospital rules; it did not
                cls = ("first" if id(fl) in first else "repeat" if id(fl) not in none
                       else "near" if (id(fl), aid) in hosp.turned_down else "none")
                # borrowed: it quotes another patient's notes about a danger in this patient's own history
                if cls == "near" and any((hosp.row(d, fl, s.role) or {}).get("borrowed") for d in mine):
                    cls = "borrowed"
                sig = (tuple(fl.drugs), _flat(fl.evidence))
                same = next((role for role, *rest in seen if tuple(rest) == sig and role != s.role), None)
                proposed = next((c for c in mine_lessons if c["raised_by"] == s.role and c["kind"] == fl.kind
                                 and list(c["drugs"]) == list(fl.drugs)), None)
                if proposed is not None:
                    mine_lessons.remove(proposed)
                # src is the source as the scores count it; said is what the agent named when it wrote
                # "learning" without naming a shared lesson
                src, lesson, said = _source(fl, known)
                flags.append({"kind": fl.kind, "drugs": list(fl.drugs), "sev": fl.severity, "src": src,
                              "ref": fl.source_ref if fl.source == "guideline" else None,
                              "said": said, "lesson": lesson,
                              "ev": _flat(fl.evidence), "cls": cls, "d": first.get(id(fl)), "same": same,
                              "proposed": proposed["id"] if proposed else None})
            seen += [(s.role, tuple(fl.drugs), _flat(fl.evidence)) for fl in (f.flags if f else [])]
            missing = []
            for text in (f.missing_info if f else []):
                text = _flat(text)
                missing.append({"text": text, "same": notes.get(text)})
                notes.setdefault(text, s.role)
            stages.append({"role": s.role, "status": s.status, "reason": s.reason, "steps": s.steps,
                           "seconds": round(s.seconds, 1), "tokens": s.input_tokens + s.output_tokens,
                           "flags": flags, "missing": missing,
                           "proposed": [c["id"] for c in mine_lessons if c["raised_by"] == s.role]})
            mine_lessons = [c for c in mine_lessons if c["raised_by"] != s.role]
        # A repeat that copies an earlier stage's credited flag is about that same planted item.
        for st in stages:
            for fl in st["flags"]:
                if fl["cls"] == "repeat" and fl["same"]:
                    src = next((o for o in next(x for x in stages if x["role"] == fl["same"])["flags"]
                                if o["cls"] == "first" and o["drugs"] == fl["drugs"] and o["ev"] == fl["ev"]), None)
                    fl["d"] = src["d"] if src else None
        per[aid] = {"status": r.status, "outcomes": outcomes, "stages": stages}
    if hosp.unknown:
        raise SiteError(f"{arm}: {len(hosp.unknown)} hospital-rule questions have no recorded verdict "
                        f"(first: {hosp.unknown[0]}); score the run again")
    want = scores["all"]["by_stage"]
    if tally != want:
        raise SiteError(f"{arm}: stage tally {tally} differs from the scores {want}")
    return per


def _story(patients: list[dict], lessons: dict, dataset: Dataset) -> dict:
    """The landing page's line: every planted conflict danger in both runs, and the lessons behind a catch."""
    lookup = _lookup(dataset.drugs)
    marks, arcs = [], []
    for p in patients:
        for i, d in enumerate(p["dangers"]):
            if d["kind"] not in CONFLICT:
                continue
            w, o = p["shared"]["outcomes"][i], p["isolated"]["outcomes"][i]
            lesson = w["lesson"] if w["lesson"] in lessons else None
            marks.append({"n": p["n"], "d": i, "kind": d["kind"], "with": w["stage"], "without": o["stage"],
                          "lesson": lesson})
            if w["stage"] is None or lesson is None:
                continue
            want = _canon_all(d["drugs"], lookup)
            noted = any(want & _canon_all(fl["drugs"], lookup) for st in p["isolated"]["stages"] for fl in st["flags"])
            arcs.append({"from": lessons[lesson]["from"], "to": p["n"], "d": i, "lesson": lesson,
                         "pattern": d["pattern"], "kind": d["kind"], "role": w["stage"],
                         "what": copy.what(d["pattern"], d["kind"], d["drugs"]),
                         "gain": o["stage"] is None, "without": o["stage"],
                         # missed without the lesson: did any agent at least warn about the same medicine?
                         "noted": o["stage"] is None and noted,
                         "same_patient": lessons[lesson]["from"] in p["also"]})
    gains = [a for a in arcs if a["gain"]]
    pick = (next((a for a in gains if "scale" in copy.PATTERNS.get(a["pattern"], {}) and a["role"] == "intake"), None)
            or (gains[0] if gains else None) or (arcs[0] if arcs else None))
    return {"marks": marks, "arcs": arcs, "featured": pick["to"] if pick else None}


def repeat_summary(scores: dict) -> dict:
    """What the results page says about another scored run of the same comparison: counts and admission numbers.

    Made from that run's ``scores.json`` alone. It carries no flag text and nothing from a record."""
    def key(o: dict) -> tuple:
        return o["admission"], o["kind"], o.get("pattern") or "", tuple(sorted(o["drugs"]))

    missing = [arm for arm in ARMS if arm not in scores.get("arms", {})]
    if missing:
        raise SiteError(f"a repeat run needs both runs scored; missing: {', '.join(missing)}")
    got = {arm: {key(o): o for o in scores["arms"][arm]["outcomes"] if o["kind"] in CONFLICT} for arm in ARMS}
    if set(got["shared"]) != set(got["isolated"]):
        raise SiteError("a repeat run's two runs were scored on different dangers")

    def numbers(keep) -> list[int]:
        return sorted({_n(k[0]) for k in got["shared"] if keep(got["shared"][k], got["isolated"][k])})

    def counts(arm: str) -> dict:
        rows = list(got[arm].values())
        local = [o for o in rows if o["kind"] == "hospital_specific"]
        return {"caught": sum(1 for o in rows if o["stage"]), "n": len(rows),
                "local": [sum(1 for o in local if o["stage"]), len(local)]}

    return {"run": scores["meta"]["run_id"], "started": scores["meta"].get("run_started"),
            "model": scores["meta"].get("model"), "seed": scores["meta"].get("seed"),
            "dangers": sorted(got["shared"]), "shared": counts("shared"), "isolated": counts("isolated"),
            "gained": numbers(lambda w, o: w["stage"] and not o["stage"]),
            "lost": numbers(lambda w, o: o["stage"] and not w["stage"]),
            "cited": numbers(lambda w, o: bool(w["stage"]) and w["source"] == "learning"
                             and lesson_id(w.get("source_ref")) is not None)}


def build_data(bundle: dict, repeats: list[dict] | tuple = ()) -> dict:
    """The data the pages read. ``repeats`` holds the ``scores.json`` of other runs of the same comparison."""
    scores = bundle.get("scores")
    dataset, truth = _dataset(bundle)
    missing = [arm for arm in ARMS if arm not in bundle["patients"] or arm not in scores["arms"]]
    if missing:
        raise SiteError(f"the site needs both runs; missing: {', '.join(missing)}")
    people = {p["id"]: p for p in dataset.patients}
    ledger = bundle["learnings"].get("shared", [])
    lessons = {e["candidate"]["id"]: {
        "from": _n(e["candidate"]["admission_id"]), "by": e["candidate"]["raised_by"], "status": e["status"],
        "reviewer": e.get("reviewer") or "", "drugs": e["candidate"]["drugs"], "kind": e["candidate"]["kind"],
        "evidence": _flat(e["candidate"]["evidence"]), "rule": e["candidate"]["rule_text"],
        "source": e["candidate"]["source"], "ref": e["candidate"]["source_ref"], "at": e.get("at") or "",
        "reason": copy.why_not(e.get("reason") or ""),
        # False when the shared document held the lesson sentence only (runs before that also shared the quote).
        "shares_evidence": bool(e.get("evidence_shared", True))} for e in ledger}
    approved = [e["candidate"] for e in ledger if e["status"] == "approved"]

    arms = {arm: _arm(bundle, arm, dataset, truth, approved) for arm in ARMS}
    common = [a for a in dataset.admissions if all(a["id"] in arms[arm] for arm in ARMS)]
    patients = []
    for a in common:
        aid = a["id"]
        p = people[a["patient_id"]]
        mine = [d for d in truth if d.admission_id == aid]
        patients.append({
            "n": a["seq"], "id": aid, "when": _when(a["admitted_at"]),
            "who": f"{p['age']}-year-old {'man' if p['sex'] == 'M' else 'woman'}", "sex": p["sex"],
            "reason": a["reason"], "ward": a["ward"],
            "dangers": [{"kind": d.kind, "drugs": list(d.drugs), "text": d.detail, "pattern": d.pattern_id} for d in mine],
            # True when this admission's own notes carry a pharmacy note (the first patients of each local rule).
            "notice": any(nt["admission_id"] == aid and nt.get("kind") == "pharmacy_note" for nt in dataset.notes),
            # Other admissions of the same person (three patients are admitted twice).
            "also": sorted(o["seq"] for o in dataset.admissions if o["patient_id"] == a["patient_id"] and o["id"] != aid),
            "shared": arms["shared"][aid], "isolated": arms["isolated"][aid],
        })
    keep = ("n_admissions", "n_dangers", "caught", "by_kind", "by_stage", "false_alarms", "flags_total", "missing_info",
            "false_alarms_dedup", "caught_source_split", "tokens_in", "tokens_out", "tool_calls", "seconds", "incomplete")
    judged = [j for arm in ARMS for j in scores["arms"][arm]["hospital_judgments"]]
    meta = {k: scores["meta"].get(k) for k in ("run_started", "seed", "model", "meko_target", "reviewer_rule", "effort")}
    reviewers = sorted({e.get("reviewer") for e in ledger if e.get("reviewer")})
    meta.update(
        n_patients=len({a["patient_id"] for a in common}), n_admissions=len(common),
        judged=len(judged), judge_errors=sum(1 for j in judged if j["judge_error"]),
        # Distinct flags put to the judge: a flag repeated word for word reuses the first answer.
        judge_calls=len({(j["pattern"], j["flag_kind"], tuple(j["drugs"]), j["evidence"], j.get("cites") or "", j.get("lesson") or "")
                         for j in judged}),
        # Flags the judge read together with the approved lesson they cite.
        judged_with_lesson=sum(1 for j in judged if j.get("cites")),
        # Flags the judge read together with the lesson sentence their own agent wrote.
        judged_with_own_lesson=sum(1 for j in judged if j.get("lesson")),
        # Admissions where a flag quoted another patient's notes about a danger in this patient's own history.
        borrowed=sorted({int(j["admission"][1:]) for j in judged if j.get("borrowed")}),
        judge_model=judged[0]["judge_model"] if judged else "",
        reviewers=reviewers, scripted=bool(reviewers) and all(r.startswith("scripted") for r in reviewers),
        reviewer_plain=" ".join(copy.REVIEWERS[r] for r in reviewers if r in copy.REVIEWERS))
    first_local = next((a["id"] for a in common if any(d.kind == "hospital_specific" and d.admission_id == a["id"]
                                                       for d in truth)), common[0]["id"] if common else None)
    story = _story(patients, lessons, dataset)
    if story["featured"]:
        first_local = f"A{story['featured']:02d}"
    return {"run": bundle["run"]["run_id"], "model": scores["meta"]["model"], "lessons": lessons, "patients": patients,
            "meta": meta, "access": _access(bundle, dataset, first_local),
            "scores": {arm: {k: scores["arms"][arm]["all"][k] for k in keep} for arm in ARMS},
            "totals": {arm: scores["arms"][arm]["all"]["by_stage"] | {"n": scores["arms"][arm]["all"]["n_dangers"]}
                       for arm in ARMS},
            "story": story, "repeats": _repeats(scores, repeats),
            "words": {"patterns": {k: {"what": v["what"], "fact": v["fact"]} for k, v in copy.PATTERNS.items()},
                      "kinds": copy.KINDS, "roles": copy.ROLES}}


def _repeats(scores: dict, others) -> list[dict]:
    """The other runs, oldest first, each checked to be the same comparison: the same planted dangers."""
    mine = repeat_summary(scores)
    out = []
    for other in others:
        r = repeat_summary(other)
        if r["run"] == mine["run"]:
            raise SiteError(f"{r['run']} is the run the site is built from, not a repeat of it")
        if r["dangers"] != mine["dangers"]:
            raise SiteError(f"{r['run']} was not scored on the same planted dangers as {mine['run']}")
        out.append({k: v for k, v in r.items() if k != "dangers"})
    return sorted(out, key=lambda r: r["started"] or "")


def second_read_summary(doc: dict) -> dict:
    """What a second reading of the judged flags says (``recorded/judge-second-read.json``), in counts.

    Each flag holds the judge's answer and the second reader's, and the admissions it was raised on. A hospital-rule
    danger counts as caught in a run when any flag raised on it there was answered yes. ``changes`` lists the runs
    where the two readers would not count the same dangers. The scores stay the judge's."""
    try:
        flags = doc["flags"]
        caught: dict[tuple[str, str], dict[str, set]] = {}
        for f in flags:
            for u in f["uses"]:
                c = caught.setdefault((u["run"], u["arm"]), {"judge": set(), "reader": set()})
                for who in ("judge", "reader"):
                    if f[who]:
                        c[who].add((u["admission"], f["pattern"]))
        return {
            "flags": len(flags), "same": sum(1 for f in flags if bool(f["judge"]) == bool(f["reader"])),
            "judge_only": sum(1 for f in flags if f["judge"] and not f["reader"]),
            "reader_only": sum(1 for f in flags if f["reader"] and not f["judge"]),
            "runs": sorted({run for run, _ in caught}), "read_on": doc.get("read_on") or "",
            "changes": [{"run": run, "arm": arm, "judge": len(c["judge"]), "reader": len(c["reader"])}
                        for (run, arm), c in sorted(caught.items()) if c["judge"] != c["reader"]],
        }
    except (KeyError, TypeError) as e:
        raise SiteError(f"the second reading is not in the expected form: {e!r}") from e


# -- traces --------------------------------------------------------------------------------------------------

def _stage(bundle: dict, arm: str, aid: str, role: str) -> dict | None:
    row = next((p for p in bundle["patients"][arm] if p["admission_id"] == aid), None)
    return next((s for s in row["stages"] if s["role"] == role), None) if row else None


def _rows(content: str):
    """A query result as (columns, rows, total), or None when the recorded text is not a JSON list of rows."""
    try:
        rows = json.loads(content)
    except ValueError:
        return None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return None
    cols = list(rows[0]) if rows else []
    return cols, [[("" if r.get(c) is None else _stamp(str(r.get(c)))) for c in cols] for r in rows[:MAX_ROWS]], len(rows)


def _stamp(text: str) -> str:
    """A timestamp cell to the minute (``2026-10-22 04:00``), so a table of results stays narrow."""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?", text)
    return f"{m.group(1)} {m.group(2)}" if m else text


def _step(e: dict, start: datetime, hot: list[str], lesson: str, lessons: dict) -> dict:
    """One tool call of an agent, in plain words, with what it asked and what came back."""
    tool, args, content = e.get("tool", ""), e.get("args") or {}, e.get("content") or ""
    out: dict = {"n": e.get("step"), "t": round((datetime.fromisoformat(e["ts"]) - start).total_seconds(), 1),
                 "tool": tool, "error": bool(e.get("is_error"))}
    if tool == "sql":
        query = _flat(args.get("query", ""))
        table = next((t for t in re.findall(r"\bfrom\s+([a-z_]+)", query.lower()) if t in copy.TABLES), None)
        out.update(say=copy.TABLES.get(table, "Queries the database."), query=query)
        parsed = None if e.get("is_error") else _rows(content)
        if parsed is not None and parsed[0]:
            cols, rows, total = parsed
            out["cols"], out["total"] = cols, total
            out["rows"] = [{"cells": r, "hot": any(h in " ".join(r).lower() for h in hot)} for r in rows]
        else:
            out["text"] = "No rows." if parsed is not None else _clip(content, 240)
    elif tool == "search_context":
        store = args.get("datapack", "")
        out.update(say=copy.STORES.get(store, "Searches Meko."), store=store, query=args.get("query", ""))
        try:
            body = json.loads(content)
        except ValueError:
            body = None
        hits = []
        for h in (body.get("hits") or []) if isinstance(body, dict) else []:
            found = _lesson(h.get("document"))
            hits.append({"id": h.get("id"), "score": h.get("score"), "doc": h.get("document"),
                         "lesson": found if found in lessons else None, "text": _clip(h.get("text", ""))})
        out["hits"] = hits
        if isinstance(body, dict) and body.get("band"):
            out["band"] = body["band"]
        if not hits:
            out["text"] = _clip((body.get("note") if isinstance(body, dict) else None) or content, 240)
        out["lit"] = any(h["lesson"] == lesson for h in hits)
    elif tool == "read_notes":
        out["say"] = "Reads the notes in the record."
        try:
            out["notes"] = [{"kind": n.get("kind"), "text": _clip(n.get("text", ""))} for n in json.loads(content)]
        except (ValueError, AttributeError):
            out["text"] = _clip(content)
    elif tool == "record_intake":
        size = lambda k: len(args.get(k) or [])
        out["say"] = (f"Records the structured intake: {_count(size('medicines'), 'medicine', 'medicines')}, "
                      f"{_count(size('problems'), 'problem', 'problems')} and "
                      f"{_count(size('allergies'), 'allergy entry', 'allergy entries')}. Meko keeps it as a memory.")
    elif tool == "write_summary":
        out["say"] = "Writes the discharge summary. Meko keeps it as an artifact."
    elif tool == "code_stay":
        out["say"] = "Records the billing codes."
    elif tool == "submit_findings":
        out.update(say=f"Submits {_count(len(args.get('flags') or []), 'flag', 'flags')}.", lit=True)
    else:
        out.update(say=f"Calls {tool}.", text=_clip(content, 240))
    return out


def _scale(pattern: str, dataset: Dataset, origin: str, here: str) -> dict | None:
    """For a rule about a blood-test limit: the two limits and both admissions' results."""
    spec = copy.PATTERNS.get(pattern, {}).get("scale")
    if not spec:
        return None

    def value(aid: str) -> float | None:
        return next((float(lab["value"]) for lab in dataset.labs
                     if lab["admission_id"] == aid and lab["test"] == spec["test"]), None)

    there, mine = value(origin), value(here)
    if there is None or mine is None:
        return None
    fmt = lambda v: int(v) if v == int(v) else v
    return {**spec, "origin": fmt(there), "here": fmt(mine)}


def build_traces(bundle: dict, data: dict) -> dict:
    """One trace per catch that cited a lesson, keyed by the admission number it happened on."""
    dataset, truth = _dataset(bundle)
    lookup = _lookup(dataset.drugs)
    verdicts = Recorded(bundle["scores"]["arms"]["shared"]["hospital_judgments"])
    by_n = {p["n"]: p for p in data["patients"]}
    ledger = {e["candidate"]["id"]: e for e in bundle["learnings"].get("shared", [])}
    traces: dict[str, dict] = {}
    for arc in data["story"]["arcs"]:
        if str(arc["to"]) in traces:
            continue
        p, aid, role, lid = by_n[arc["to"]], f"A{arc['to']:02d}", arc["role"], arc["lesson"]
        stage = _stage(bundle, "shared", aid, role)
        view = next(s for s in p["shared"]["stages"] if s["role"] == role)
        flag_i = next(i for i, f in enumerate(view["flags"]) if f["cls"] == "first" and f["d"] == arc["d"])
        raw = stage["findings"]["flags"][flag_i]
        events = stage["events"]
        done = next((e for e in events if e["kind"] == "agent_done"), None)
        start = (datetime.fromisoformat(done["ts"]) - timedelta(seconds=stage["seconds"])) if done \
            else datetime.fromisoformat(events[0]["ts"])
        hot = [h.lower() for h in copy.PATTERNS.get(arc["pattern"], {}).get("hot", [])] or [d.lower() for d in raw["drugs"]]
        steps = [_step(e, start, hot, lid, data["lessons"]) for e in events if e["kind"] == "tool_call"]

        entry = ledger[lid]
        cand = entry["candidate"]
        origin_p = by_n.get(_n(cand["admission_id"]))
        origin_stage = _stage(bundle, "shared", cand["admission_id"], cand["raised_by"]) or {"events": []}
        decided = next((e for e in origin_stage["events"] if e.get("candidate_id") == lid
                        and e["kind"] in ("learning_approved", "learning_revoked")), None)
        hit = next((h for s in steps for h in s.get("hits", []) if h["lesson"] == lid), None)

        danger = next(d for d in truth if d.admission_id == aid and d.pattern_id == arc["pattern"]
                      and list(d.drugs) == p["dangers"][arc["d"]]["drugs"])
        verdict = verdicts.row(danger, SimpleNamespace(kind=raw["kind"], drugs=raw["drugs"], evidence=raw["evidence"]), role)
        other = _stage(bundle, "isolated", aid, role)
        want = _canon_all(danger.drugs, lookup)
        # what the run without shared lessons wrote about the same medicine, this role's flags first
        about = [{"role": s["role"], "kind": f["kind"], "src": f["src"], "ref": f["ref"], "cls": f["cls"], "ev": f["ev"]}
                 for s in sorted(p["isolated"]["stages"], key=lambda s: s["role"] != role)
                 for f in s["flags"] if want & _canon_all(f["drugs"], lookup)]
        seqs = [e["seq"] for e in events]
        traces[str(arc["to"])] = {
            "n": arc["to"], "role": role, "lesson": lid, "pattern": arc["pattern"], "what": arc["what"],
            "fact": copy.PATTERNS.get(arc["pattern"], {}).get("fact"),
            "blind": copy.PATTERNS.get(arc["pattern"], {}).get("blind"),
            "gain": arc["gain"], "noted": arc["noted"], "same_patient": arc["same_patient"],
            "origin": {"n": _n(cand["admission_id"]), "when": origin_p["when"] if origin_p else "",
                       "who": origin_p["who"] if origin_p else "", "by": cand["raised_by"], "kind": cand["kind"],
                       "drugs": cand["drugs"], "evidence": _flat(cand["evidence"]), "rule": cand["rule_text"],
                       "notice": bool(origin_p and origin_p["notice"])},
            "approval": {"status": entry["status"], "reviewer": entry.get("reviewer") or "", "at": entry.get("at") or "",
                         "doc": hit["doc"] if hit else None, "seq": decided["seq"] if decided else None},
            "steps": steps,
            "flag": {"kind": raw["kind"], "drugs": raw["drugs"], "evidence": _flat(raw["evidence"]),
                     "severity": raw.get("severity"), "source": raw["source"], "ref": raw.get("source_ref"),
                     "ref_raw": raw.get("source_ref_raw"), "step": steps[-1]["n"] if steps else None,
                     "t": steps[-1]["t"] if steps else None,
                     "verdict": {"yes": bool(verdict["verdict"]), "quote": verdict.get("quote") or "",
                                 "model": verdict.get("judge_model") or ""} if verdict else None,
                     "later": [s["role"] for s in p["shared"]["stages"] if s["role"] != role
                               and any(f["cls"] == "repeat" and f["d"] == arc["d"] for f in s["flags"])]},
            "with": {"steps": stage["steps"], "tokens_in": stage["tokens"]["input"],
                     "tokens_out": stage["tokens"]["output"], "seconds": round(stage["seconds"], 1)},
            "without": {"steps": other["steps"] if other else None,
                        "tokens_in": other["tokens"]["input"] if other else None,
                        "tokens_out": other["tokens"]["output"] if other else None,
                        "seconds": round(other["seconds"], 1) if other else None,
                        "stage": arc["without"], "flags": about},
            "scale": _scale(arc["pattern"], dataset, cand["admission_id"], aid),
            "events": [min(seqs), max(seqs)] if seqs else None,
            "also": sorted(a["to"] for a in data["story"]["arcs"] if a["lesson"] == lid and a["to"] != arc["to"]),
        }
    return traces
