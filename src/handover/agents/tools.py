"""The four role agents: their tools, system prompts and task text. Synthetic data only.

``tools_for(role, shared_enabled)`` gives the role's own tools; the runner adds ``submit_findings``. Every
input schema is strict-compatible (closed objects, every property required, no unions).
Reads and writes to Meko go through the agent's ``GuardedMeko``; database reads go through
its ``RoleDB``, which holds only this patient's records.
"""
from __future__ import annotations

import json
import re
from importlib import resources

from handover.access import HOME_DATAPACK, POLICY, AccessDenied
from handover.agents.runner import SUBMIT_FINDINGS, Tool
from handover.agents.types import AgentContext, Findings, Role
from handover.data.catalog import NOTICE
from handover.meddb.base import ROLE_TABLES, TABLES, QueryError, column_hint
from handover.models.base import ToolSpec

MAX_HIT_CHARS = 600
MAX_HITS = 8
RECALL_TEXT_CHARS = 200
PIPELINE: tuple[Role, ...] = ("intake", "pharmacist", "discharge", "billing")
NOTE_KINDS = ("all", "ed_note", "pharmacy_note", "all_history")
# Upstream findings each role is shown. Billing gets none: flags quote clinical notes.
UPSTREAM_FOR: dict[Role, tuple[Role, ...]] = {
    "intake": (), "pharmacist": ("intake",), "discharge": ("intake", "pharmacist"), "billing": (),
}
_DOC_LINE = re.compile(r"^\s*Document:\s*(\S+)", re.MULTILINE)


def _obj(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def _str(description: str) -> dict:
    return {"type": "string", "description": description}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# -- shared tools ------------------------------------------------------------------------------

def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_HIT_CHARS else text[:MAX_HIT_CHARS] + "..."


def _search(ctx: AgentContext, args: dict) -> str:
    datapack = args["datapack"]
    if datapack not in SEARCHABLE:
        # Patient data is read through the scoped database, never by search.
        ctx.log.record("access_denied", role=ctx.role, action="search", datapack=datapack)
        raise AccessDenied(ctx.role, "search", datapack)
    res = ctx.meko.search(datapack, args["query"])
    hits = []
    for h in sorted(res.hits, key=lambda h: -h.score)[:MAX_HITS]:
        doc = _DOC_LINE.search(h.text or "")
        document_id = str(h.metadata.get("document_id") or "")
        if h.id and (doc or document_id):
            ctx.hit_docs[h.id] = {"document_id": document_id, "doc": doc.group(1) if doc else ""}
        hits.append({
            "id": h.id,
            "source": h.source,
            "score": round(h.score, 3),
            "document": doc.group(1) if doc else "",
            "text": _clip(h.text or ""),
        })
    ctx.recalled.append({
        "datapack": datapack, "query": args["query"], "match_quality": res.match_quality,
        "hits": [{"id": h["id"], "doc": h["document"],
                  "document_id": (ctx.hit_docs.get(h["id"]) or {}).get("document_id", ""),
                  "source": h["source"], "score": h["score"], "text": h["text"][:RECALL_TEXT_CHARS]} for h in hits],
    })
    out: dict = {"datapack": datapack, "hits": hits}
    if res.match_quality is not None:  # no band from Meko: the agent judges by the scores alone
        out["band"] = res.match_quality
    if not hits:
        out["note"] = "No matching records."
    return _json(out)


# Only knowledge datapacks are searchable. Patient data is read through the scoped database and
# read_notes; memories written to clinical/pharmacy/billing are kept for the trace, not retrieval.
SEARCHABLE = ("guidelines", "shared_learnings")


def _searchable(role: Role, shared_enabled: bool = True) -> list[str]:
    return [d for d in SEARCHABLE if d in POLICY[role]["read"] and (shared_enabled or d != "shared_learnings")]


_DATAPACK_TEXT = {
    "guidelines": "guidelines (the hospital's rule documents)",
    "shared_learnings": "shared_learnings (approved learnings from earlier patients)",
}


def _search_tool(role: Role, shared_enabled: bool = True) -> Tool:
    readable = _searchable(role, shared_enabled)
    kinds = " or ".join(_DATAPACK_TEXT[d] for d in readable)
    ref = "When a hit supports a flag, cite it as source_ref: the hit's document name when it has one, else its id."
    return Tool(ToolSpec(
        name="search_context",
        description=(
            f"Search a Meko knowledge datapack: {kinds}. Returns hits with id, source (memory, knowledge or "
            "conversation), score, the guideline document name when there is one, and text, plus the "
            f"overall match band (high, mid or low) when Meko gives one. {ref} Datapacks: " + ", ".join(readable) + "."
        ),
        input_schema=_obj({
            "datapack": {"type": "string", "enum": readable, "description": "Which datapack to search."},
            "query": _str("Plain words to search for, for example medicine names."),
        }),
    ), _search)


def _sql(ctx: AgentContext, args: dict) -> str:
    try:
        rows = ctx.db.query(args["query"])
    except QueryError as e:
        # Say what exists: a bare "no such column" sent a local model round in circles.
        hint = column_hint(ctx.role, args["query"])
        if not hint:
            raise
        raise QueryError(ctx.role, f"{e.detail}. Columns: {hint}") from None
    return _json(rows) if rows else "No rows."


def _sql_tool(role: Role) -> Tool:
    tables = [t for t in TABLES if t in ROLE_TABLES[role]]
    listing = "; ".join(f"{t}({', '.join(TABLES[t])})" for t in tables)
    return Tool(ToolSpec(
        name="sql",
        description=(
            "Run one read-only SELECT on the medicine database (plain standard SQL, at most 200 rows). "
            "It holds only this patient's records: the current admission, any earlier admissions, and "
            f"the drugs catalog. Tables you may read: {listing}."
        ),
        input_schema=_obj({"query": _str("A single SELECT statement.")}),
    ), _sql)


# -- notes -------------------------------------------------------------------------------------

def _lit(value: str) -> str:
    """A quoted SQL string literal (no parameters: SQLite and Postgres use different placeholders)."""
    return "'" + str(value).replace("'", "''") + "'"


def _read_notes(ctx: AgentContext, args: dict) -> str:
    kind = args["kind"]
    base = ("SELECT n.admission_id, a.admitted_at, n.author_role, n.kind, n.text FROM notes n "
            "LEFT JOIN admissions a ON a.id = n.admission_id")
    if kind == "all_history":
        rows = ctx.db.query(base + " ORDER BY a.seq, n.kind")
    elif kind == "all":
        rows = ctx.db.query(base + f" WHERE n.admission_id = {_lit(ctx.admission_id)} ORDER BY n.kind")
    elif kind in NOTE_KINDS:
        rows = ctx.db.query(base + f" WHERE n.admission_id = {_lit(ctx.admission_id)} AND n.kind = {_lit(kind)}")
    else:
        raise ValueError(f"kind must be one of {list(NOTE_KINDS)}")
    if not rows:
        return f"No notes of kind {kind!r} found."
    return _json(rows)


READ_NOTES = Tool(ToolSpec(
    name="read_notes",
    description=(
        "Read free-text clinical notes. 'all', 'ed_note' and 'pharmacy_note' return notes for the "
        "current admission; 'all_history' returns this patient's notes from every stay so far, oldest first."
    ),
    input_schema=_obj({"kind": {"type": "string", "enum": list(NOTE_KINDS), "description": "Which notes."}}),
), _read_notes)


# -- role writes -------------------------------------------------------------------------------

def _queue_memory(ctx: AgentContext, text: str, metadata: dict) -> None:
    datapack_id = ctx.meko.check("write", HOME_DATAPACK[ctx.role])
    ctx.queue.submit(datapack_id, ctx.meko.conversation[1], text, metadata, agent_id=ctx.meko.role)


def _fields(item, keys: tuple[str, ...]) -> list[str]:
    item = item if isinstance(item, dict) else {}
    return [str(item.get(k) or "").strip() for k in keys]


def _record_intake(ctx: AgentContext, args: dict) -> str:
    meds = args.get("medicines") or []
    allergies = args.get("allergies") or []
    problems = [str(p).strip() for p in args.get("problems") or [] if str(p).strip()]
    lines = [f"Structured intake for admission {ctx.admission_id}.", "Medicines:"]
    for m in meds:
        name, dose, route, freq, note = _fields(m, ("name", "dose", "route", "frequency", "note"))
        line = " ".join(x for x in (name, dose or "(no dose recorded)", route, freq) if x)
        lines.append(f"- {line}" + (f" ({note})" if note else ""))
    if not meds:
        lines.append("- none recorded")
    lines.append("Allergies:")
    for a in allergies:
        sub, reaction, src = _fields(a, ("substance", "reaction", "source"))
        lines.append(f"- {sub}: {reaction or 'reaction not stated'}" + (f" (from {src})" if src else ""))
    if not allergies:
        lines.append("- none recorded")
    lines.append("Problems:")
    lines += [f"- {p}" for p in problems] or ["- none recorded"]
    lines.append(NOTICE)
    _queue_memory(ctx, "\n".join(lines), {
        "kind": "intake_record", "role": ctx.role, "admission_id": ctx.admission_id,
        "medicines": [_fields(m, ("name",))[0] for m in meds],
        "allergies": [_fields(a, ("substance",))[0] for a in allergies],
    })
    return (f"Intake recorded for {ctx.admission_id}: {len(meds)} medicines, {len(allergies)} allergies, "
            f"{len(problems)} problems.")


RECORD_INTAKE = Tool(ToolSpec(
    name="record_intake",
    description=(
        "Save the structured intake for this admission to the clinical record: home medicines, allergies "
        "and problems. Use an empty string for an unknown field. Call it once, before submit_findings."
    ),
    input_schema=_obj({
        "medicines": {"type": "array", "items": _obj({
            "name": _str("Medicine as charted."),
            "dose": _str("Dose as recorded, or empty if none is recorded."),
            "route": _str("Route, or empty."),
            "frequency": _str("Frequency, or empty."),
            "note": _str("Anything worth noting, such as where it was found, or empty."),
        })},
        "allergies": {"type": "array", "items": _obj({
            "substance": _str("Substance as recorded."),
            "reaction": _str("Reaction, or empty."),
            "source": _str("Where it is recorded: allergy list, a note, an earlier stay."),
        })},
        "problems": {"type": "array", "items": {"type": "string"}},
    }),
), _record_intake)


def _write_summary(ctx: AgentContext, args: dict) -> str:
    text = str(args["markdown"]).rstrip()
    if NOTICE not in text:
        text += f"\n\n{NOTICE}"
    filename = f"discharge-{ctx.admission_id}.md"
    ref = ctx.meko.put_artifact("clinical", filename, (text + "\n").encode("utf-8"), "text/markdown")
    return f"Saved {filename} (artifact {ref})."


WRITE_SUMMARY = Tool(ToolSpec(
    name="write_summary",
    description=(
        "Save the discharge summary for this admission as a markdown artifact in the clinical record. "
        "The synthetic-data line is added if missing. Call it once, before submit_findings."
    ),
    input_schema=_obj({"markdown": _str("The full discharge summary in markdown.")}),
), _write_summary)


def _code_stay(ctx: AgentContext, args: dict) -> str:
    codes = [str(c).strip() for c in args.get("codes") or [] if str(c).strip()]
    text = (f"Billing codes for admission {ctx.admission_id}: {', '.join(codes) or 'none'}.\n{NOTICE}")
    _queue_memory(ctx, text, {"kind": "billing_codes", "role": ctx.role,
                              "admission_id": ctx.admission_id, "codes": codes})
    return f"Recorded {len(codes)} billing codes for {ctx.admission_id}."


CODE_STAY = Tool(ToolSpec(
    name="code_stay",
    description=("Save the billing codes for this stay to the billing record. Each entry is one code, "
                 "optionally followed by ' - ' and a short reason. Call it once, before submit_findings."),
    input_schema=_obj({"codes": {"type": "array", "items": {"type": "string"}}}),
), _code_stay)


# -- public API --------------------------------------------------------------------------------

_ROLE_TOOLS: dict[Role, list[Tool]] = {
    "intake": [READ_NOTES, RECORD_INTAKE],
    "pharmacist": [READ_NOTES],
    "discharge": [READ_NOTES, WRITE_SUMMARY],
    "billing": [CODE_STAY],
}


def tools_for(role: Role, shared_enabled: bool = True) -> list[Tool]:
    """The role's own tools (the runner adds submit_findings). ``shared_enabled=False`` (the isolated
    arm) leaves shared_learnings out of search_context; the tool is omitted if nothing is searchable."""
    if role not in _ROLE_TOOLS:
        raise ValueError(f"unknown role {role!r}")
    search = [_search_tool(role, shared_enabled)] if _searchable(role, shared_enabled) else []
    return [*search, _sql_tool(role), *_ROLE_TOOLS[role]]


def system_prompt(role: Role) -> str:
    if role not in _ROLE_TOOLS:
        raise ValueError(f"unknown role {role!r}")
    return resources.files("handover.agents").joinpath("prompts", f"{role}.md").read_text(encoding="utf-8")


def _render(role: Role, findings: Findings | None) -> list[str]:
    if findings is None:
        return [f"- {role}: no findings (that step did not finish)."]
    out = [f"- {role}: {findings.summary.strip() or '(no summary)'}"]
    for f in findings.flags:
        src = f"{f.source}: {f.source_ref}" if f.source_ref else f.source
        out.append(f"  - [{f.severity}] {f.kind} | drugs: {', '.join(f.drugs)} | evidence: {f.evidence} "
                   f"| source: {src}")
    if findings.missing_info:
        out.append(f"  - missing info: {'; '.join(findings.missing_info)}")
    return out


_JOB: dict[Role, str] = {
    "intake": "Take in this admission and record the structured intake.",
    "pharmacist": "Reconcile this admission's medicines.",
    "discharge": "Do the final safety check and write the discharge summary for this admission.",
    "billing": "Code this stay for billing.",
}


def task_for(role: Role, admission_id: str, upstream: dict[Role, Findings | None]) -> str:
    lines = [f"Admission {admission_id}. {_JOB[role]}",
             "The database holds only this patient's records (this admission and any earlier admissions)."]
    shown = [r for r in UPSTREAM_FOR[role] if r in upstream]
    if shown:
        lines.append("Findings from earlier steps for this admission:")
        for r in shown:
            lines += _render(r, upstream[r])
    lines.append(f"When you are done, call {SUBMIT_FINDINGS}. {NOTICE}")
    return "\n".join(lines)

