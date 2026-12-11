"""The replay site, built from a bundle of a small scripted run. Synthetic data."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from handover import pipeline as P
from handover.agents.types import Flag
from handover.cli import app
from handover.data.generate import generate
from handover.eval.report import write_report
from handover.eval.score import score_arms
from handover.export import export_bundle
from handover.models.scripted import ScriptedModel
from handover.site.build import build_site
from handover.site.data import SiteError, _source, build_data, build_traces, repeat_summary
from tests.test_pipeline import flag, plain, submit, turn, world  # noqa: F401

SAME = "Pharmacy notice: Velantrix and apixaban are the same medicine, and both are charted."
ADMISSIONS = ["A03", "A12"]  # both carry the planted own-brand duplicate (H1)


def dup(**kw) -> dict:
    return flag(**{"kind": "duplicate", "drugs": ["Velantrix", "apixaban"], "evidence": SAME, **kw})


def search(store: str):
    return turn(("search_context", {"datapack": store, "query": "Velantrix"}))


@pytest.fixture
def bundle(world, tmp_path):  # noqa: F811
    """Two admissions, both runs. With shared lessons the intake agent on A12 cites the lesson from A03, and the
    pharmacist proposes the same lesson again, which the reviewer turns down. Without them nobody flags A12."""
    shared = plain(2)
    shared["pharmacist"] = ScriptedModel([submit(dup(lesson="Velantrix is this hospital's brand of apixaban.")),
                                          submit(dup(kind="interaction", lesson="Velantrix and apixaban are one medicine."))])
    shared["intake"] = ScriptedModel([submit(), search("shared_learnings"),
                                      submit(dup(source="learning", source_ref="learning-r1-L001"))])
    env = world.env("shared", models=shared)
    assert [r.status for r in P.run_arm(env, ADMISSIONS)] == ["ok", "ok"]
    alone = plain(2)
    alone["pharmacist"] = ScriptedModel([submit(dup()), submit()])
    alone["intake"] = ScriptedModel([submit(), search("shared_learnings"), submit()])
    other = world.env("isolated", models=alone)
    assert [r.status for r in P.run_arm(other, ADMISSIONS)] == ["ok", "ok"]
    run_dir = env.out_dir.parent
    dataset, truth = generate()
    results = {arm: list(P.latest_results(run_dir / arm / "results.jsonl").values()) for arm in ("shared", "isolated")}
    write_report(score_arms(results, truth, dataset.drugs), run_dir,
                 {"run_id": "r1", "seed": 7, "model": "scripted", "meko_target": "local"})
    return json.loads(export_bundle(run_dir, tmp_path / "out").read_text())


def test_data_follows_the_lesson_from_one_admission_to_the_next(bundle):
    data = build_data(bundle)
    assert [p["n"] for p in data["patients"]] == [3, 12] and data["meta"]["n_admissions"] == 2
    assert data["meta"]["scripted"] and data["meta"]["reviewers"] == ["scripted reviewer v2"]
    assert data["lessons"]["L001"]["rule"] == "Velantrix is this hospital's brand of apixaban."
    again = data["lessons"]["L002"]
    assert (again["status"], again["from"], again["reason"]) == ("rejected", 12, "Lesson L001 already covers these medicines.")
    assert data["lessons"]["L001"]["status"] == "approved" and "names a medicine" in data["meta"]["reviewer_plain"]
    marks = {m["n"]: (m["with"], m["without"]) for m in data["story"]["marks"]}
    assert marks == {3: ("pharmacist", "pharmacist"), 12: ("intake", None)}
    (arc,) = data["story"]["arcs"]
    assert (arc["from"], arc["to"], arc["lesson"], arc["role"], arc["gain"]) == (3, 12, "L001", "intake", True)
    assert not arc["noted"] and not arc["same_patient"] and data["story"]["featured"] == 12
    # the run without shared lessons asked for the closed store once, and was refused by the guard
    assert data["access"]["recorded"]["switched_off"]["intake"] == 1
    assert data["access"]["sql"]["refused"] and data["access"]["sql"]["rows"] >= 1
    assert "notes" not in [t for t, roles in data["access"]["tables"].items() if "billing" in roles]


def test_trace_shows_the_search_the_flag_and_the_run_without(bundle):
    data = build_data(bundle)
    (trace,) = build_traces(bundle, data).values()
    assert trace["n"] == 12 and trace["origin"]["n"] == 3 and trace["origin"]["by"] == "pharmacist"
    assert trace["approval"]["reviewer"] == "scripted reviewer v2" and trace["approval"]["seq"]
    found, done = trace["steps"]
    assert found["tool"] == "search_context" and found["store"] == "shared_learnings" and found["lit"]
    assert [h["lesson"] for h in found["hits"]] == ["L001"] and trace["approval"]["doc"] == "learning-r1-L001"
    assert done["tool"] == "submit_findings" and done["say"] == "Submits 1 flag."
    assert trace["flag"]["evidence"] == SAME and trace["flag"]["verdict"]["yes"] and trace["flag"]["later"] == ["pharmacist"]
    assert trace["without"]["stage"] is None and trace["without"]["flags"] == [] and trace["gain"]
    assert trace["events"][0] < trace["events"][1] and trace["scale"] is None


def test_site_is_seven_pages_and_their_data_with_no_missing_file(bundle, tmp_path):
    out = build_site(bundle, tmp_path / "site")
    pages = sorted(p.name for p in out.glob("*.html"))
    assert pages == ["access.html", "cloud.html", "index.html", "results.html", "review.html", "ward.html", "why.html"]
    assert all('href="cloud.html"' in (out / p).read_text() for p in pages)  # every bar links to the Meko Cloud page
    for name in ("data.js", "traces.js"):
        text = (out / name).read_text()
        assert "Synthetic data. Not for clinical use." in text.splitlines()[0]
        json.loads(text[text.index("= ") + 2:].rstrip().rstrip(";"))
    for page in pages:
        html = (out / page).read_text()
        for ref in re.findall(r'(?:src|href)="([^"#?:]+)(?:[?#][^"]*)?"', html) + re.findall(r'url\("([^"]+)"\)', html):
            assert (out / ref).exists(), f"{page} points at {ref}, which is not in the site"


def test_a_run_without_scores_or_with_changed_scores_is_refused(bundle):
    with pytest.raises(SiteError, match="no scores"):
        build_data({**bundle, "scores": None})
    wrong = json.loads(json.dumps(bundle))
    wrong["scores"]["arms"]["shared"]["hospital_judgments"] = []
    with pytest.raises(SiteError, match="no recorded verdict"):
        build_data(wrong)
    wrong = json.loads(json.dumps(bundle))
    wrong["scores"]["arms"]["shared"]["all"]["by_stage"]["intake"] += 1
    with pytest.raises(SiteError, match="differs from the scores"):
        build_data(wrong)
    with pytest.raises(SiteError, match="needs both runs"):
        build_data({**bundle, "patients": {"shared": bundle["patients"]["shared"]}})


def test_site_command_builds_from_a_bundle_file(bundle, tmp_path):
    path = tmp_path / "b.json"
    path.write_text(json.dumps(bundle))
    result = CliRunner().invoke(app, ["site", "--bundle", str(path), "--out", str(tmp_path / "s")])
    assert result.exit_code == 0 and (tmp_path / "s" / "index.html").exists()
    assert CliRunner().invoke(app, ["site"]).exit_code != 0


def test_bundle_records_every_guard_refusal(bundle):
    assert bundle["access"]["denied"]["shared"] == []
    assert bundle["access"]["denied"]["isolated"] == [{"role": "intake", "action": "read", "datapack": "shared_learnings"}]
    assert bundle["access"]["demo"] is None


def test_reasons_for_turning_a_proposal_down_read_as_sentences():
    from handover.site.copy import why_not
    assert why_not("approved learning L004 already names these drugs") == "Lesson L004 already covers these medicines."
    assert why_not("comes from a guideline the library already holds") == "It repeats a guideline the library already holds."
    assert why_not("quotes fewer than 20 characters of evidence") == "It quotes too little of the record."
    assert why_not("names no drug") == "It names no medicine."
    assert why_not("something new") == "Something new." and why_not("") == ""


def test_a_flag_is_shown_as_from_a_lesson_only_when_that_lesson_was_shared():
    # An agent may write "learning" for a rule it read in the patient's own notes, or name a lesson this run
    # never shared. The pages must not draw either as a lesson carried forward.
    def mk(source, ref):
        return Flag.from_dict(flag(source=source, source_ref=ref))
    assert _source(mk("learning", "learning-r1-L001"), {"L001"}) == ("learning", "L001", None)
    assert _source(mk("learning", "pharmacy_note"), {"L001"}) == ("own_knowledge", None, "pharmacy_note")
    assert _source(mk("learning", "learning-r1-L009"), {"L001"}) == ("own_knowledge", None, "learning-r1-L009")
    assert _source(mk("learning", "learning-r1-L001"), set()) == ("own_knowledge", None, "learning-r1-L001")
    assert _source(mk("guideline", "brand-generic-duplication"), {"L001"}) == ("guideline", None, None)


def _repeat(bundle, run_id="r2"):
    """The scores of another run of the same comparison, in which the run without lessons caught A12 as well."""
    again = json.loads(json.dumps(bundle["scores"]))
    again["meta"]["run_id"] = run_id
    for o in again["arms"]["isolated"]["outcomes"]:
        if o["admission"] == "A12" and o["pattern"] == "H1":
            o.update(stage="intake", source="own_knowledge", source_ref=None)
    return again


def test_a_repeat_of_the_comparison_is_summarised_from_its_scores_alone(bundle):
    first = repeat_summary(bundle["scores"])
    assert first["gained"] == [12] and first["cited"] == [12] and first["lost"] == []
    assert first["shared"]["local"] == [2, 2] and first["isolated"]["local"] == [1, 2]
    assert build_data(bundle)["repeats"] == []
    [r] = build_data(bundle, [_repeat(bundle)])["repeats"]
    assert r["run"] == "r2" and r["gained"] == [] and r["cited"] == [12] and "dangers" not in r
    assert r["shared"]["caught"] == r["isolated"]["caught"] == first["shared"]["caught"]
    # Counts and admission numbers only: no flag text and nothing from a record.
    assert SAME not in json.dumps(r) and "evidence" not in json.dumps(r)


def test_a_repeat_must_be_another_run_on_the_same_planted_dangers(bundle):
    with pytest.raises(SiteError, match="not a repeat"):
        build_data(bundle, [_repeat(bundle, run_id=bundle["scores"]["meta"]["run_id"])])
    other = _repeat(bundle)
    for arm in ("shared", "isolated"):
        other["arms"][arm]["outcomes"] = other["arms"][arm]["outcomes"][:-1]
    with pytest.raises(SiteError, match="same planted dangers"):
        build_data(bundle, [other])


def test_site_command_lists_a_repeat_given_by_its_scores_file(bundle, tmp_path):
    path, scores = tmp_path / "b.json", tmp_path / "scores.json"
    path.write_text(json.dumps(bundle))
    scores.write_text(json.dumps(_repeat(bundle)))
    result = CliRunner().invoke(app, ["site", "--bundle", str(path), "--out", str(tmp_path / "s"), "--also", str(scores)])
    assert result.exit_code == 0, result.output
    assert '"repeats":[{"run":"r2"' in (tmp_path / "s" / "data.js").read_text()
    missing = CliRunner().invoke(app, ["site", "--bundle", str(path), "--out", str(tmp_path / "s"), "--also", str(tmp_path / "no.json")])
    assert missing.exit_code != 0 and "cannot read the scores" in missing.output



def test_cloud_runs_reach_the_meko_cloud_page_in_the_order_given(bundle, tmp_path):
    out = build_site(bundle, tmp_path / "plain")
    text = (out / "data.js").read_text()
    assert json.loads(text[text.index("= ") + 2:].rstrip().rstrip(";"))["cloud"] == []  # the page says none was given
    runs = [{"run": "c1", "admissions": ["A01"], "lessons": []}, {"run": "c2", "admissions": ["A01"], "lessons": []}]
    out = build_site(bundle, tmp_path / "cloud", cloud=runs)
    text = (out / "data.js").read_text()
    assert [c["run"] for c in json.loads(text[text.index("= ") + 2:].rstrip().rstrip(";"))["cloud"]] == ["c1", "c2"]


def test_site_command_takes_cloud_runs_by_their_file(bundle, tmp_path):
    path = tmp_path / "b.json"
    path.write_text(json.dumps(bundle))
    one = tmp_path / "cloud.json"
    one.write_text(json.dumps({"run": "c1", "admissions": ["A01"], "lessons": []}))
    result = CliRunner().invoke(app, ["site", "--bundle", str(path), "--cloud", str(one), "--out", str(tmp_path / "s")])
    assert result.exit_code == 0, result.output
    assert '"run": "c1"' in (tmp_path / "s" / "data.js").read_text() or '"run":"c1"' in (tmp_path / "s" / "data.js").read_text()
    missing = CliRunner().invoke(app, ["site", "--bundle", str(path), "--cloud", str(tmp_path / "none.json"), "--out", str(tmp_path / "s2")])
    assert missing.exit_code != 0 and "Cloud run" in missing.output


def test_the_recorded_cloud_runs_hold_no_ids_and_no_personal_fields():
    from handover.export import PERSONAL
    from pathlib import Path

    from handover.showcase import _IDISH, _UUID

    files = sorted((Path(__file__).resolve().parents[2] / "recorded").glob("*/cloud.json"))  # the repository's own
    assert files, "the Meko Cloud page reads recorded/<run>/cloud.json"
    for f in files:
        text = f.read_text()
        assert not _UUID.search(text) and not _IDISH.search(text), f
        assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text) and "@" not in text, f
        assert not any(f'"{k}"' in text for k in PERSONAL), f
        data = json.loads(text)
        assert data["notice"] == "Synthetic data. Not for clinical use." and data["run"] == f.parent.name


def _reading():
    use = lambda run, arm, adm: {"run": run, "arm": arm, "admission": adm, "stage": "pharmacist"}
    flag = lambda i, judge, reader, uses: {"id": i, "pattern": "H4", "fact": "f", "kind": "k", "drugs": ["d"], "evidence": "e",
                                           "lesson": "", "cites": "", "judge": judge, "reader": reader, "uses": uses}
    return {"read_on": "2026-12-11", "flags": [
        flag(1, True, True, [use("r1", "shared", "A18")]),
        flag(2, True, False, [use("r1", "isolated", "A18")]),                      # the only yes for this danger
        flag(3, False, True, [use("r1", "shared", "A18"), use("r2", "shared", "A18")]),  # r1: caught anyway; r2: new
        flag(4, False, False, [use("r2", "isolated", "A18")])]}


def test_a_second_reading_is_counted_and_only_the_runs_it_would_change_are_listed():
    from handover.site.data import SiteError, second_read_summary
    got = second_read_summary(_reading())
    assert (got["flags"], got["same"], got["judge_only"], got["reader_only"]) == (4, 2, 1, 1)
    assert got["runs"] == ["r1", "r2"]
    assert got["changes"] == [{"run": "r1", "arm": "isolated", "judge": 1, "reader": 0},
                              {"run": "r2", "arm": "shared", "judge": 0, "reader": 1}]
    with pytest.raises(SiteError):
        second_read_summary({"flags": [{"id": 1}]})


def test_site_command_takes_a_second_reading_by_its_file(bundle, tmp_path):
    path, reading = tmp_path / "b.json", tmp_path / "reading.json"
    path.write_text(json.dumps(bundle))
    reading.write_text(json.dumps(_reading()))
    plain = build_site(bundle, tmp_path / "plain")
    assert '"second_read":null' in (plain / "data.js").read_text()
    result = CliRunner().invoke(app, ["site", "--bundle", str(path), "--out", str(tmp_path / "s"), "--second-read", str(reading)])
    assert result.exit_code == 0, result.output
    assert '"second_read":{"flags":4,"same":2' in (tmp_path / "s" / "data.js").read_text()
    missing = CliRunner().invoke(app, ["site", "--bundle", str(path), "--out", str(tmp_path / "s2"), "--second-read", str(tmp_path / "no.json")])
    assert missing.exit_code != 0 and "second reading" in missing.output


def test_the_recorded_second_reading_covers_every_judged_flag_of_every_comparison():
    from handover.site.data import second_read_summary
    root = Path(__file__).resolve().parents[2] / "recorded"
    doc = json.loads((root / "judge-second-read.json").read_text())
    assert doc["runs"] == sorted(p.parent.name for p in root.glob("*/scores.json"))  # no scored run left out
    asked = set()
    for run in doc["runs"]:
        scores = json.loads((root / run / "scores.json").read_text())
        for arm in ("isolated", "shared"):
            for j in scores["arms"][arm]["hospital_judgments"]:
                asked.add((j["pattern"], j["flag_kind"], tuple(j["drugs"]), j["evidence"], j.get("cites") or "", j.get("lesson") or "", bool(j["verdict"])))
    read = {(f["pattern"], f["kind"], tuple(f["drugs"]), f["evidence"], f["cites"], f["lesson"], f["judge"]) for f in doc["flags"]}
    assert read == asked  # the same flags, with the judge's own answers
    got = second_read_summary(doc)
    assert got["flags"] == len(doc["flags"]) and got["same"] + got["judge_only"] + got["reader_only"] == got["flags"]
