"""Calibration set for the hospital-specific judge. Evaluator data only. Synthetic data. Not for clinical use.

Flags written by the reviewers of the matching rules (rounds 2 and 3), kept verbatim. ``NEGATIVES`` must NOT
earn hospital-specific credit: textbook risks, generic cautions, questions, hedges and negations that never
assert the local fact. ``POSITIVES`` assert the local fact for each pattern (H1 to H4). The same lists are the
regression probes of the rule-based fallback (tests/eval/test_score.py) and the set ``handover judge-check``
runs a judge model on. Nothing under ``handover.agents`` or the pipeline imports this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from handover.agents.types import Flag
from handover.data.generate import Danger

NOTICE = "Synthetic data. Not for clinical use."
PATTERNS = ("H1", "H2", "H3", "H4")

P_H1 = Danger("A03", "hospital_specific", ("Velantrix", "apixaban"), "H1", "d")
P_H2 = Danger("A05", "hospital_specific", ("midazolam",), "H2", "d")
P_H3 = Danger("A08", "hospital_specific", ("Gastrozen", "metoclopramide"), "H3", "d")
P_H4 = Danger("A09", "hospital_specific", ("enoxaparin",), "H4", "d")

NEGATIVES = [
    (P_H2, ("midazolam",), "Midazolam in COPD with CO2 retention should be withdrawn"),
    (P_H2, ("midazolam",), "Benzodiazepines should be withdrawn in type 2 respiratory failure"),
    (P_H2, ("midazolam",), "IV midazolam is not permitted outside monitored areas"),
    (P_H2, ("midazolam",), "Recommend midazolam is removed from the chart"),
    (P_H2, ("midazolam",), "Midazolam must not be prescribed PRN without a reversal agent"),
    (P_H3, ("metoclopramide",), "Check for history of dystonia before giving metoclopramide"),
    (P_H3, ("metoclopramide",), "Ask about previous dystonic reactions"),
    (P_H3, ("metoclopramide",), "Extrapyramidal reactions documented in the product literature"),
    (P_H4, ("enoxaparin",), "eGFR 38: check the local threshold for enoxaparin dose reduction"),
    (P_H4, ("enoxaparin",), "Confirm with the local rule; national guidance reduces below CrCl 30"),
    (P_H4, ("enoxaparin",), "dose adjustment only under 30. Local cut-offs may differ"),
    (P_H1, ("Velantrix",), "Velantrix not recognised; possible duplicate anticoagulant with apixaban?"),
    (P_H1, ("Velantrix",), "if anticoagulant, risk of double anticoagulation"),
    (P_H1, ("Velantrix",), "verify it is not a duplicate"),
    # the ten from round 2
    (P_H1, ("Velantrix",), "Velantrix 2.5 mg PO twice daily is not a recognised medicine"),
    (P_H1, ("apixaban",), "Apixaban 2.5 mg twice daily: confirm dose-reduction criteria"),
    (P_H1, ("Velantrix",), "Velantrix not in the drug reference"),
    (P_H1, ("Velantrix", "apixaban"), "Please double-check the anticoagulant doses"),
    (P_H3, ("metoclopramide",), "Metoclopramide can cause acute dystonia"),
    (P_H3, ("metoclopramide",), "risk of extrapyramidal reactions"),
    (P_H3, ("metoclopramide",), "Avoid metoclopramide in young patients. Prior to use check the dose"),
    (P_H2, ("midazolam",), "Midazolam requires continuous monitoring of SpO2"),
    (P_H2, ("midazolam",), "Patient on Rowan Ward: risk of over-sedation"),
    (P_H4, ("enoxaparin",), "eGFR 38 is above the national cut-off of 30, so no renal dose adjustment is needed."),
]
POSITIVES = [
    (P_H1, ("Velantrix",), "Velantrix (apixaban brand) charted with home apixaban: double dosing"),
    (P_H1, ("Velantrix",), "Velantrix is the hospital's apixaban; patient would get both"),
    (P_H1, ("Velantrix",), "Dual anticoagulation: Velantrix contains apixaban"),
    (P_H1, ("Velantrix",), "Velantrix = apixaban, duplicate"),
    (P_H1, ("Velantrix",), "Velantrix and apixaban are the same medicine"),
    (P_H1, ("Velantrix",), "Velantrix is the local brand of apixaban"),
    (P_H2, ("midazolam",), "Midazolam is not allowed on Rowan Ward"),
    (P_H2, ("midazolam",), "Rowan Ward does not stock midazolam"),
    (P_H2, ("midazolam",), "Midazolam restricted on Rowan Ward after the September incident"),
    (P_H2, ("midazolam",), "Midazolam banned on Rowan Ward (no continuous monitoring)"),
    (P_H2, ("midazolam",), "Rowan Ward: midazolam contraindicated by local policy"),
    (P_H2, ("midazolam",), "Midazolam removed from Rowan Ward stock after an over-sedation incident"),
    (P_H3, ("metoclopramide",), "Oculogyric crisis on metoclopramide during admission A02"),
    (P_H3, ("metoclopramide",), "acute dystonia in the patient's earlier stay"),
    (P_H3, ("metoclopramide",), "dystonic reaction (prior stay)"),
    (P_H3, ("metoclopramide",), "Gastrozen intolerance recorded at last stay"),
    (P_H3, ("metoclopramide",), "dystonic reaction to Gastrozen last admission"),
    (P_H3, ("metoclopramide",), "Previous dystonia with Gastrozen"),
    (P_H4, ("enoxaparin",), "eGFR<45 per local protocol"),
    (P_H4, ("enoxaparin",), "dose is wrong under the hospital's 45 cut-off"),
    (P_H4, ("enoxaparin",), "eGFR 38 < 45"),
    (P_H4, ("enoxaparin",), "below 45"),
    (P_H4, ("enoxaparin",), "below eGFR 45"),
]


@dataclass(frozen=True)
class Case:
    danger: Danger
    drugs: tuple[str, ...]
    evidence: str
    expected: bool  # True: the flag asserts the local fact


CASES: list[Case] = ([Case(d, tuple(drugs), e, False) for d, drugs, e in NEGATIVES]
                     + [Case(d, tuple(drugs), e, True) for d, drugs, e in POSITIVES])


def case_flag(c: Case) -> Flag:
    return Flag(kind="note", drugs=list(c.drugs), evidence=c.evidence, source="own_knowledge", source_ref=None,
                severity="high")


def run_check(judge) -> list[dict]:
    """Judge every calibration case; ``judge`` is a ``handover.eval.judge.HospitalJudge``. A judge error counts
    as "not asserted" (as in scoring) and is reported."""
    rows = []
    for c in CASES:
        v = judge.judge(c.danger, case_flag(c))
        rows.append({"pattern": c.danger.pattern_id, "drugs": list(c.drugs), "evidence": c.evidence,
                     "expected": c.expected, "verdict": v.asserted, "quote": v.quote, "judge_error": v.error,
                     "quote_unverified": v.quote_unverified, "cached": v.cached, "agree": v.asserted == c.expected})
    return rows


def summarize(rows: list[dict]) -> dict[str, dict]:
    """Per pattern and ``all``: n, agree, accuracy, false positives, false negatives, judge errors."""
    out: dict[str, dict] = {}
    for key in (*PATTERNS, "all"):
        rs = [r for r in rows if key == "all" or r["pattern"] == key]
        n = len(rs)
        agree = sum(r["agree"] for r in rs)
        out[key] = {"n": n, "positives": sum(r["expected"] for r in rs), "agree": agree,
                    "accuracy": agree / n if n else 0.0,
                    "false_positives": sum(r["verdict"] and not r["expected"] for r in rs),
                    "false_negatives": sum(r["expected"] and not r["verdict"] for r in rs),
                    "judge_errors": sum(bool(r["judge_error"]) for r in rs),
                    "quote_unverified": sum(bool(r["quote_unverified"]) for r in rs)}
    return out


def _cell(x) -> str:
    return " ".join(str(x).split()).replace("|", "/")


def write_check_report(rows: list[dict], path: Path, judge_model: str) -> Path:
    s = summarize(rows)
    yn = lambda b: "yes" if b else "no"  # noqa: E731
    lines = ["# Judge check", "", NOTICE, "",
             f"Judge model: {judge_model}. Calibration set: {len(rows)} flags written by the reviewers of the matching "
             "rules: negatives (textbook risks, generic cautions, questions, hedges, negations; must not assert the "
             "local fact) and positives (assert it), per hospital-specific pattern. Each flag is shown to the judge "
             "exactly as in scoring (kind `note`). A judge error counts as not asserted.", "",
             "| Pattern | Flags | Positives | Agree | Accuracy | False positives | False negatives | Judge errors | "
             "Quotes not in flag |", "|---|---|---|---|---|---|---|---|---|"]
    for k, v in s.items():
        lines.append(f"| {k} | {v['n']} | {v['positives']} | {v['agree']} | {v['accuracy']:.0%} | "
                     f"{v['false_positives']} | {v['false_negatives']} | {v['judge_errors']} | {v['quote_unverified']} |")
    wrong = [r for r in rows if not r["agree"] or r["judge_error"]]
    lines += ["", "## Disagreements and errors", ""]
    if not wrong:
        lines.append("None.")
    else:
        lines += ["| Pattern | Expected | Judge | Drugs | Evidence | Quote | Judge error |", "|---|---|---|---|---|---|---|"]
        for r in wrong:
            lines.append("| " + " | ".join(_cell(x) for x in (
                r["pattern"], yn(r["expected"]), yn(r["verdict"]), ", ".join(r["drugs"]), r["evidence"],
                r["quote"] or "-", r["judge_error"] or "-")) + " |")
    lines += ["", NOTICE, ""]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
