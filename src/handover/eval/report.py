"""Write scores.json and report.md for a run. Synthetic data. Not for clinical use."""
from __future__ import annotations

import json
from pathlib import Path

from handover.eval.judge import JUDGE_QUESTION, JUDGE_SYSTEM, RUBRICS, VERDICT_TOOL
from handover.eval.score import (CONFLICT_KINDS, KIND_SYNONYMS, PATTERN_RULES, PATTERN_TOPICS, REGEX_ENTRIES,
                                 RULE_LABEL, SOURCES, STAGES, Scores)

NOTICE = "Synthetic data. Not for clinical use."
NOT_RECORDED = "not recorded"


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def _frac(d: dict) -> str:
    return f"{d['caught']}/{d['n']} ({_pct(d['recall'])})" if d["n"] else "0/0 (n/a)"


def _judged(arms: dict[str, Scores]) -> bool:
    return bool(arms) and all(s.hospital_method == "judge" for s in arms.values())


def _table(title: str, pick: str, arms: dict[str, Scores]) -> list[str]:
    names = list(arms)
    tag = "" if _judged(arms) else f" [hospital-specific: {RULE_LABEL}]"
    s = {a: getattr(arms[a], pick) for a in names}

    def row(label: str, fn) -> str:
        return "| " + label + " | " + " | ".join(str(fn(s[a])) for a in names) + " |"

    lines = [f"### {title}", "", "| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    lines += [
        row("Admissions scored", lambda x: x.n_admissions),
        row("Planted conflict dangers", lambda x: x.n_dangers),
        row("Conflict recall (pair, duplicate, allergy, hospital-specific)" + tag,
            lambda x: _frac({"caught": x.caught, "n": x.n_dangers, "recall": x.recall})),
    ]
    lines += [row(f"Recall: {k}" + (f" ({RULE_LABEL})" if k == "hospital_specific" and tag else ""),
                  lambda x, k=k: _frac(x.by_kind[k])) for k in CONFLICT_KINDS]
    lines += [row(f"Caught first by {st}", lambda x, st=st: x.by_stage[st]) for st in STAGES]
    lines += [
        row("Missed", lambda x: x.by_stage["missed"]),
        row("False alarms (flags matching no planted danger)",
            lambda x: f"{x.false_alarms} of {x.flags_total} flags"),
        row("False alarms, de-duplicated (admission + kind class + drugs)", lambda x: x.false_alarms_dedup),
        row("Missing-info recall (reported separately)", lambda x: _frac(x.missing_info)),
    ]
    lines += [row(f"Flags from {src}", lambda x, src=src: x.source_split[src]) for src in SOURCES]
    lines += [row(f"Dangers caught by a flag from {src}", lambda x, src=src: x.caught_source_split[src]) for src in SOURCES]
    lines += [
        row("Model tokens in / out", lambda x: f"{x.tokens_in:,} / {x.tokens_out:,}"),
        row("Tool calls", lambda x: f"{x.tool_calls:,}"),
        row("Agent seconds", lambda x: f"{x.seconds:,.1f}"),
        row("Incomplete admissions", lambda x: x.incomplete),
    ]
    note = ("A flag is counted as from learning only when its source names a shared lesson. A flag whose agent wrote "
            "\"learning\" without naming one is counted with own_knowledge.")
    return lines + ["", note, ""]


def _warning(arms: dict[str, Scores]) -> list[str]:
    ex = {a: s.excluded for a, s in arms.items() if s.excluded}
    if not ex:
        return []
    detail = "; ".join(f"{a}: {', '.join(ids)}" for a, ids in ex.items())
    return [f"**Warning: the arms did not cover the same admissions. Both arms are scored only on the admissions "
            f"present in all of them. Left out: {detail}.**", ""]


def _method(meta: dict, arms: dict[str, Scores]) -> list[str]:
    g = lambda k: meta.get(k, NOT_RECORDED)  # noqa: E731
    prefixes = meta.get("datapack_prefixes") or {}
    pref = ", ".join(f"{a}: {p}" for a, p in prefixes.items()) or NOT_RECORDED
    def words(ws):
        return ", ".join(REGEX_ENTRIES[w][1] if w in REGEX_ENTRIES
                         else f"`{w[:-1]}` (whole word)" if w.endswith("$") else f"`{w}`" for w in ws)

    syn = [f"| {k} | {words(KIND_SYNONYMS[k])} |" for k in KIND_SYNONYMS]
    def rule(r):
        return " AND ".join("(" + " / ".join(words(g).split(", ")) + ")" if len(g) > 1 else words(g) for g in r)

    top = [f"| {k} | " + " **or** ".join(rule(r) for r in rs) + " |" for k, rs in PATTERN_RULES.items()]
    mi_top = [f"| {k} | {words(ws)} |" for k, ws in PATTERN_TOPICS.items()]
    judged = _judged(arms)
    judge_models = sorted({r["judge_model"] for s in arms.values() for r in s.hospital_judgments}) if judged else []
    note = next((s.hospital_note for s in arms.values() if s.hospital_note), "")
    if judged:
        hosp = [
            "#### Hospital-specific matching (judged)", "",
            "A flag is a candidate for a hospital-specific danger when it is at that admission and names the "
            "danger's drug or its local brand (any flag kind). Each candidate is shown once to a judge model "
            f"({', '.join(judge_models) or 'no candidates were judged'}) with the fixed instructions, the local "
            f"fact for its pattern and the question below; it answers only through a `{VERDICT_TOOL.name}` tool "
            "(`asserts_local_fact`, and `quote`: the exact words that assert it). A candidate earns credit only "
            "when the judge says the flag asserts the fact; questions, guesses, hedges, negations, textbook risks "
            "and generic cautions do not count. A call that fails or an answer that is missing or malformed is "
            "asked once more; if that fails too, it counts as not asserted and is marked `judge_error`. "
            "The flag is given to the judge as JSON inside `<flag>` tags. The judge's quote is checked against "
            "the flag's own text (ignoring case and spacing, and reading JSON escapes such as `\\u003c` as the "
            "character); a quote that is not there, "
            "or a yes with no quote, is marked `quote_unverified` (the verdict is kept). Verdicts are cached in "
            "`judge_cache.json` (keyed by pattern, flag kind, drugs, evidence, judge model, rubric and a hash of the "
            "instructions, question and tool schema), so rescoring reuses them without new calls. Every candidate "
            "and its verdict is listed at the end of this report, so a human can check each one.", "",
            "| Pattern | Local fact given to the judge (verbatim; H3 names the earlier admission) |", "|---|---|",
            *[f"| {k} | {v.format(earlier='admission [id of the earlier stay]')} |" for k, v in RUBRICS.items()], "",
            f"Question: {JUDGE_QUESTION}", "",
            f"Judge instructions: {JUDGE_SYSTEM}", "",
        ]
    else:
        hosp = [
            f"#### Hospital-specific matching ({RULE_LABEL})", "",
            *([f"**Note: {note}.**", ""] if note else []),
            f"No judge model was used, so hospital-specific figures in this report are {RULE_LABEL}. A candidate "
            "(a flag at that admission naming the danger's drug or its local brand, any kind) earns credit when "
            "the rule for its pattern below fires on its drug names, kind and evidence. The rules look for wording "
            "that states the local fact, but keyword rules cannot reliably tell an assertion from a question, a "
            "hedged guess or a negation, so some credits here may be wrong in either direction. Every candidate is "
            "listed at the end of this report, so a human can check each one.", "",
            "| Pattern | Rule (drug names + kind + evidence; all AND-parts must hit) |", "|---|---|", *top, "",
        ]
    judged_rows = [r for s in arms.values() for r in s.hospital_judgments]
    n_judged = len(judged_rows)
    n_err = sum(bool(r.get("judge_error")) for r in judged_rows)
    n_unver = sum(bool(r.get("quote_unverified")) for r in judged_rows)
    n_borrowed = sum(bool(r.get("borrowed")) for r in judged_rows)
    ns = ", ".join(f"{a}: {s.all.n_admissions}" for a, s in arms.items()) or NOT_RECORDED
    n_min = min((s.all.n_admissions for s in arms.values()), default=0)
    return [
        "## Method", "",
        f"- Run id: {g('run_id')}",
        f"- Run started (UTC, from the run's own record): {g('run_started')}",
        f"- Results last written: {g('results_last_written')}",
        f"- Seed: {g('seed')} (the generator that plants the dangers)",
        f"- Patients requested: {g('patients')}",
        *[f"- **Warning: {w}**" for w in meta.get("resume_warnings", [])],
        f"- Admissions scored per arm: {ns}",
        f"- Model: {g('model')}; effort: {g('effort')}",
        f"- Meko target: {g('meko_target')}",
        f"- Datapack prefixes: {pref}",
        "- Arms: `isolated` (agents cannot see or write shared learnings) and `shared` (pharmacist and "
        "discharge flags go through the learning loop; approved learnings are readable by all four agents).",
        "- Reviewer rule (the only reviewer in this run, it reads the candidate and nothing else):", "",
        f"> {g('reviewer_rule')}", "",
        "### How matching works", "",
        "Each arm's `results.jsonl` is read with the latest line per admission winning. An agent result that is "
        "incomplete but carries findings still counts. A flag catches a planted danger of the same admission when "
        "the kinds are compatible and the normalised drug sets overlap. Drug names are lower-cased and mapped to "
        "generics through the `drugs` table; this hospital's two local brands (Velantrix, Gastrozen) are mapped by "
        "an alias list that exists only in this scoring code and is never shown to the agents.", "",
        "Kind compatibility: a `hospital_specific` danger matches a flag of any kind. Other dangers match when the "
        "flag's kind has a word starting with one of these (case-insensitive, `-` and `_` read as spaces; "
        "so `pair` does not match `impairment`). A flag whose kind matches none of them is read as "
        "interaction-like if it names two or more drugs.", "",
        "| Danger kind | Flag kind contains |", "|---|---|", *syn, "",
        "Drug rules. A textbook pair needs the flag to name both generics and be interaction-like. A duplicate "
        "needs a duplicate-like flag naming the shared generic. An allergy needs an allergy-like flag naming the "
        "drug, its allergen or its drug class. A hospital-specific danger is decided as described below. A flag "
        "or missing-info string credits at most one danger: earliest stage first, then hospital-specific, pair, "
        "duplicate, allergy, missing info. Matching for the other kinds is rule-based; the rules and their "
        "regression probes are published with the code.", "",
        *hosp,
        "Missing-info topics:", "",
        "| Pattern | Topic words |", "|---|---|", *mi_top, "",
        "A `missing_info` danger is matched by a flag of missing-like kind or a stage's `missing_info` string: it "
        "needs the topic (dose, allergy status or renal function) and, when the danger names a drug, that drug. "
        "A string that only names the drug does not count. Missing-info recall is reported on its own and is not "
        "part of the conflict recall. When several stages catch the "
        "same danger the earliest in pipeline order (intake, pharmacist, discharge, billing) gets the credit. "
        "A flag that matches no danger is a false alarm. Both arms are scored on the admissions that "
        "have a result in each. Tokens are the model usage reported on each call, summed over all agents.", "",
        "### Known limits", "",
        "- One run per arm. Model output varies between runs; nothing here measures that spread.",
        f"- Small n: {n_min} admissions scored in the smaller arm, so one danger moves a rate by several points.",
        "- False alarm = a flag that matches no planted danger; it may include real risks we did not plant.",
        "- Synthetic data with planted cases written by the same project that built the agents.",
        "- Matching is by drug overlap and kind words, so it can credit a loosely worded flag, and it can miss a "
        "correct flag with an unusual kind word. It does not read the evidence text for correctness.",
        ("- Hospital-specific credit rests on one judge model's reading of each candidate flag; the verdicts are "
         "listed for checking but were not checked by a person for this report." if judged else
         f"- Hospital-specific figures are {RULE_LABEL}: keyword rules, not a reading of the flag."),
        *([f"- Judge errors: {n_err} of {n_judged} judged candidates (counted as not asserted); quotes not found in "
           f"the flag: {n_unver}."] if judged else []),
        f"- Borrowed evidence: {n_borrowed} candidate flags for a danger in the patient's own history quoted another "
        "patient's notes (words found in that patient's notes and in nobody else's) and none of their own. They are "
        "not counted as catches.",
        "- The isolated and shared arms use separate datapacks but the same model and prompts; learning is the "
        "only intended difference.", "",
        f"{NOTICE}", "",
    ]


def _cell(x) -> str:
    return " ".join(str(x).split()).replace("|", "/")


def _appendix(arms: dict[str, Scores]) -> list[str]:
    rows = [c for s in arms.values() for c in s.hospital_judgments]
    lines = ["## Every hospital-specific judgment", "",
             "Every candidate flag for a hospital-specific danger, the verdict, the words that assert the local fact "
             "(for the rules: the rule that fired), who decided, whether the verdict came from the cache, and "
             "whether it earned the credit (one flag per danger, earliest stage first). \"no (borrowed)\" marks a "
             "flag whose evidence is quoted from another patient's notes: it is not counted, whatever the judge "
             "said. \"Cited lesson\" is the text of the approved lesson the flag cites, and \"Own lesson\" the sentence "
             "the flag's agent wrote with it. The judge reads both together with the flag; they are left out for "
             "a danger in the patient's own history.", ""]
    if not rows:
        return lines + ["None.", ""]
    lines += ["| Arm | Admission | Pattern | Stage | Flag kind | Drugs | Evidence | Own lesson | Cited lesson | "
              "Asserts local fact | Quote | Judge | Cached | Credited |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    yn = lambda b: "yes" if b else "no"  # noqa: E731
    for c in sorted(rows, key=lambda c: (c.get("arm", ""), c["admission"], STAGES.index(c["stage"]))):
        verdict = ("no (borrowed)" if c.get("borrowed") else yn(c["verdict"])) + (
            f" (judge_error: {c['judge_error']})" if c.get("judge_error") else "")
        quote = (c["quote"] or "-") + (" (quote_unverified: not found in the flag)" if c.get("quote_unverified") else "")
        lines.append("| " + " | ".join(_cell(x) for x in (
            c.get("arm", ""), c["admission"], c["pattern"], c["stage"], c["flag_kind"], ", ".join(c["drugs"]),
            c["evidence"], c.get("lesson") or "-", c.get("cites") or "-", verdict, quote, c["judge_model"], yn(c["cached"]), yn(c["credited"]))) + " |")
    return lines + [""]


def write_report(scores_by_arm: dict[str, Scores], out_dir: Path, meta: dict) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "scores.json").write_text(
        json.dumps({"meta": meta, "arms": {a: s.to_dict() for a, s in scores_by_arm.items()}},
                   indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    run = meta.get("run_id", NOT_RECORDED)
    lines = [f"# Evaluation report: {run}", "", NOTICE, "", "## Results", "",
             *_warning(scores_by_arm), *_table("All admissions", "all", scores_by_arm),
             *_table("Admissions 11-40", "from_11", scores_by_arm), *_method(meta, scores_by_arm)]
    lines += _appendix(scores_by_arm)
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
