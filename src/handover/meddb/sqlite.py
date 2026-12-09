"""SQLite medicine database with per-role read-only connections."""
from __future__ import annotations

import sqlite3
import time
from urllib.parse import quote
from collections.abc import Mapping
from pathlib import Path

from handover.agents.types import Role

from .base import (DEFAULT_TIMEOUT_S, MAX_ROWS, QueryError, ROLE_TABLES, TABLES, QueryDenied, RoleDB, check_select,
                   check_tables, insert_sql, row_values, schema_statements)

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _authorizer(allowed: set[str]):
    def auth(action, arg1, arg2, dbname, source):
        if action in _ALLOWED_ACTIONS:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            name = (arg1 or "").lower()
            if name in allowed:
                return sqlite3.SQLITE_OK
            # CTE names are reported as reads of a table that is not in the schema.
            if name in TABLES or name.startswith(("sqlite_", "pragma_")):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return auth


class SQLiteRoleDB:
    def __init__(self, path: Path, role: Role, timeout_s: float = DEFAULT_TIMEOUT_S):
        self.role = role
        self._timeout = timeout_s
        self._deadline = float("inf")
        uri = "file:" + quote(str(Path(path).resolve())) + "?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.set_authorizer(_authorizer(ROLE_TABLES[role]))
        self._conn.set_progress_handler(lambda: 1 if time.monotonic() > self._deadline else 0, 1000)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        s = check_select(self.role, sql)
        self._deadline = time.monotonic() + self._timeout
        try:
            cur = self._conn.execute(s, params)
            rows = cur.fetchmany(MAX_ROWS)
        except sqlite3.Error as e:
            msg = str(e)
            if time.monotonic() > self._deadline:
                raise QueryError(self.role, "query timed out") from None
            if "not authorized" in msg or "prohibited" in msg:
                raise QueryDenied(self.role, "access to that table or action is not allowed") from None
            raise QueryError(self.role, msg) from None
        finally:
            self._deadline = float("inf")
        return [dict(r) for r in rows]


class SQLiteMedDB:
    def __init__(self, path: Path, timeout_s: float = DEFAULT_TIMEOUT_S):
        self.path = Path(path)
        self.timeout_s = timeout_s

    def load(self, tables: Mapping[str, list[dict]]) -> None:
        check_tables(tables)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                for stmt in schema_statements():
                    conn.execute(stmt)
                for t in TABLES:
                    conn.execute(f"DELETE FROM {t}")
                for t, rows in tables.items():
                    if rows:
                        conn.executemany(insert_sql(t, "?"), [row_values(t, r) for r in rows])
        finally:
            conn.close()

    def for_role(self, role: Role) -> RoleDB:
        return SQLiteRoleDB(self.path, role, self.timeout_s)
