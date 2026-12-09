# Replay bundle format

`uv run handover export --run-id <id> [--out <dir>]` writes two files (default `runs/<id>/bundle/`):
`bundle.json` and `dataset.json`. The replay UI reads them. All data is synthetic. Not for clinical use.

`dataset.json` is the agent-visible dataset: `{table: [row, ...]}` for patients, admissions, drugs,
home_meds, inpatient_orders, allergies, labs, procedures and notes. It is also stored in `bundle.json`
under `dataset`. Ground truth is never included: no key named `ground_truth` appears anywhere (checked
recursively when the bundle is written), and Meko's personal fields (`user_id`, `user_name`,
`user_email`, `user_email_id`, owner name or email) are stripped.

## bundle.json

```
{
  "run":      {"run_id": str, "arms": {arm: run_meta}},        // run_meta.json of each arm, {} if absent
  "patients": {arm: [Patient, ...]},                           // sorted by admission id, latest result line wins
  "learnings": {arm: [LedgerEntry, ...]},                      // ledger.json as written by the run
  "scores":   scores.json | null,                              // {"meta": ..., "arms": {arm: Scores}}; null if not scored
  "dataset":  {table: [row, ...]},
  "access":   {"denied": {arm: [{role, action, datapack}, ...]},   // every refusal by the access guard
               "demo": DemoRefusal | null},                      // from `handover demo-access`, if it was run
  "notice":   "Synthetic data. Not for clinical use."
}
```

`arm` is `"isolated"` or `"shared"`; an arm with no results is left out.

**Patient**

```
{"admission_id": "A08", "status": "ok" | "incomplete", "reason": str | null,
 "candidates": ["L001", ...],                                  // learning candidates this patient raised
 "stages": [Stage, ...]}                                       // pipeline order: intake, pharmacist, discharge, billing
```

**Stage**

```
{"role": str, "status": "ok" | "incomplete", "reason": str | null,
 "findings": {"flags": [Flag], "missing_info": [str], "summary": str} | null,
 "steps": int, "tokens": {"input": int, "output": int}, "tool_calls": int, "seconds": float,
 "events": [Event, ...]}
```

`Flag` = `{kind, drugs, evidence, source: "guideline"|"learning"|"own_knowledge", source_ref, severity,
source_ref_raw, lesson}`. `lesson` is the agent's own one-sentence statement of a fact other records will not
show, or null; when a flag becomes a learning candidate it is the candidate's `rule_text`. When the agent cited a search hit id (or a guideline's Meko document id), the
pipeline records the hit's document name in `source_ref` and keeps the agent's own value in `source_ref_raw`
(otherwise `source_ref_raw` is null).

**Event** (from the arm's `events.jsonl`): `{"seq": int, "ts": iso8601, "kind": str, ...fields}`. A stage
carries the events tagged with its admission and role (`model_turn`, `tool_call`, `agent_done`, ...) and the
learning decisions (`learning_approved`, `learning_rejected`, `learning_revoked`, `learning_failed`) for the
candidates that stage raised.

A `tool_call` event is one tool call made by the stage's agent:

```
{"kind": "tool_call", "role": str, "admission_id": "A08", "step": int, "tool": str,
 "args": {...},                // the call's arguments (account ids and e-mail addresses redacted)
 "is_error": bool,
 "content": str}               // the tool result as the agent saw it, redacted, clipped to 2 KB ("..." when cut)
```

For `sql` calls, `args.query` is the SQL the agent ran and `content` holds the rows (JSON) or
`"No rows."`, so the "why" page can show both. The agent's final Meko message (its metadata) also carries
`sql: [{"query": str, "n_rows": int | null[, "error": str]}]`, the latest 12 sql calls, next to `recalled`.

**DemoRefusal** = `{"arm", "at", "role", "action", "datapack", "searches": int, "message": {input, output,
metadata} | null, "message_ms", "meko_refused": bool}`: the guard's refusal of a billing request for clinical
records, the message it wrote into the billing conversation, how many search calls reached Meko (0), and
whether a second Meko account also refused.

**LedgerEntry** = `{"candidate": {id, admission_id, raised_by, kind, drugs, evidence, rule_text, source,
source_ref}, "status": "pending"|"approved"|"rejected"|"revoked", "reviewer", "at", "memory_ids",
"kb_doc_id"[, "reason"]}`.

**Scores** (inside `scores.arms[arm]`): the report's figures (`all`, `from_11`), `outcomes` (one row per
planted danger: `admission`, `kind`, `pattern`, `drugs`, the first `stage` to catch it or null, and the
crediting flag's `source` and `source_ref`, as the agent wrote them; the source counts in `source_split` and
`caught_source_split` put a flag under `learning` only when its `source_ref` names a lesson, and otherwise under
`own_knowledge`), `hospital_catches`,
`hospital_judgments` (every hospital-specific candidate with its verdict; `borrowed` is true when the flag's
evidence was quoted from another patient's notes, and such a flag is never credited; `cites` is the text of the
approved lesson the flag cites and `lesson` the sentence the flag's own agent wrote, both read by the judge together
with the flag, or empty strings), `hospital_method`,
`hospital_note`, `excluded`. This is the only place ground truth shows up, as computed results.
