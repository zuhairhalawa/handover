"""Per-admission data scoping for the pipeline. Synthetic data only.

Each patient run sees only that patient's admissions with ``seq <= current`` (and their rows in
every table) plus the full drugs catalog: never other patients or future admissions.
``scope_tables`` does the filtering; ``sqlite_scoper`` turns it into the ``RunEnv.scoped_db``
factory for SQLite (one file per admission); ``loading_scoper`` reloads one shared database such as
AMP Postgres before each patient (sequential runs only).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from handover.meddb.base import MedDB
from handover.meddb.sqlite import SQLiteMedDB

_BY_ADMISSION = ("home_meds", "inpatient_orders", "labs", "procedures", "notes")


def scope_tables(tables: Mapping[str, list[dict]], admission_id: str) -> dict[str, list[dict]]:
    """Only this admission's patient, their admissions up to this one, and the drugs catalog."""
    adm = next((a for a in tables["admissions"] if a["id"] == admission_id), None)
    if adm is None:
        raise ValueError(f"unknown admission {admission_id!r}")
    pid = adm["patient_id"]
    ids = {a["id"] for a in tables["admissions"] if a["patient_id"] == pid and a["seq"] <= adm["seq"]}
    out: dict[str, list[dict]] = {
        "patients": [p for p in tables.get("patients", []) if p["id"] == pid],
        "admissions": [a for a in tables["admissions"] if a["id"] in ids],
        "drugs": list(tables.get("drugs", [])),
        # an allergy recorded in a later stay is future information
        "allergies": [r for r in tables.get("allergies", [])
                      if r["patient_id"] == pid and r["recorded_in"] in ids],
    }
    for t in _BY_ADMISSION:
        out[t] = [r for r in tables.get(t, []) if r["admission_id"] in ids]
    return out


def sqlite_scoper(tables: Mapping[str, list[dict]], db_dir: Path) -> Callable[[str], MedDB]:
    """Factory building ``db_dir/{admission_id}.sqlite`` with only that admission's scope."""
    db_dir = Path(db_dir)

    def scoped(admission_id: str) -> MedDB:
        db = SQLiteMedDB(db_dir / f"{admission_id}.sqlite")
        db.load(scope_tables(tables, admission_id))
        return db

    return scoped


def loading_scoper(tables: Mapping[str, list[dict]], db: MedDB) -> Callable[[str], MedDB]:
    """Factory for one shared database (e.g. AMP ``PostgresMedDB``): before each patient it reloads ``db``
    with only that admission's scope (``load`` replaces all data) and returns it.

    Sequential use only: the next call wipes the previous patient's data, so patients must not run
    in parallel against the same database.
    """

    def scoped(admission_id: str) -> MedDB:
        db.load(scope_tables(tables, admission_id))
        return db

    return scoped
