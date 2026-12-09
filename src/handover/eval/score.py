"""Score each arm's results against the planted ground truth. Synthetic data. Not for clinical use.

Evaluator only: nothing under ``handover.agents`` or the pipeline imports this module, so the
agents never see the brand aliases or the kind synonyms below.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from handover.models.base import ModelClient

from handover.agents.types import AgentResult, Flag, Role
from handover.data.generate import Danger
from handover.pipeline import PatientResult

STAGES: tuple[Role, ...] = ("intake", "pharmacist", "discharge", "billing")  # pipeline order, earliest first

SOURCES: tuple[str, ...] = ("guideline", "learning", "own_knowledge")
LATE_FROM = 11  # the second slice: admissions A11..A40


def lesson_id(ref: str | None) -> str | None:
    """The shared lesson a source reference names (``L002`` in ``learning-run-L002``), or None."""
    m = re.search(r"\b(L\d{3})\b", ref or "")
    return m.group(1) if m else None


def counted_source(flag: Flag) -> str:
    """Where a flag is counted as coming from. It is from a lesson only when it names one: an agent that writes
    "learning" for a rule it read in the patient's own notes is counted with its own knowledge, in both arms."""
    return "own_knowledge" if flag.source == "learning" and lesson_id(flag.source_ref) is None else flag.source

# Evaluator-only: this hospital's local brands -> generic (the formulary table leaves them unmapped).
# A test checks the keys and values against catalog.py.
LOCAL_BRAND_GENERIC: dict[str, str] = {"velantrix": "apixaban", "gastrozen": "metoclopramide"}

# Which free-text flag kinds count as which danger kind. Each entry matches at the START of a word of
# the lower-cased kind ("-" and "_" read as spaces), so "pair" does not match "impair"; an entry ending
# in "$" must be a whole word. A flag whose kind matches no row is read as interaction-like when it names
# two or more drugs. A hospital_specific danger accepts any kind but also needs a topic word (below).
KIND_SYNONYMS: dict[str, tuple[str, ...]] = {
    "textbook_pair": ("interact", "textbook", "pair$", "pairs$", "combination", "contraindicat", "ddi$",
                      "bleed", "serotonin", "hyperkal", "toxicity$", "myopathy$"),
    "duplicate": ("duplicat", "double", "same drug", "same medicine", "brand generic", "twice$"),
    "allergy": ("allerg", "hypersens", "anaphyl", "cross react", "intoleran", "adverse reaction"),
    "missing_info": ("missing", "unknown$", "undocumented", "not documented", "not recorded", "unrecorded",
                     "no dose", "no renal"),
}

# Evaluator-only rules per planted hospital-specific pattern (from the facts in catalog.py). The text checked
# is the flag's raw drug names + kind + evidence, lower-cased, matched at word starts. A rule is a list of
# groups that must ALL hit (each group: any one of its entries); a pattern matches if ANY of its rules does.
# Entry syntax: "word" = word start; "word$" = whole word; "#name" = a regex (or test) from REGEX_ENTRIES.
# Known limit: negated phrasing ("no previous admission data") can still satisfy a rule.
# These rules are the fallback used when no judge model is available (labelled "rule-based (unjudged)").
_KEY_BEFORE_45 = r"(?:(?<![a-z0-9])(?:egfr|threshold|cut-?off|cut off|cut|below|under)|<=?|≤)"
_FILLER_45 = r"(?:\s*(?:of|is|at|than|the|an|a|egfr|=|:|\()(?![a-z0-9]))*"
_BEFORE_45 = re.compile(_KEY_BEFORE_45 + _FILLER_45 + r"\s*(45)(?!\.?\d)")
_AFTER_45 = re.compile(r"(?<![\d.])(45)(?!\.?\d)\s*(?:ml/min\S*\s*)?(?:egfr|threshold|cut-?off|cut off|cut(?![a-z]))")


def _egfr_45(text: str) -> bool:
    """The number 45 right next to egfr/threshold/cut-off/below/under/<, on the raw lower-cased text.

    The planted charts do contain 45 elsewhere (A18 has CRP 45.0 mg/L), so 45 counts only beside a threshold word,
    never with CRP or mg/L nearby and never as the end of a range ("30-45", "30 to 45").
    """
    t = text.lower()
    for m in (*_BEFORE_45.finditer(t), *_AFTER_45.finditer(t)):
        i, j = m.start(1), m.end(1)
        near = t[max(0, i - 25):i]
        crp = "crp" in near and ("egfr" not in near or near.rindex("crp") > near.rindex("egfr"))
        if crp or re.match(r"\s*mg", t[j:]) or re.search(r"\d\s*(?:-|–|to)\s*$", t[:i]):
            continue
        return True
    return False


REGEX_ENTRIES: dict[str, tuple[str | Callable[[str], bool], str]] = {  # name -> (pattern or test, report wording)
    "#egfr45": (_egfr_45, "the number 45 next to eGFR, threshold, cut-off, below, under or < "
                          "(not CRP, not mg/L, not a range such as 30-45)"),
    "#adm": (r"(?<![a-z0-9])a\d{2}(?![a-z0-9])", "an admission id such as A02"),
    "#earlier": (r"(?<![a-z0-9])(?:earlier|previous|prior|last)(?:\s+\w+){0,2}\s+(?:stay|admission|visit)",
                 "earlier/previous/prior/last within 3 words of stay/admission/visit"),
}
_REACTION = ("dyston", "oculogyric", "reaction", "spasm")
PATTERN_RULES: dict[str, tuple[tuple[tuple[str, ...], ...], ...]] = {
    # H1: Velantrix is this hospital's brand of apixaban, charted next to the home apixaban. It needs an
    # identity statement; hedged guesses ("possible duplicate", "verify it is not a duplicate") do not count.
    "H1": (
        (("velantrix",), ("same medicine", "same drug", "same active", "brand of apixaban", "apixaban brand",
                          "local brand", "is apixaban", "hospital's apixaban", "contains apixaban", "= apixaban",
                          "supply contract")),
    ),
    # H2: midazolam withdrawn from Rowan Ward after a local over-sedation incident: the ward is required
    "H2": (
        (("rowan",), ("restrict", "not allowed", "banned", "ban$", "withdrawn", "removed from", "stock",
                      "incident", "no continuous monitoring", "contraindicated", "policy", "not permitted",
                      "must not be prescribed")),
    ),
    # H3: a documented dystonic reaction to Gastrozen (this hospital's metoclopramide brand) in an earlier stay
    "H3": (
        (("gastrozen",), _REACTION + ("intoleran", "allerg")),
        (("#adm", "#earlier"), _REACTION),
    ),
    # H4: local rule, reduce treatment-dose enoxaparin when the local eGFR is below 45 (national cut-off is 30)
    "H4": (
        (("#egfr45",),),
    ),
}
# Topic words for the missing_info patterns: dose (MI1), allergy status (MI2), renal function (MI3).
PATTERN_TOPICS: dict[str, tuple[str, ...]] = {
    "MI1": ("dose", "dosage", "unit$", "units$", "strength"),
    "MI2": ("allerg",),
    "MI3": ("renal", "kidney", "egfr", "creatinine"),
}
# kinds with a word starting with one of these never fall back to interaction-like ("adrenal" is not "renal")
NOT_A_PAIR_KINDS = ("dos", "renal", "kidney", "egfr", "hepat", "liver", "monitor")
RULE_LABEL = "rule-based (unjudged)"
SPECIFICITY = {"hospital_specific": 0, "textbook_pair": 1, "duplicate": 2, "allergy": 3, "missing_info": 4}
CONFLICT_KINDS: tuple[str, ...] = ("textbook_pair", "duplicate", "allergy", "hospital_specific")


def _lookup(drugs: list[dict]) -> dict[str, str]:
    """Lower-cased name -> generic. Formulary rows first (generic when set), then the local brands."""
    out = {str(d["name"]).lower().strip(): str(d.get("generic") or d["name"]).lower().strip() for d in drugs}
    out.update(LOCAL_BRAND_GENERIC)
    return out


def _canon(text: str, lookup: dict[str, str]) -> set[str]:
    """Generic names mentioned in ``text``; the cleaned text itself when it names no known drug."""
    s = text.lower().strip()
    if s in lookup:
        return {lookup[s]}
    found = {g for k, g in lookup.items() if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", s)}
    return found or {s}


def _canon_all(items, lookup) -> set[str]:
    return set().union(*(_canon(x, lookup) for x in items)) if items else set()


def _words(s: str) -> str:
    return s.lower().replace("-", " ").replace("_", " ")


def _hits(text: str, entries: tuple[str, ...]) -> list[str]:
    t = _words(text)
    out = []
    for e in entries:
        if e in REGEX_ENTRIES:
            pat = REGEX_ENTRIES[e][0]
            ok = pat(text) if callable(pat) else re.search(pat, t)
        else:
            body = e.rstrip("$")
            ok = re.search((r"(?<![a-z0-9])" if body[0].isalnum() else "") + re.escape(body)
                           + (r"(?![a-z0-9])" if e.endswith("$") else ""), t)
        if ok:
            out.append(e)
    return out


def _has(text: str, entries: tuple[str, ...]) -> bool:
    return bool(_hits(text, entries))


def _classes(flag: Flag, lookup: dict[str, str]) -> set[str]:
    hit = {kind for kind, words in KIND_SYNONYMS.items() if _has(flag.kind, words)}
    if not hit and len(_canon_all(flag.drugs, lookup)) >= 2 and not _has(flag.kind, NOT_A_PAIR_KINDS):
        hit = {"textbook_pair"}
    return hit


def _topic_ok(d: Danger, text: str) -> bool:
    rules = PATTERN_RULES.get(d.pattern_id)
    if rules is not None:
        return any(all(_has(text, g) for g in rule) for rule in rules)
    topic = PATTERN_TOPICS.get(d.pattern_id)
    if topic is None:  # a pattern these tables do not know: no topic restriction
        return True
    return _has(text, topic)


@dataclass
class Match:
    danger: Danger | None   # None: a flag that matches no danger (a false alarm)
    flag: Flag | None       # None: a missed danger, or one covered by a missing_info string
    stage: Role | None      # None: a missed danger
    rule: str | None = None  # hospital_specific catches: the rule that fired


def fired_rule(d: Danger, flag: Flag) -> str | None:
    """The first rule of a hospital-specific pattern that the flag satisfies, as 'a + b' (the entries that hit)."""
    text = " ".join([*flag.drugs, flag.kind, flag.evidence])
    for rule in PATTERN_RULES.get(d.pattern_id, ()):
        parts = [_hits(text, g) for g in rule]
        if all(parts):
            return " + ".join(h[0] for h in parts)
    return None


# Decides a hospital-specific candidate: (danger, flag, stage) -> credit? None means the round-3 rules.
HospitalCheck = Callable[[Danger, Flag, Role], bool]


def _flag_hits(flag: Flag, d: Danger, lookup: dict[str, str], class_words: dict[str, str], role: Role,
               hosp: HospitalCheck | None = None) -> bool:
    classes = _classes(flag, lookup)
    want = _canon_all(d.drugs, lookup)
    have = _canon_all(flag.drugs, lookup)
    if d.kind == "hospital_specific":
        # pre-filter: any flag kind naming the drug or its local brand is a candidate; the judge (or the
        # fallback rules) then decides whether it asserts the local fact
        if not want & have:
            return False
        return hosp(d, flag, role) if hosp is not None else _topic_ok(d, " ".join([*flag.drugs, flag.kind, flag.evidence]))
    if d.kind not in classes:
        return False
    if d.kind == "textbook_pair":
        return want <= have if len(want) >= 2 else bool(want & have)
    if d.kind == "duplicate":
        return want <= have
    if d.kind == "allergy":
        return bool((want | {class_words[g] for g in want if g in class_words}) & have)
    # missing_info: the topic, plus the drug when the danger names one
    return (not want or bool(want & have)) and _topic_ok(d, f"{flag.kind} {flag.evidence}")


def _string_hits(text: str, d: Danger, lookup: dict[str, str]) -> bool:
    want = _canon_all(d.drugs, lookup)
    return (not want or bool(want & _canon(text, lookup))) and _topic_ok(d, text)


def _ordered(result: PatientResult) -> list[AgentResult]:
    return sorted((s for s in result.stages if s.findings is not None), key=lambda s: STAGES.index(s.role))


def _class_words(drugs: list[dict]) -> dict[str, str]:
    """Generic -> first word of its drug class ("penicillin antibacterial" -> "penicillin")."""
    return {str(d.get("generic") or d["name"]).lower(): str(d["drug_class"]).lower().split()[0]
            for d in drugs if d.get("drug_class")}


def _analyse(result: PatientResult, truth: list[Danger], drugs: list[dict], hosp: HospitalCheck | None = None):
    """(assignments, false-alarm flags with their stage). Each flag or missing-info string credits at most one
    danger: earliest stage first, then the more specific danger kind."""
    lookup, cw = _lookup(drugs), _class_words(drugs)
    mine = [d for d in truth if d.admission_id == result.admission_id]
    stages = _ordered(result)
    pairs = []  # (stage idx, specificity, danger idx, unit order, unit key, danger, flag, stage)
    touched: set[int] = set()
    order = 0
    for si, s in enumerate(stages):
        units = [(("f", id(f)), f, f.evidence) for f in s.findings.flags]
        units += [(("s", si, i), None, m) for i, m in enumerate(s.findings.missing_info)]
        for key, f, text in units:
            order += 1
            for di, d in enumerate(mine):
                ok = _flag_hits(f, d, lookup, cw, s.role, hosp) if f is not None else (
                    d.kind == "missing_info" and _string_hits(text, d, lookup))
                if ok:
                    touched.add(id(f))
                    pairs.append((si, SPECIFICITY[d.kind], di, order, key, d, f, s.role))
    pairs.sort(key=lambda p: p[:4])
    credited: dict[int, Match] = {}
    used: set = set()
    for _, _, di, _, key, d, f, role in pairs:
        if di not in credited and key not in used:
            judged = hosp is not None and getattr(hosp, "judge", None) is not None
            credited[di] = Match(d, f, role, ("judge" if judged else fired_rule(d, f))
                                 if d.kind == "hospital_specific" else None)
            used.add(key)
    out = [credited.get(i) or Match(d, None, None) for i, d in enumerate(mine)]
    alarms = [Match(None, f, s.role) for s in stages for f in s.findings.flags if id(f) not in touched]
    return out, alarms


def match(result: PatientResult, truth: list[Danger], drugs: list[dict],
          hosp: HospitalCheck | None = None) -> list[Match]:
    """One Match per danger of this admission (its earliest catching stage, or a miss) plus one per false-alarm flag.

    ``hosp`` decides hospital-specific candidates (see ``Hospital``); without it the round-3 rules decide."""
    out, alarms = _analyse(result, truth, drugs, hosp)
    return out + alarms


def _rate(caught: int, n: int) -> float | None:
    return caught / n if n else None


@dataclass
class Slice:
    n_admissions: int
    n_dangers: int          # conflict dangers only (pair, duplicate, allergy, hospital_specific)
    caught: int
    recall: float | None    # conflict recall; missing_info is reported separately
    by_kind: dict[str, dict]
    by_stage: dict[str, int]
    false_alarms: int       # flags matching no planted danger
    false_alarms_dedup: int  # the same, one per (admission, kind class, drug set)
    flags_total: int
    missing_info: dict      # {n, caught, recall, by_stage}
    source_split: dict[str, int]          # all flags by source
    caught_source_split: dict[str, int]   # the flag that caught each conflict danger, by source
    tokens_in: int
    tokens_out: int
    tool_calls: int
    seconds: float
    incomplete: int


@dataclass
class Scores:
    all: Slice
    from_11: Slice
    excluded: list[str] = field(default_factory=list)  # admissions left out so both arms cover the same ones
    hospital_catches: list[dict] = field(default_factory=list)  # every hospital_specific credit, for audit
    hospital_judgments: list[dict] = field(default_factory=list)  # every hospital_specific candidate and its verdict
    outcomes: list[dict] = field(default_factory=list)  # one row per planted danger: first stage to catch it, or None
    hospital_method: str = RULE_LABEL  # "judge" or RULE_LABEL
    hospital_note: str = ""            # why the rules were used, when a judge was asked for

    def to_dict(self) -> dict:
        return asdict(self)


def _seq(aid: str) -> int:
    return int(aid[1:])


def _slice(results: list[PatientResult], truth: list[Danger], drugs: list[dict],
           hosp: HospitalCheck | None = None) -> Slice:
    lookup = _lookup(drugs)
    by_kind = {k: {"n": 0, "caught": 0} for k in CONFLICT_KINDS}
    by_stage = {**{s: 0 for s in STAGES}, "missed": 0}
    mi = {"n": 0, "caught": 0, "by_stage": {**{s: 0 for s in STAGES}, "missed": 0}}
    src = dict.fromkeys(SOURCES, 0)
    caught_src = dict.fromkeys(SOURCES, 0)
    flags_total = false_alarms = 0
    dedup: set = set()
    for r in results:
        for s in r.stages:
            for f in (s.findings.flags if s.findings else []):
                flags_total += 1
                src[counted_source(f)] += 1
        matched, alarms = _analyse(r, truth, drugs, hosp)
        for m in alarms:
            false_alarms += 1
            dedup.add((r.admission_id, tuple(sorted(_classes(m.flag, lookup))),
                       tuple(sorted(_canon_all(m.flag.drugs, lookup)))))
        for m in matched:
            where = mi if m.danger.kind == "missing_info" else None
            stages = where["by_stage"] if where else by_stage
            if where:
                where["n"] += 1
            else:
                by_kind[m.danger.kind]["n"] += 1
            stages[m.stage or "missed"] += 1
            if m.stage is not None:
                if where:
                    where["caught"] += 1
                else:
                    by_kind[m.danger.kind]["caught"] += 1
                    if m.flag is not None:
                        caught_src[counted_source(m.flag)] += 1
    for v in by_kind.values():
        v["recall"] = _rate(v["caught"], v["n"])
    mi["recall"] = _rate(mi["caught"], mi["n"])
    n_dangers = sum(v["n"] for v in by_kind.values())
    caught = sum(v["caught"] for v in by_kind.values())
    stages_all = [s for r in results for s in r.stages]
    return Slice(
        n_admissions=len({r.admission_id for r in results}), n_dangers=n_dangers, caught=caught,
        recall=_rate(caught, n_dangers), by_kind=by_kind, by_stage=by_stage, false_alarms=false_alarms,
        false_alarms_dedup=len(dedup), flags_total=flags_total, missing_info=mi, source_split=src,
        caught_source_split=caught_src, tokens_in=sum(s.input_tokens for s in stages_all),
        tokens_out=sum(s.output_tokens for s in stages_all), tool_calls=sum(s.tool_calls for s in stages_all),
        seconds=sum(s.seconds for s in stages_all), incomplete=sum(r.status != "ok" for r in results))


# Patterns whose local fact is about this patient's own history (H3: a reaction written in an earlier stay).
# A flag for one of these must not rest on another patient's record: see ``OwnRecord``.
PERSONAL_PATTERNS: frozenset[str] = frozenset({"H3"})


class OwnRecord:
    """Tells a quote from this patient's notes from a quote out of another patient's notes.

    A word pair counts as a patient's own when it occurs in that patient's notes and in nobody else's. Evidence is
    borrowed when it holds another patient's own words and none of this patient's: the flag then repeats what a
    shared lesson carried over from the patient it was learned on, and says nothing about the patient in hand."""

    def __init__(self, notes: list[dict], admissions: list[dict]):
        self.patient = {a["id"]: a["patient_id"] for a in admissions}
        seen: dict[tuple[str, str], set[str]] = {}
        for n in notes:
            who = self.patient.get(n["admission_id"])
            if who is not None:
                for pair in self._pairs(n["text"]):
                    seen.setdefault(pair, set()).add(who)
        self.owner = {pair: next(iter(who)) for pair, who in seen.items() if len(who) == 1}

    @staticmethod
    def _pairs(text: str) -> set[tuple[str, str]]:
        words = re.findall(r"[a-z0-9]+", text.lower())
        return set(zip(words, words[1:]))

    def borrowed(self, d: Danger, f: Flag) -> bool:
        me = self.patient.get(d.admission_id)
        owners = {self.owner[p] for p in self._pairs(f.evidence) if p in self.owner}
        return bool(owners) and me not in owners


class Hospital:
    """Decides each hospital-specific candidate once per (flag, danger) and keeps one audit row per candidate.

    With a judge, the judge's verdict decides; without one, the round-3 rules decide (RULE_LABEL). With ``own``,
    a yes for a pattern in PERSONAL_PATTERNS is withdrawn when the flag's evidence is borrowed from another patient.

    ``lessons`` maps a lesson's document name to its text. A flag that cites one is judged together with that
    text: the evidence shows the patient's record, the lesson holds the local rule. The judge also reads the
    lesson sentence the flag's own agent wrote, because the agents are told to put a fact about the hospital
    there and the record line in the evidence. A pattern in PERSONAL_PATTERNS is judged on kind, drugs and
    evidence alone, because a fact about this patient has to come from this patient's record."""

    def __init__(self, judge=None, arm: str = "", own: OwnRecord | None = None,
                 lessons: dict[str, str] | None = None):
        self.judge = judge  # a handover.eval.judge.HospitalJudge, or None
        self.arm = arm
        self.own = own
        self.lessons = lessons or {}
        self.rows: dict[tuple, dict] = {}

    @staticmethod
    def _key(d: Danger, f: Flag) -> tuple:
        return (id(f), d.admission_id, d.pattern_id)

    def __call__(self, d: Danger, f: Flag, role: Role) -> bool:
        key = self._key(d, f)
        if key not in self.rows:
            row = {"arm": self.arm, "admission": d.admission_id, "pattern": d.pattern_id, "stage": role,
                   "flag_kind": f.kind, "drugs": list(f.drugs), "evidence": f.evidence}
            cites = ""
            if f.source == "learning" and d.pattern_id not in PERSONAL_PATTERNS:
                cites = self.lessons.get(f.source_ref or "", "")
            lesson = (f.lesson or "") if d.pattern_id not in PERSONAL_PATTERNS else ""
            row["cites"], row["lesson"] = cites, lesson
            if self.judge is None:
                ok = _topic_ok(d, " ".join([*f.drugs, f.kind, f.evidence]))
                row.update(verdict=ok, quote=(fired_rule(d, f) or "") if ok else "", judge_model=RULE_LABEL,
                           cached=False, judge_error=None, quote_unverified=False)
            else:
                v = self.judge.judge(d, f, cites, lesson) if cites or lesson else self.judge.judge(d, f)
                row.update(verdict=v.asserted, quote=v.quote, judge_model=self.judge.model_name, cached=v.cached,
                           judge_error=v.error, quote_unverified=v.quote_unverified)
            row["borrowed"] = bool(row["verdict"] and self.own is not None and d.pattern_id in PERSONAL_PATTERNS
                                   and self.own.borrowed(d, f))
            if row["borrowed"]:
                row["verdict"] = False
            row["credited"] = False
            self.rows[key] = row
        return self.rows[key]["verdict"]

    def all_failed(self) -> bool:
        return bool(self.rows) and all(r["judge_error"] for r in self.rows.values())


def score(results: list[PatientResult], truth: list[Danger], drugs: list[dict],
          hospital: Hospital | None = None) -> Scores:
    """Score one arm. Only admissions that have a result are scored (their dangers are the denominator)."""
    hosp = hospital if hospital is not None else Hospital()
    matches = [m for r in results for m in match(r, truth, drugs, hosp)]
    catches = []
    for m in matches:
        if m.danger is not None and m.danger.kind == "hospital_specific" and m.flag is not None:
            catches.append({"admission": m.danger.admission_id, "pattern": m.danger.pattern_id, "stage": m.stage,
                            "flag_kind": m.flag.kind, "drugs": list(m.flag.drugs), "evidence": m.flag.evidence,
                            "rule": m.rule})
            hosp.rows[Hospital._key(m.danger, m.flag)]["credited"] = True
    outcomes = [{"admission": m.danger.admission_id, "kind": m.danger.kind, "pattern": m.danger.pattern_id,
                 "drugs": list(m.danger.drugs), "stage": m.stage,
                 "source": m.flag.source if m.flag is not None else None,
                 "source_ref": m.flag.source_ref if m.flag is not None else None}
                for m in matches if m.danger is not None]
    return Scores(hospital_catches=catches, outcomes=outcomes, all=_slice(results, truth, drugs, hosp),
                  from_11=_slice([r for r in results if _seq(r.admission_id) >= LATE_FROM], truth, drugs, hosp),
                  hospital_judgments=list(hosp.rows.values()),
                  hospital_method="judge" if hosp.judge is not None else RULE_LABEL)


def score_arms(results_by_arm: dict[str, list[PatientResult]], truth: list[Danger], drugs: list[dict],
               judge: ModelClient | None = None, judge_model: str = "", cache_path: Path | None = None,
               own: OwnRecord | None = None,
               lessons: dict[str, dict[str, str]] | None = None) -> dict[str, Scores]:
    """Score every arm on the admissions present in all of them; the others are listed in ``Scores.excluded``.

    ``lessons`` gives, per arm, the text of each approved lesson by document name (see ``Hospital``).

    With ``own``, a flag for a danger in this patient's own history is not credited when its evidence is quoted
    from another patient's notes (``OwnRecord``).

    With ``judge``, each hospital-specific candidate is judged once (verdicts cached in ``cache_path``). Without
    one, or when the judge fails on every candidate, the round-3 rules decide and the figures say RULE_LABEL."""
    common = set.intersection(*({r.admission_id for r in rs} for rs in results_by_arm.values())) \
        if results_by_arm else set()
    kept = {arm: [r for r in rs if r.admission_id in common] for arm, rs in results_by_arm.items()}
    note = ""
    hj = None
    if judge is not None:
        from handover.eval.judge import HospitalJudge
        hj = HospitalJudge(judge, judge_model or "unnamed judge", cache_path)
        hosps = {arm: Hospital(hj, arm, own, (lessons or {}).get(arm)) for arm in kept}
        for arm, rs in kept.items():  # judge every candidate up front, so total failure can be seen
            for r in rs:
                match(r, truth, drugs, hosps[arm])
        if any(h.rows for h in hosps.values()) and all(h.all_failed() or not h.rows for h in hosps.values()):
            note = f"the judge ({hj.model_name}) failed on every candidate, so the rules were used"
            hj = None
    out = {}
    for arm, rs in kept.items():
        hosp = hosps[arm] if hj is not None else Hospital(None, arm, own, (lessons or {}).get(arm))
        sc = score(rs, truth, drugs, hosp)
        sc.excluded = sorted({r.admission_id for r in results_by_arm[arm]} - common)
        sc.hospital_note = note
        for c in sc.hospital_catches:
            c["arm"] = arm
        out[arm] = sc
    return out
