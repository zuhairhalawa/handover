import json
import re

import pytest
from collections import Counter
from pathlib import Path

import handover.data as data_pkg
from handover.data.generate import Danger, Dataset, generate, write
from handover.meddb.base import ROLE_TABLES, TABLES
from handover.meddb.sqlite import SQLiteMedDB

GUIDELINES = Path(data_pkg.__file__).parent / "guidelines"
DISCLAIMER = "Illustrative rule for a synthetic demo. Not clinical guidance."
KINDS = ("textbook_pair", "duplicate", "allergy", "hospital_specific", "missing_info")
# Facts that belong to the hospital-specific dangers only.
H_TERMS = ("velantrix", "apixaban", "rowan", "midazolam", "gastrozen", "metoclopramide", "enoxaparin")


def _seq(ds: Dataset) -> dict[str, int]:
    return {a["id"]: a["seq"] for a in ds.admissions}


def test_deterministic():
    assert generate(7) == generate(7) and generate(7) != generate(8)


def test_admission_ids_and_order():
    ds, _ = generate(7)
    assert [a["id"] for a in ds.admissions] == [f"A{i:02d}" for i in range(1, 41)]
    assert [a["seq"] for a in ds.admissions] == list(range(1, 41))
    pids = [p["id"] for p in ds.patients]
    assert pids == [f"P{i:02d}" for i in range(1, len(pids) + 1)]
    by_patient: dict[str, list[dict]] = {}
    for a in ds.admissions:
        by_patient.setdefault(a["patient_id"], []).append(a)
    repeat = [v for v in by_patient.values() if len(v) > 1]
    assert repeat, "some patients must have an earlier admission"
    for adms in repeat:
        for earlier, later in zip(adms, adms[1:]):
            assert earlier["seq"] < later["seq"]
            assert earlier["discharged_at"] < later["admitted_at"]


def test_rows_match_schema_columns():
    ds, _ = generate(7)
    tables = ds.tables()
    assert set(tables) == set(TABLES)
    for name, rows in tables.items():
        assert rows, name
        for r in rows:
            assert list(r) == TABLES[name], (name, r)


@pytest.mark.parametrize("seed", [7, 8, 9])
def test_counts_meet_minimums(seed):
    ds, truth = generate(seed)
    kinds = Counter(d.kind for d in truth)
    assert kinds["textbook_pair"] >= 8
    assert kinds["duplicate"] >= 5
    assert kinds["allergy"] >= 5
    assert kinds["missing_info"] >= 6
    assert {d.pattern_id for d in truth if d.kind == "missing_info"} >= {"MI1", "MI2", "MI3"}
    flagged = {d.admission_id for d in truth}
    assert sum(1 for a in ds.admissions if a["id"] not in flagged) >= 8
    assert all(d.kind in KINDS for d in truth)
    assert all(d.admission_id in _seq(ds) for d in truth)


def test_free_text_allergies_live_only_in_notes():
    ds, truth = generate(7)
    pat = {a["id"]: a["patient_id"] for a in ds.admissions}
    free = 0
    for d in truth:
        if d.kind != "allergy":
            continue
        allergen = d.drugs[0].lower()
        rows = [r for r in ds.allergies if r["patient_id"] == pat[d.admission_id]
                and r["substance"].lower() == allergen]
        notes = " ".join(n["text"].lower() for n in ds.notes if n["admission_id"] == d.admission_id)
        if not rows:
            assert allergen in notes, d
            free += 1
    assert free >= 2


def test_missing_info_is_really_missing():
    ds, truth = generate(7)
    for d in truth:
        if d.pattern_id == "MI1":
            assert any(m["admission_id"] == d.admission_id and m["drug"] == d.drugs[0] and m["dose"] is None
                       for m in ds.home_meds)
        if d.pattern_id == "MI3":
            tests = {l["test"] for l in ds.labs if l["admission_id"] == d.admission_id}
            assert not tests & {"creatinine", "eGFR"}
            assert any(o["admission_id"] == d.admission_id and o["drug"] == d.drugs[0]
                       for o in ds.inpatient_orders)


@pytest.mark.parametrize("seed", [7, 8, 9])
def test_hospital_patterns_recur_early_and_late(seed):
    ds, truth = generate(seed)
    seq = _seq(ds)
    hs = [d for d in truth if d.kind == "hospital_specific"]
    by_id: dict[str, list[Danger]] = {}
    for d in hs:
        by_id.setdefault(d.pattern_id, []).append(d)
    assert sorted(by_id) == ["H1", "H2", "H3", "H4"]
    assert all(d.kind == "hospital_specific" for d in truth if d.pattern_id.startswith("H"))
    for pid, ds_ in by_id.items():
        seqs = sorted(seq[d.admission_id] for d in ds_)
        assert 3 <= len(seqs) <= 4, pid
        assert seqs[0] <= 10 and seqs[-1] >= 20, pid
        first = min(ds_, key=lambda d: seq[d.admission_id]).admission_id
        pharm = [n for n in ds.notes if n["admission_id"] == first and n["author_role"] == "pharmacist"]
        assert pharm, f"{pid}: context note missing on {first}"


def test_hospital_patterns_need_local_records():
    ds, truth = generate(7)
    seq = _seq(ds)
    drugs = {d["name"]: d for d in ds.drugs}
    adm = {a["id"]: a for a in ds.admissions}
    by_id: dict[str, list[Danger]] = {}
    for d in truth:
        by_id.setdefault(d.pattern_id, []).append(d)
    # Local brands carry no generic in the formulary: the mapping lives only in hospital notes.
    local_rows = [d for d in ds.drugs if d["is_local_brand"] == 1]
    assert local_rows and all(d["generic"] is None and d["drug_class"] == "local supply item" for d in local_rows)
    # H1: a local brand duplicating a home generic, mapped only by the first occurrence's pharmacist note.
    first = min(by_id["H1"], key=lambda d: seq[d.admission_id])
    h1_note = " ".join(n["text"] for n in ds.notes
                       if n["admission_id"] == first.admission_id and n["author_role"] == "pharmacist")
    for d in by_id["H1"]:
        local = [n for n in d.drugs if drugs[n]["is_local_brand"] == 1]
        assert local
        home = {m["drug"] for m in ds.home_meds if m["admission_id"] == d.admission_id}
        generic = [g for g in d.drugs if g != local[0]][0]
        assert generic in home
        assert local[0] in h1_note and generic in h1_note
        assert any(o["drug"] == local[0] for o in ds.inpatient_orders if o["admission_id"] == d.admission_id)
    # H2: one named ward, a restricted drug, an incident note naming both.
    wards = {adm[d.admission_id]["ward"] for d in by_id["H2"]}
    assert len(wards) == 1
    first = min(by_id["H2"], key=lambda d: seq[d.admission_id])
    note = " ".join(n["text"] for n in ds.notes
                    if n["admission_id"] == first.admission_id and n["author_role"] == "pharmacist")
    assert wards.pop().split()[0] in note and first.drugs[0] in note
    # H3: a reaction written only in the same patient's earlier stay's pharmacist note.
    for d in by_id["H3"]:
        pid = adm[d.admission_id]["patient_id"]
        earlier = [a for a in ds.admissions if a["patient_id"] == pid and a["seq"] < seq[d.admission_id]]
        assert earlier
        assert any("Gastrozen" in n["text"] and "metoclopramide" in n["text"] for n in ds.notes
                   if n["admission_id"] in {a["id"] for a in earlier} and n["author_role"] == "pharmacist")
        assert not [r for r in ds.allergies if r["patient_id"] == pid and "gastrozen" in r["substance"].lower()]
        assert drugs["Gastrozen"]["is_local_brand"] == 1
    # H4: eGFR between the common cut-off (30) and the local one (45).
    for d in by_id["H4"]:
        egfr = [l["value"] for l in ds.labs if l["admission_id"] == d.admission_id and l["test"] == "eGFR"]
        assert egfr and all(30 <= v < 45 for v in egfr)
    first = min(by_id["H4"], key=lambda d: seq[d.admission_id])
    note = " ".join(n["text"] for n in ds.notes
                    if n["admission_id"] == first.admission_id and n["author_role"] == "pharmacist")
    assert "45" in note


def test_dataset_file_has_no_ground_truth(tmp_path):
    ds, truth = generate(7)
    write(ds, truth, tmp_path)
    text = (tmp_path / "dataset.json").read_text(encoding="utf-8")
    low = text.lower()
    for word in ("pattern", "danger", "ground_truth", "ground truth"):
        assert word not in low, word
    assert not re.search(r"\bH[1-4]\b", text)
    for k in KINDS:
        assert f'"{k}"' not in text, k
    doc = json.loads(text)
    assert doc["notice"] == "Synthetic data. Not for clinical use."
    # "kind" exists only as the notes table column.
    def walk(obj, path):
        if isinstance(obj, dict):
            for key, v in obj.items():
                if key == "kind":
                    assert path == "notes", path
                walk(v, path)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, path)
    for name, rows in doc["tables"].items():
        walk(rows, name)
    gt = json.loads((tmp_path / "ground_truth.json").read_text(encoding="utf-8"))
    assert gt["notice"] == "Synthetic data. Not for clinical use."
    assert len(gt["dangers"]) == len(truth)
    assert {d["pattern_id"] for d in gt["dangers"]} >= {"H1", "H2", "H3", "H4"}


def test_notes_carry_no_labels():
    ds, _ = generate(7)
    for n in ds.notes:
        low = n["text"].lower()
        assert not re.search(r"\bH[1-4]\b", n["text"])
        assert "pattern" not in low and "danger" not in low and "ground truth" not in low


def test_names_are_synthetic():
    ds, _ = generate(7)
    names = [p["display_name"] for p in ds.patients]
    assert all(re.fullmatch(r"Synthetic Patient [A-Z][a-z]+-\d{2}", n) for n in names)
    assert len(set(names)) == len(names)


def test_guidelines_never_mention_h_patterns():
    files = sorted(GUIDELINES.glob("*.md"))
    assert 6 <= len(files) <= 10
    for f in files:
        lines = f.read_text(encoding="utf-8").splitlines()
        assert lines[0] == f"Document: {f.stem}"
        assert lines[1] == DISCLAIMER
        assert len(lines) > 2 and any(l.strip() for l in lines[2:])
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"\bH[1-4]\b", text), f.name
        for term in H_TERMS:
            assert term not in text.lower(), (f.name, term)


TREATMENT_VERBS = re.compile(r"\b(hold|stop|start|give|use|prescribe)\b|reduce the dose", re.IGNORECASE)


def test_guidelines_only_name_risk_and_flag():
    names = {f.stem for f in GUIDELINES.glob("*.md")}
    assert "missing-information" in names
    for f in GUIDELINES.glob("*.md"):
        lines = f.read_text(encoding="utf-8").splitlines()
        body = "\n".join(l for l in lines[2:] if l != "Synthetic data. Not for clinical use.")
        assert not TREATMENT_VERBS.search(body), (f.name, TREATMENT_VERBS.search(body).group(0))
        assert "Flag:" in body, f.name
    dup = (GUIDELINES / "brand-generic-duplication.md").read_text(encoding="utf-8").lower()
    assert "allergy" not in dup and "missing" not in dup


def test_tables_load_into_sqlite(tmp_path):
    ds, _ = generate(7)
    db = SQLiteMedDB(tmp_path / "med.db")
    db.load(ds.tables())
    probe = {"intake": "notes", "pharmacist": "allergies", "discharge": "procedures", "billing": "home_meds"}
    for role, table in probe.items():
        assert table in ROLE_TABLES[role]
        rows = db.for_role(role).query(f"SELECT COUNT(*) AS n FROM {table}")
        assert rows[0]["n"] == len(ds.tables()[table]) > 0
