"""Shared pieces of the medicine database. Synthetic data only."""
from __future__ import annotations

import re
from collections.abc import Mapping
from importlib import resources
from typing import Protocol

from handover.agents.types import Role

MAX_ROWS = 200

TABLES: dict[str, list[str]] = {
    "patients": ["id", "display_name", "age", "sex"],
    "admissions": ["id", "patient_id", "seq", "ward", "reason", "admitted_at", "discharged_at"],
    "drugs": ["name", "generic", "drug_class", "is_local_brand"],
    "home_meds": ["admission_id", "drug", "dose", "route", "freq"],
    "inpatient_orders": ["admission_id", "drug", "dose", "route", "freq", "started_at"],
    "allergies": ["patient_id", "substance", "reaction", "recorded_in"],
    "labs": ["admission_id", "test", "value", "unit", "taken_at"],
    "procedures": ["admission_id", "code", "description"],
    "notes": ["admission_id", "author_role", "kind", "text"],
}

_CLINICAL = {"patients", "admissions", "drugs", "home_meds", "inpatient_orders",
             "allergies", "labs", "notes"}

ROLE_TABLES: dict[Role, set[str]] = {
    "intake": set(_CLINICAL),
    "pharmacist": set(_CLINICAL),
    "discharge": _CLINICAL | {"procedures"},
    "billing": {"patients", "admissions", "procedures", "home_meds", "drugs"},
}


class QueryDenied(Exception):
    def __init__(self, role: str, detail: str):
        super().__init__(f"query denied for role {role}: {detail}")
        self.role = role
        self.detail = detail


class QueryError(Exception):
    """A query failed for a reason other than access (syntax, bad column, timeout...)."""

    def __init__(self, role: str, detail: str):
        super().__init__(f"query failed for role {role}: {detail}")
        self.role = role
        self.detail = detail


DEFAULT_TIMEOUT_S = 2.0


def column_hint(role: str, sql: str) -> str:
    """The columns of each table named in ``sql`` that ``role`` may read ("" when none is named)."""
    words = set(re.findall(r"[a-z_]+", sql.lower()))
    named = [t for t in TABLES if t in words and t in ROLE_TABLES.get(role, set())]  # type: ignore[arg-type]
    return "; ".join(f"{t}({', '.join(TABLES[t])})" for t in named)


class RoleDB(Protocol):
    def query(self, sql: str, params: tuple = ()) -> list[dict]: ...


class MedDB(Protocol):
    def load(self, tables: Mapping[str, list[dict]]) -> None: ...
    def for_role(self, role: Role) -> RoleDB: ...


def schema_statements() -> list[str]:
    text = resources.files("handover.meddb").joinpath("schema.sql").read_text(encoding="utf-8")
    return [s.strip() for s in text.split(";") if s.strip()]


def check_tables(tables: Mapping[str, list[dict]]) -> None:
    unknown = sorted(set(tables) - set(TABLES))
    if unknown:
        raise ValueError(f"unknown tables: {', '.join(unknown)}")


def insert_sql(table: str, placeholder: str) -> str:
    cols = TABLES[table]
    return (f"INSERT INTO {table} ({', '.join(cols)}) "
            f"VALUES ({', '.join([placeholder] * len(cols))})")


def row_values(table: str, row: dict) -> tuple:
    return tuple(row.get(c) for c in TABLES[table])


def _skeleton(sql: str) -> str:
    """The SQL with comments and quoted text blanked out, for checks only."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def check_select(role: str, sql: str) -> str:
    """Cheap front-door check on a blanked copy; returns the ORIGINAL sql to execute.

    The database enforces the real limits."""
    s = _skeleton(sql).strip().rstrip(";").strip()
    if not s:
        raise QueryDenied(role, "empty statement")
    if ";" in s:
        raise QueryDenied(role, "multiple statements are not allowed")
    if s.split(None, 1)[0].lower() not in ("select", "with"):
        raise QueryDenied(role, "only SELECT statements are allowed")
    return sql
