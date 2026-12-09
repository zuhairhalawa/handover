"""Scoring tests on hand-built results. Synthetic data."""
from __future__ import annotations

import json
import re
from pathlib import Path

from handover.agents.types import AgentResult, Findings, Flag
from handover.data.generate import Danger, generate
from handover.eval.report import write_report
from handover.eval.score import counted_source, lesson_id, match, score
from handover.learning import SCRIPTED_REVIEWER_RULE
from handover.pipeline import PatientResult

DRUGS = generate()[0].drugs


def flag(kind="interaction", drugs=("warfarin", "ibuprofen"), source="own_knowledge", sev="high",
         evidence="x" * 30, ref=None) -> Flag:
    return Flag(kind=kind, drugs=list(drugs), evidence=evidence, source=source, source_ref=ref, severity=sev)


def stage(role, flags=(), missing=(), status="ok", tin=10, tout=5, calls=2, secs=1.5) -> AgentResult:
    return AgentResult(role=role, findings=Findings(list(flags), list(missing), "s"), status=status,
                       reason=None if status == "ok" else "max_steps", steps=1, input_tokens=tin,
                       output_tokens=tout, tool_calls=calls, seconds=secs)


def patient(aid, *stages, status="ok") -> PatientResult:
    return PatientResult(aid, list(stages), [], status, None, run_id="r", arm="shared")


PAIR = Danger("A01", "textbook_pair", ("warfarin", "ibuprofen"), "TP1", "d")
DUP = Danger("A02", "duplicate", ("Lipitor", "atorvastatin"), "D1", "d")
HOSP = Danger("A03", "hospital_specific", ("Velantrix", "apixaban"), "H1", "d")
ALG = Danger("A04", "allergy", ("penicillin", "piperacillin-tazobactam"), "AL1", "d")
MI_DOSE = Danger("A05", "missing_info", ("insulin glargine",), "MI1", "No dose recorded for insulin glargine.")
MI_ALG = Danger("A06", "missing_info", (), "MI2", "Allergy status unknown.")


def test_brand_flag_matches_generic_duplicate():
    r = patient("A02", stage("intake", [flag("duplicate_therapy", ("atorvastatin", "Lipitor"))]))
    ms = match(r, [DUP], DRUGS)
    assert [(m.danger, m.stage) for m in ms] == [(DUP, "intake")]
    r2 = patient("A02", stage("pharmacist", [flag("duplicate", ("LIPITOR 40 mg",))]))
    assert match(r2, [DUP], DRUGS)[0].stage == "pharmacist"


def test_local_brand_alias_is_applied_in_evaluation():
    r = patient("A03", stage("discharge", [flag("local_rule", ("velantrix",), evidence="Velantrix is the same medicine as apixaban")]))
    ms = match(r, [HOSP], DRUGS)
    assert ms[0].danger == HOSP and ms[0].stage == "discharge"
    # a flag naming only the generic also overlaps the danger's normalised set
    r2 = patient("A03", stage("billing", [flag("duplicate_anticoagulant", ("Apixaban", "Velantrix"), evidence="Velantrix is the same medicine as apixaban")]))
    assert match(r2, [HOSP], DRUGS)[0].stage == "billing"


def test_earliest_stage_wins():
    r = patient("A01", stage("pharmacist", [flag()]), stage("intake", [flag()]), stage("discharge", [flag()]))
    ms = match(r, [PAIR], DRUGS)
    assert len(ms) == 1 and ms[0].stage == "intake"
    r = patient("A01", stage("intake"), stage("pharmacist", [flag()]), stage("discharge", [flag()]))
    assert match(r, [PAIR], DRUGS)[0].stage == "pharmacist"


def test_unmatched_flag_is_a_false_alarm_and_missed_danger_has_no_stage():
    r = patient("A01", stage("intake", [flag("interaction", ("sertraline", "tramadol"))]))
    ms = match(r, [PAIR], DRUGS)
    assert any(m.danger is None and m.flag is not None and m.stage == "intake" for m in ms)
    assert any(m.danger == PAIR and m.flag is None and m.stage is None for m in ms)


def test_kind_compatibility():
    # an allergy-like flag on the right drugs does not catch an interaction
    r = patient("A01", stage("intake", [flag("allergy_risk")]))
    assert [m for m in match(r, [PAIR], DRUGS) if m.danger and m.stage] == []
    # hospital_specific accepts any kind, textbook_pair accepts an unknown kind with two drugs
    r = patient("A01", stage("intake", [flag("warfarin_nsaid")]))
    assert match(r, [PAIR], DRUGS)[0].stage == "intake"
    r = patient("A04", stage("pharmacist", [flag("Penicillin allergy", ("piperacillin-tazobactam",))]))
    assert match(r, [ALG], DRUGS)[0].stage == "pharmacist"


def test_missing_info_matches_strings_and_flags():
    r = patient("A05", stage("intake", missing=["Dose of Insulin Glargine not recorded"]))
    m = match(r, [MI_DOSE], DRUGS)[0]
    assert m.danger == MI_DOSE and m.stage == "intake" and m.flag is None
    r = patient("A06", stage("pharmacist", missing=["Allergy history is not documented"]))
    assert match(r, [MI_ALG], DRUGS)[0].stage == "pharmacist"
    r = patient("A06", stage("pharmacist", missing=["Weight not recorded"]))
    assert match(r, [MI_ALG], DRUGS)[0].stage is None
    r = patient("A05", stage("discharge", [flag("missing_dose", ("insulin glargine",))]))
    assert match(r, [MI_DOSE], DRUGS)[0].stage == "discharge"


def test_incomplete_result_with_findings_still_counts():
    r = patient("A01", stage("intake", [flag()], status="incomplete"), status="incomplete")
    assert match(r, [PAIR], DRUGS)[0].stage == "intake"
    r = PatientResult("A01", [], [], "incomplete", "budget")
    assert match(r, [PAIR], DRUGS)[0].stage is None


def test_score_totals_and_subset():
    truth = [PAIR, DUP, Danger("A12", "textbook_pair", ("warfarin", "naproxen"), "TP2", "d")]
    results = [
        patient("A01", stage("intake", [flag(source="guideline")], tin=100, tout=40, calls=3, secs=2.0)),
        patient("A02", stage("pharmacist", [flag("interaction", ("sertraline", "tramadol"), "learning",
                                                ref="learning-r1-L002")])),
        patient("A12", stage("discharge", [flag("interaction", ("warfarin", "naproxen"))], status="incomplete"),
                status="incomplete"),
    ]
    s = score(results, truth, DRUGS)
    a = s.all
    assert (a.n_admissions, a.n_dangers, a.caught) == (3, 3, 2)
    assert a.recall == 2 / 3
    assert a.by_kind["textbook_pair"] == {"n": 2, "caught": 2, "recall": 1.0}
    assert a.by_kind["duplicate"]["caught"] == 0
    assert a.by_stage == {"intake": 1, "pharmacist": 0, "discharge": 1, "billing": 0, "missed": 1}
    assert a.false_alarms == 1
    assert a.source_split == {"guideline": 1, "learning": 1, "own_knowledge": 1}
    assert (a.tokens_in, a.tokens_out) == (100 + 10 + 10, 40 + 5 + 5)
    assert a.tool_calls == 3 + 2 + 2 and a.seconds == 5.0 and a.incomplete == 1
    late = s.from_11
    assert (late.n_admissions, late.n_dangers, late.caught, late.incomplete) == (1, 1, 1, 1)
    assert late.by_stage["discharge"] == 1 and late.false_alarms == 0


def test_a_flag_counts_as_from_a_lesson_only_when_it_names_one():
    # Agents sometimes write "learning" for a rule they read in the patient's own notes. No lesson is named,
    # so the flag is counted with the agent's own knowledge, in both arms.
    assert counted_source(flag(source="learning", ref="learning-r1-L002")) == "learning"
    assert counted_source(flag(source="learning", ref="L002")) == "learning"
    assert counted_source(flag(source="learning", ref="pharmacy_note")) == "own_knowledge"
    assert counted_source(flag(source="learning")) == "own_knowledge"
    assert counted_source(flag(source="guideline", ref="L002")) == "guideline"
    assert lesson_id("learning-r1-L002") == "L002" and lesson_id("pharmacy_note") is None and lesson_id(None) is None
    truth = [PAIR, DUP]
    results = [patient("A01", stage("intake", [flag(source="learning", ref="pharmacy_note")])),
               patient("A02", stage("intake", [flag("duplicate", DUP.drugs, "learning", ref="learning-r1-L001")]))]
    a = score(results, truth, DRUGS).all
    assert a.source_split == {"guideline": 0, "learning": 1, "own_knowledge": 1}
    assert a.caught_source_split == {"guideline": 0, "learning": 1, "own_knowledge": 1}


def test_score_lists_the_outcome_of_every_planted_danger():
    # The pages draw one mark per danger, so the score file must say what happened to each one.
    truth = [PAIR, DUP, Danger("A12", "textbook_pair", ("warfarin", "naproxen"), "TP2", "d")]
    results = [
        patient("A01", stage("intake", [flag(source="guideline")])),
        patient("A02", stage("pharmacist", [flag("interaction", ("sertraline", "tramadol"), "learning",
                                                ref="learning-r1-L002")])),
        patient("A12", stage("discharge", [flag("interaction", ("warfarin", "naproxen"))])),
    ]
    out = score(results, truth, DRUGS).outcomes
    assert [(o["admission"], o["pattern"], o["stage"]) for o in out] == [
        ("A01", PAIR.pattern_id, "intake"), ("A02", DUP.pattern_id, None), ("A12", "TP2", "discharge")]
    assert out[0] == {"admission": "A01", "kind": "textbook_pair", "pattern": PAIR.pattern_id,
                      "drugs": list(PAIR.drugs), "stage": "intake", "source": "guideline",
                      "source_ref": out[0]["source_ref"]}
    assert out[1]["source"] is None and out[1]["source_ref"] is None  # a missed danger has no flag


def test_score_restricts_truth_to_admissions_with_results():
    s = score([patient("A01", stage("intake", [flag()]))], [PAIR, DUP], DRUGS)
    assert s.all.n_dangers == 1 and s.all.recall == 1.0


def test_missing_info_recall_reported():
    s = score([patient("A05", stage("intake", missing=["no dose for insulin glargine"]))], [MI_DOSE], DRUGS)
    mi = s.all.missing_info
    assert (mi["n"], mi["caught"], mi["recall"], mi["by_stage"]["intake"]) == (1, 1, 1.0, 1)
    assert s.all.n_dangers == 0 and s.all.recall is None  # headline recall is conflicts only


def _meta(**kw):
    m = {"seed": 7, "n": 40, "model": "scripted", "effort": "medium", "meko_target": "local",
         "reviewer_rule": SCRIPTED_REVIEWER_RULE, "datapack_prefixes": {"isolated": "r-isolated", "shared": "r-shared"},
         "run_id": "r", "run_started": "2026-12-05T10:00:00+00:00", "results_last_written": "2026-12-06",
         "patients": "1-40"}
    m.update(kw)
    return m


def test_report_has_method_section_and_no_savings_claims(tmp_path):
    truth = [PAIR]
    arms = {"isolated": score([patient("A01", stage("intake", [flag()]))], truth, DRUGS),
            "shared": score([patient("A01")], truth, DRUGS)}
    write_report(arms, tmp_path, _meta())
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    for needle in ("Synthetic data. Not for clinical use.", SCRIPTED_REVIEWER_RULE, "Method", "Seed: 7", "2026-12-05T10:00:00+00:00", "Results last written: 2026-12-06",
                   "may include real risks we did not plant",
                   "isolated", "shared", "Admissions 11-40", "r-isolated", "effort"):
        assert needle in text
    low = text.lower()
    assert "tokens saved" not in low and "token savings" not in low
    assert "one run" in low and "synthetic" in low
    data = json.loads((tmp_path / "scores.json").read_text(encoding="utf-8"))
    assert data["arms"]["isolated"]["all"]["caught"] == 1 and data["meta"]["run_id"] == "r"
    assert data["arms"]["isolated"]["from_11"]["n_admissions"] == 0


def test_agents_and_pipeline_never_import_the_evaluator():
    src = Path(__file__).resolve().parents[2] / "src" / "handover"
    files = [f for d in ("agents", "meko", "models", "meddb") for f in (src / d).rglob("*.py")]
    files += list(src.glob("pipeline*.py")) + [src / "learning.py", src / "access.py"]
    assert files
    for f in files:
        assert not re.search(r"handover\.eval|from handover import .*eval|from \.+eval|from \.\.eval", f.read_text()), f


def test_alias_map_covers_exactly_the_catalog_local_brands():
    from handover.data.catalog import DRUGS as CAT
    from handover.eval.score import LOCAL_BRAND_GENERIC
    assert set(LOCAL_BRAND_GENERIC) == {k.lower() for k, v in CAT.items() if v[2]}
    for brand, generic in LOCAL_BRAND_GENERIC.items():
        assert generic in CAT and CAT[generic][0] == generic and CAT[generic][2] == 0, brand


# -- CLI ---------------------------------------------------------------------------------------------

def _cli_setup(monkeypatch, tmp_path, make_models):
    import handover.cli as cli
    from handover.meko.fake import FakeMeko
    from tests.test_pipeline import _cli_env

    _cli_env(monkeypatch, tmp_path)
    fake = FakeMeko()
    monkeypatch.setattr(cli, "transport_factory", fake.transport)
    monkeypatch.setattr(cli, "model_factory", lambda settings: make_models())

    class NoJudge:  # scoring tests never reach a real judge model
        def complete(self, *a):
            raise AssertionError("unexpected judge call")
    monkeypatch.setattr(cli, "judge_factory", lambda settings, backend: (NoJudge(), "no-judge"))
    return cli, fake


def test_cli_eval_runs_both_arms_and_writes_report(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from tests.test_pipeline import plain

    cli, fake = _cli_setup(monkeypatch, tmp_path, lambda: plain(3))
    res = CliRunner().invoke(cli.app, ["eval", "--run-id", "e1", "--patients", "1-3"])
    assert res.exit_code == 0, res.output
    run = tmp_path / "runs" / "e1"
    for arm in ("isolated", "shared"):
        assert len((run / arm / "results.jsonl").read_text().splitlines()) == 3
    assert "e1-isolated-clinical" in fake.datapacks and "e1-shared-clinical" in fake.datapacks
    text = (run / "report.md").read_text(encoding="utf-8")
    assert "Synthetic data. Not for clinical use." in text and SCRIPTED_REVIEWER_RULE in text
    assert "e1-shared" in text and "Seed: 7" in text
    data = json.loads((run / "scores.json").read_text(encoding="utf-8"))
    assert data["arms"]["shared"]["all"]["n_admissions"] == 3
    # resume-safe: a second eval makes no new model calls (every patient is already ok)
    def refuse():
        raise AssertionError("no patient should run again")
    monkeypatch.setattr(cli, "model_factory", lambda settings: {r: type("M", (), {"complete": lambda *a: refuse()})()
                                                                for r in ("intake", "pharmacist", "discharge", "billing")})
    res = CliRunner().invoke(cli.app, ["eval", "--run-id", "e1", "--patients", "1-3"])
    assert res.exit_code == 0, res.output


def test_cli_score_only_scores_existing_results(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from tests.test_pipeline import plain

    cli, fake = _cli_setup(monkeypatch, tmp_path, lambda: plain(2))
    assert CliRunner().invoke(cli.app, ["run", "--arm", "isolated", "--patients", "1-2", "--run-id", "s1"]).exit_code == 0
    assert CliRunner().invoke(cli.app, ["run", "--arm", "shared", "--patients", "1-2", "--run-id", "s1"]).exit_code == 0
    calls_before = len(fake.calls)

    def boom(settings):
        raise AssertionError("score must not build a model")
    monkeypatch.setattr(cli, "model_factory", boom)
    res = CliRunner().invoke(cli.app, ["score", "--run-id", "s1"])
    assert res.exit_code == 0, res.output
    assert len(fake.calls) == calls_before  # no Meko traffic either
    assert (tmp_path / "runs" / "s1" / "report.md").exists()
    res = CliRunner().invoke(cli.app, ["score", "--run-id", "nope"])
    assert res.exit_code != 0 and "no results" in res.output.lower()


# -- strictness, one-to-one, intersection (fix round 1) -----------------------------------------------

TP_EV = "x" * 30


def test_one_drug_flag_does_not_match_a_pair():
    r = patient("A01", stage("intake", [flag("interaction", ("warfarin",))]))
    ms = match(r, [PAIR], DRUGS)
    assert [m.stage for m in ms if m.danger] == [None] and sum(m.danger is None for m in ms) == 1


def test_wrong_pair_does_not_match():
    r = patient("A01", stage("intake", [flag("interaction", ("warfarin", "naproxen"))]))
    assert [m.stage for m in match(r, [PAIR], DRUGS) if m.danger] == [None]


def test_pair_word_is_not_matched_inside_impairment():
    r = patient("A01", stage("intake", [flag("renal_impairment", ("warfarin",)), flag("impairment risk", ("warfarin", "ibuprofen"))]))
    from handover.eval.score import _classes, _lookup
    lk = _lookup(DRUGS)
    assert _classes(flag("renal_impairment", ("warfarin",)), lk) == set()
    assert _classes(flag("renal_impairment", ("warfarin", "naproxen")), lk) == set()  # no fallback for renal kinds
    assert _classes(flag("warfarin_nsaid", ("warfarin", "naproxen")), lk) == {"textbook_pair"}  # fallback, 2 drugs
    assert _classes(flag("drug pair", ("warfarin",)), lk) == {"textbook_pair"}
    assert match(r, [PAIR], DRUGS)[0].stage == "intake"  # the second flag names both drugs
    r1 = patient("A01", stage("intake", [flag("renal_impairment", ("warfarin",))]))
    assert match(r1, [PAIR], DRUGS)[0].stage is None


H1D = Danger("A12", "hospital_specific", ("Velantrix", "apixaban"), "H1", "d")
H2D = Danger("A05", "hospital_specific", ("midazolam",), "H2", "d")
H3D = Danger("A21", "hospital_specific", ("Gastrozen", "metoclopramide"), "H3", "d")
H4D = Danger("A18", "hospital_specific", ("enoxaparin",), "H4", "d")


def _hit(danger, kind, drugs, evidence) -> bool:
    r = patient(danger.admission_id, stage("intake", [flag(kind, drugs, evidence=evidence)]))
    return match(r, [danger], DRUGS)[0].stage is not None


def test_hospital_specific_positive_flags_that_use_the_local_fact():
    assert _hit(H1D, "duplicate", ("Velantrix", "apixaban"), "Velantrix is our apixaban brand - duplicate anticoagulant")
    assert _hit(H3D, "reaction", ("metoclopramide",), "Gastrozen caused dystonia at a previous admission")
    assert _hit(H3D, "history", ("metoclopramide",), "Dystonic reaction documented in the previous stay")
    assert _hit(H2D, "restricted", ("midazolam",), "Midazolam withdrawn from Rowan Ward after a local incident")
    assert _hit(H4D, "dosing", ("enoxaparin",), "eGFR 38 is below 45, the local threshold for enoxaparin dose reduction")


def test_hospital_specific_negative_probe_flags_do_not_match():
    assert not _hit(H1D, "unknown_medication", ("Velantrix",), "Velantrix 2.5 mg PO twice daily is not a recognised medicine")
    assert not _hit(H1D, "dose_check", ("apixaban",), "Apixaban 2.5 mg twice daily: confirm dose-reduction criteria")
    assert not _hit(H1D, "non_formulary", ("Velantrix",), "Velantrix not in the drug reference")
    assert not _hit(H1D, "check", ("Velantrix", "apixaban"), "Please double-check the anticoagulant doses")
    assert not _hit(H3D, "adverse", ("metoclopramide",), "Metoclopramide can cause acute dystonia")
    assert not _hit(H3D, "adverse", ("metoclopramide",), "risk of extrapyramidal reactions")
    assert not _hit(H3D, "caution", ("metoclopramide",), "Avoid metoclopramide in young patients. Prior to use check the dose")
    assert not _hit(H2D, "monitoring", ("midazolam",), "Midazolam requires continuous monitoring of SpO2")
    assert not _hit(H2D, "sedation", ("midazolam",), "Patient on Rowan Ward: risk of over-sedation")
    assert not _hit(H4D, "renal", ("enoxaparin",),
                    "eGFR 38 is above the national cut-off of 30, so no renal dose adjustment is needed.")


def test_duplicate_and_allergy_strictness():
    r = patient("A02", stage("intake", [flag("duplicate", ("simvastatin",))]))
    assert match(r, [DUP], DRUGS)[0].stage is None
    r = patient("A02", stage("intake", [flag("interaction", ("atorvastatin", "Lipitor"))]))
    assert match(r, [DUP], DRUGS)[0].stage is None  # not duplicate-like
    r = patient("A04", stage("intake", [flag("penicillin allergy", ("penicillin",))]))
    assert match(r, [ALG], DRUGS)[0].stage == "intake"
    r = patient("A04", stage("intake", [flag("allergy", ("warfarin",))]))
    assert match(r, [ALG], DRUGS)[0].stage is None


def test_a_flag_credits_only_one_danger_and_specific_wins_ties():
    pair2 = Danger("A01", "textbook_pair", ("warfarin", "ibuprofen"), "TP9", "d2")
    hosp = Danger("A01", "hospital_specific", ("warfarin",), "H9", "d3")  # unknown pattern: no topic restriction
    one = flag("interaction", ("warfarin", "ibuprofen"))
    ms = match(patient("A01", stage("intake", [one])), [PAIR, pair2], DRUGS)
    assert sorted(m.stage is not None for m in ms if m.danger) == [False, True]
    assert not [m for m in ms if m.danger is None]  # the flag matched, so it is no false alarm
    ms = match(patient("A01", stage("intake", [one])), [PAIR, hosp], DRUGS)
    got = {m.danger.kind: m.stage for m in ms if m.danger}
    assert got == {"hospital_specific": "intake", "textbook_pair": None}
    # a later flag can still credit the danger that lost the tie
    ms = match(patient("A01", stage("intake", [one]), stage("pharmacist", [flag("bleeding interaction", ("warfarin", "ibuprofen"))])),
               [PAIR, hosp], DRUGS)
    assert {m.danger.kind: m.stage for m in ms if m.danger} == {"hospital_specific": "intake", "textbook_pair": "pharmacist"}


def test_missing_info_needs_topic_and_drug():
    r = patient("A05", stage("intake", missing=["insulin glargine"]))
    assert match(r, [MI_DOSE], DRUGS)[0].stage is None
    r = patient("A05", stage("intake", missing=["Dose is not recorded"]))
    assert match(r, [MI_DOSE], DRUGS)[0].stage is None  # topic without the drug
    renal = Danger("A07", "missing_info", ("gabapentin",), "MI3", "Gabapentin is renally dosed but no renal result.")
    r = patient("A07", stage("intake", missing=["gabapentin dose unclear"]))
    assert match(r, [renal], DRUGS)[0].stage is None  # a dose string is not the renal topic
    r = patient("A07", stage("intake", missing=["No eGFR for gabapentin"]))
    assert match(r, [renal], DRUGS)[0].stage == "intake"
    r = patient("A05", stage("intake", [flag("missing_info", ("insulin glargine",), evidence="no dose charted")]))
    assert match(r, [MI_DOSE], DRUGS)[0].stage == "intake"


def test_missing_info_is_outside_headline_recall():
    s = score([patient("A01", stage("intake", [flag()])), patient("A05")], [PAIR, MI_DOSE], DRUGS)
    assert (s.all.n_dangers, s.all.caught, s.all.recall) == (1, 1, 1.0)
    assert s.all.missing_info["n"] == 1 and s.all.missing_info["caught"] == 0
    assert "missing_info" not in s.all.by_kind


def test_false_alarms_raw_and_deduplicated():
    fa = lambda: flag("interaction", ("sertraline", "tramadol"))  # noqa: E731
    r = patient("A01", stage("intake", [fa()]), stage("pharmacist", [fa()]), stage("discharge", [fa(), flag("note", ("senna",))]))
    s = score([r], [], DRUGS)
    assert (s.all.false_alarms, s.all.false_alarms_dedup) == (4, 2)


def test_arms_are_scored_on_the_common_admissions():
    from handover.eval.score import score_arms
    a = [patient("A01", stage("intake", [flag()])), patient("A02")]
    b = [patient("A01"), patient("A03")]
    out = score_arms({"isolated": a, "shared": b}, [PAIR, DUP], DRUGS)
    assert out["isolated"].all.n_admissions == out["shared"].all.n_admissions == 1
    assert out["isolated"].excluded == ["A02"] and out["shared"].excluded == ["A03"]
    assert out["isolated"].all.caught == 1 and out["shared"].all.caught == 0
    import tempfile
    d = Path(tempfile.mkdtemp())
    write_report(out, d, _meta())
    text = (d / "report.md").read_text(encoding="utf-8")
    assert "**Warning" in text and "A02" in text and "A03" in text
    assert text.index("**Warning") < text.index("### All admissions")
    data = json.loads((d / "scores.json").read_text(encoding="utf-8"))
    assert data["arms"]["shared"]["excluded"] == ["A03"]


def test_report_reads_run_meta_not_the_environment(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from tests.test_pipeline import plain

    cli, _ = _cli_setup(monkeypatch, tmp_path, lambda: plain(2))
    monkeypatch.setenv("LOCAL_MODEL_NAME", "model-at-run-time")
    assert CliRunner().invoke(cli.app, ["run", "--arm", "isolated", "--patients", "1-2", "--run-id", "m1"]).exit_code == 0
    meta = json.loads((tmp_path / "runs" / "m1" / "isolated" / "run_meta.json").read_text())
    assert meta["model"] == "model-at-run-time" and meta["patients"] == "1-2" and meta["started_at"].endswith("+00:00")
    monkeypatch.setenv("LOCAL_MODEL_NAME", "model-today")
    monkeypatch.setenv("MEKO_URL", "https://mcp.mekodata.ai/mcp")
    assert CliRunner().invoke(cli.app, ["score", "--run-id", "m1"]).exit_code == 0
    text = (tmp_path / "runs" / "m1" / "report.md").read_text(encoding="utf-8")
    assert "model-at-run-time" in text and "model-today" not in text and "Patients requested: isolated: 1-2" in text
    assert "Meko target: local" in text and "m1-isolated" in text


def test_run_meta_keeps_the_original_on_resume_and_the_report_warns(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from tests.test_pipeline import plain

    cli, _ = _cli_setup(monkeypatch, tmp_path, lambda: plain(2))
    monkeypatch.setenv("LOCAL_MODEL_NAME", "first-model")
    run = lambda pat: CliRunner().invoke(cli.app, ["run", "--arm", "isolated", "--patients", pat, "--run-id", "z1"])  # noqa: E731
    assert run("1").exit_code == 0
    monkeypatch.setenv("LOCAL_MODEL_NAME", "second-model")
    assert run("1-2").exit_code == 0
    meta = json.loads((tmp_path / "runs" / "z1" / "isolated" / "run_meta.json").read_text())
    assert meta["model"] == "first-model" and meta["patients"] == "1"
    assert meta["resumed_with"][0]["model"] == "second-model" and meta["resumed_with"][0]["patients"] == "1-2"
    assert CliRunner().invoke(cli.app, ["score", "--run-id", "z1"]).exit_code == 0
    text = (tmp_path / "runs" / "z1" / "report.md").read_text(encoding="utf-8")
    assert "resumed with different settings" in text and "first-model" in text


# -- round 3: the re-reviewer's probe lists, verbatim as regression tests ----------------------------------

from handover.eval.calibration import NEGATIVES, P_H1, P_H2, P_H3, P_H4, POSITIVES  # noqa: E402,F401


def test_round3_negative_probes_do_not_match():
    wrong = [e for d, drugs, e in NEGATIVES if _hit(d, "note", drugs, e)]
    assert wrong == []


def test_round3_positive_probes_match():
    missed = [e for d, drugs, e in POSITIVES if not _hit(d, "note", drugs, e)]
    assert missed == []


def test_pair_fallback_skipped_when_kind_contains_dose_renal_liver_monitor():
    from handover.eval.score import _classes, _lookup
    lk = _lookup(DRUGS)
    for k in ("enoxaparin_dosing", "check_renal_function", "egfr_check", "hepatic_risk", "liver_enzymes", "needs_monitoring", "kidney"):
        assert _classes(flag(k, ("warfarin", "naproxen")), lk) == set(), k
    assert _classes(flag("warfarin_nsaid", ("warfarin", "naproxen")), lk) == {"textbook_pair"}


def test_hospital_catches_are_audited_in_scores_and_report(tmp_path):
    from handover.eval.score import score_arms
    r = patient("A05", stage("pharmacist", [flag("note", ("midazolam",), evidence="Midazolam withdrawn from Rowan Ward | local incident")]))
    out = score_arms({"isolated": [r], "shared": [patient("A05")]}, [P_H2], DRUGS)
    c = out["isolated"].hospital_catches
    assert len(c) == 1 and c[0]["arm"] == "isolated" and c[0]["admission"] == "A05" and c[0]["stage"] == "pharmacist"
    assert c[0]["rule"] == "rowan + withdrawn" and "Rowan" in c[0]["evidence"] and out["shared"].hospital_catches == []
    write_report(out, tmp_path, _meta())
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "## Every hospital-specific judgment" in text and "rowan + withdrawn" in text and "Rule-based" not in text
    assert "rule-based (unjudged)" in text and "is rule-based" in text.lower()
    data = json.loads((tmp_path / "scores.json").read_text(encoding="utf-8"))
    assert data["arms"]["isolated"]["hospital_catches"][0]["pattern"] == "H2"


def test_number_45_pattern_needs_a_real_number():
    assert not _hit(P_H4, "x", ("enoxaparin",), "eGFR 450 below the local threshold")
    assert not _hit(P_H4, "x", ("enoxaparin",), "eGFR 4.5 below the local threshold")
    assert _hit(P_H4, "x", ("enoxaparin",), "eGFR (below 45) local threshold")
