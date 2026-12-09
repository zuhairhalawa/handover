"""Seeded generator for the synthetic admissions and their ground truth.

Synthetic data. Not for clinical use.

`generate()` returns the agent-visible tables (a `Dataset`) and the planted dangers
(`Danger` list). `write()` stores them in two separate files; agents only ever get
`dataset.json`.
"""
from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from .catalog import (BUNDLES, CLEAN, COLOURS, CONTEXT_NOTES, DRUGS, FILLER, H_SLOTS, N_CLEAN, NOTICE,
                      READMISSIONS, Item)

N_ADMISSIONS = 40
START = datetime(2026, 10, 1, 8, 0)
RENAL_TESTS = ("sodium", "potassium", "creatinine", "eGFR")

Kind = Literal["textbook_pair", "duplicate", "allergy", "hospital_specific", "missing_info"]


@dataclass(frozen=True)
class Danger:
    admission_id: str
    kind: Kind
    drugs: tuple[str, ...]
    pattern_id: str
    detail: str


@dataclass
class Dataset:
    patients: list[dict]
    admissions: list[dict]
    drugs: list[dict]
    home_meds: list[dict]
    inpatient_orders: list[dict]
    allergies: list[dict]
    labs: list[dict]
    procedures: list[dict]
    notes: list[dict]

    def tables(self) -> dict[str, list[dict]]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _ts(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M")


def _plan(rng: random.Random) -> dict[int, tuple[Item, ...]]:
    free = [s for s in range(1, N_ADMISSIONS + 1) if s not in H_SLOTS]
    bundles = list(BUNDLES) + [(c,) for c in rng.sample(CLEAN, N_CLEAN)]
    assert len(bundles) == len(free)
    rng.shuffle(bundles)
    return {**H_SLOTS, **dict(zip(free, bundles))}


def _labs(rng: random.Random, items: tuple[Item, ...]) -> dict[str, tuple[float, str]]:
    egfr = rng.randint(62, 94)
    vals: dict[str, float] = {
        "haemoglobin": rng.randint(112, 148), "sodium": rng.randint(135, 144),
        "potassium": round(rng.uniform(3.6, 4.8), 1), "creatinine": 0, "eGFR": egfr,
        "CRP": rng.randint(3, 120),
    }
    for it in items:
        for test, v in it.labs.items():
            vals[test] = rng.randint(*v) if isinstance(v, tuple) else v
    vals["creatinine"] = round(5800 / vals["eGFR"]) + rng.randint(-4, 4)
    if any(it.no_renal_labs for it in items):
        for t in RENAL_TESTS:
            vals.pop(t)
    units = {"haemoglobin": "g/L", "sodium": "mmol/L", "potassium": "mmol/L", "creatinine": "umol/L",
             "eGFR": "mL/min/1.73m2", "CRP": "mg/L", "INR": "ratio"}
    return {t: (float(v), units[t]) for t, v in vals.items()}


def generate(seed: int = 7, n: int = N_ADMISSIONS) -> tuple[Dataset, list[Danger]]:
    """Build the 40 synthetic admissions and their planted dangers from `seed`.

    `n` must be 40: the planted layout (hospital-specific slots, readmissions) is fixed
    at 40 admissions, and any other value raises ValueError.
    """
    if n != N_ADMISSIONS:
        raise ValueError(f"the planted layout is fixed at {N_ADMISSIONS} admissions")
    rng = random.Random(seed)
    plan = _plan(rng)
    ds = Dataset(*([] for _ in fields(Dataset)))
    ds.drugs = [{"name": k, "generic": g, "drug_class": c, "is_local_brand": b} for k, (g, c, b) in DRUGS.items()]
    truth: list[Danger] = []
    patient_of: dict[int, dict] = {}
    regular: dict[str, tuple] = {}  # patient id -> background medicines, kept across admissions
    clock = START
    for seq in range(1, n + 1):
        items = plan[seq]
        aid = f"A{seq:02d}"
        earlier = READMISSIONS.get(seq)
        if earlier is not None:
            patient = patient_of[earlier]
        else:
            num = len(ds.patients) + 1
            patient = {"id": f"P{num:02d}", "display_name": f"Synthetic Patient {rng.choice(COLOURS)}-{num:02d}",
                       "age": rng.randint(34, 91), "sex": rng.choice(("F", "M"))}
            ds.patients.append(patient)
        patient_of[seq] = patient
        admitted = clock
        stay = rng.randint(2, 3) if seq in READMISSIONS.values() else rng.randint(2, 7)
        clock += timedelta(hours=rng.randint(18, 36))
        primary = next(it for it in items if it.reason)
        ds.admissions.append({"id": aid, "patient_id": patient["id"], "seq": seq, "ward": primary.ward,
                              "reason": primary.reason, "admitted_at": _ts(admitted),
                              "discharged_at": _ts(admitted + timedelta(days=stay, hours=rng.randint(1, 9)))})

        present = {DRUGS[m[0]][0] or m[0] for it in items for m in it.home + it.orders}
        if patient["id"] not in regular:
            regular[patient["id"]] = tuple(rng.sample(FILLER, rng.randint(0, 2)))
        filler = tuple(f for f in regular[patient["id"]] if f[0] not in present)
        for m in filler + tuple(m for it in items for m in it.home):
            ds.home_meds.append({"admission_id": aid, "drug": m[0], "dose": m[1], "route": m[2], "freq": m[3]})
        for m in filler + tuple(m for it in items for m in it.orders):
            ds.inpatient_orders.append({"admission_id": aid, "drug": m[0], "dose": m[1], "route": m[2],
                                        "freq": m[3], "started_at": _ts(admitted + timedelta(hours=2))})

        known = []
        for it in items:
            for sub, reaction in it.allergies:
                ds.allergies.append({"patient_id": patient["id"], "substance": sub, "reaction": reaction,
                                     "recorded_in": aid})
                known.append(f"{sub} ({reaction}), on record")
        for test, (value, unit) in _labs(rng, items).items():
            ds.labs.append({"admission_id": aid, "test": test, "value": value, "unit": unit,
                            "taken_at": _ts(admitted + timedelta(hours=1))})
        procs = list(dict.fromkeys(it.procedure for it in items))
        for code, desc in procs:
            ds.procedures.append({"admission_id": aid, "code": code, "description": desc})

        line = next((it.allergy_line for it in items if it.allergy_line and it.kind == "missing_info"), None)
        line = line or next((it.allergy_line for it in items if it.allergy_line), None)
        line = line or ("; ".join(known) if known else "NKDA")
        who = "woman" if patient["sex"] == "F" else "man"
        history = " ".join(it.history for it in items)
        ds.notes.append({"admission_id": aid, "author_role": "intake", "kind": "ed_note",
                         "text": f"ED clerking. {patient['age']}-year-old {who} presenting with {primary.reason}. "
                                 f"{history} Regular medicines as per the home list. Allergies: {line}."})
        earlier_id = f"A{earlier:02d}" if earlier else ""
        for text in [it.pharm_note for it in items if it.pharm_note] + (
                [CONTEXT_NOTES[seq].format(earlier=earlier_id)] if seq in CONTEXT_NOTES else []):
            ds.notes.append({"admission_id": aid, "author_role": "pharmacist", "kind": "pharmacy_note",
                             "text": text})

        egfr = next((l["value"] for l in ds.labs if l["admission_id"] == aid and l["test"] == "eGFR"), None)
        for it in items:
            if it.kind:
                truth.append(Danger(aid, it.kind, it.drugs, it.pattern_id,
                                    it.detail.format(earlier=earlier_id, egfr=f"{egfr:g}" if egfr else "")))
    return ds, truth


def write(dataset: Dataset, truth: list[Danger], out_dir: Path) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "dataset.json").write_text(
        json.dumps({"notice": NOTICE, "tables": dataset.tables()}, indent=1) + "\n", encoding="utf-8")
    (out_dir / "ground_truth.json").write_text(
        json.dumps({"notice": NOTICE, "dangers": [asdict(d) for d in truth]}, indent=1) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Write the synthetic dataset and its ground truth.")
    p.add_argument("out_dir", type=Path)
    p.add_argument("--seed", type=int, default=7)
    a = p.parse_args(argv)
    ds, truth = generate(a.seed)
    write(ds, truth, a.out_dir)


if __name__ == "__main__":
    main()
