"""AMP Postgres medicine database with one login role per agent role."""
from __future__ import annotations

import json
import os
import secrets
from collections.abc import Mapping
from pathlib import Path

import psycopg
from psycopg import errors, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from handover.agents.types import Role
from handover.paths import runs_dir

from .base import (DEFAULT_TIMEOUT_S, MAX_ROWS, QueryError, ROLE_TABLES, TABLES, QueryDenied, RoleDB, check_select,
                   check_tables, insert_sql, row_values, schema_statements)

ROLES_NAME = ".amp_roles.json"  # default: <project root>/runs/.amp_roles.json
_DENIED = (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)


ROLE_OPTIONS = "LOGIN NOINHERIT CONNECTION LIMIT 5"
HARDENING_SQL = (
    "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC",
    "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
)


def role_name(role: str) -> str:
    return f"hd_{role}"


def load_role_passwords(path: Path, roles: list[str]) -> dict[str, str]:
    """Return {hd_<role>: password}, generating and persisting any that are missing."""
    path = Path(path)
    existing: dict[str, str] = {}
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for r in roles:
        if role_name(r) not in existing:
            existing[role_name(r)] = secrets.token_urlsafe(32)
            changed = True
    if changed or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(existing, f)
        os.chmod(path, 0o600)
    return existing


class PostgresRoleDB:
    def __init__(self, role: Role, conninfo: str, timeout_s: float = DEFAULT_TIMEOUT_S):
        self.role = role
        self._timeout_ms = int(timeout_s * 1000)
        self._conninfo = conninfo

    def query(self, sql_text: str, params: tuple = ()) -> list[dict]:
        s = check_select(self.role, sql_text)
        try:
            with psycopg.connect(self._conninfo, row_factory=dict_row) as conn:
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute(f"SET LOCAL statement_timeout = {self._timeout_ms}")
                    cur.execute(s, params or None)
                    rows = cur.fetchmany(MAX_ROWS)
                conn.rollback()
                return [dict(r) for r in rows]
        except _DENIED as e:
            raise QueryDenied(self.role, e.diag.message_primary or "permission denied") from None
        except errors.QueryCanceled:
            raise QueryError(self.role, "query timed out") from None
        except psycopg.Error as e:
            raise QueryError(self.role, e.diag.message_primary or type(e).__name__) from None


class PostgresMedDB:
    def __init__(self, admin_dsn: str, roles_path: Path | None = None,
                 timeout_s: float = DEFAULT_TIMEOUT_S):
        self._dsn = admin_dsn
        self._timeout_s = timeout_s
        self._roles_path = Path(roles_path) if roles_path is not None else runs_dir() / ROLES_NAME

    def load(self, tables: Mapping[str, list[dict]]) -> None:
        check_tables(tables)
        passwords = load_role_passwords(self._roles_path, list(ROLE_TABLES))
        with psycopg.connect(self._dsn) as conn:
            with conn.cursor() as cur:
                for stmt in schema_statements():
                    cur.execute(stmt)
                for stmt in HARDENING_SQL:
                    cur.execute(stmt)
                cur.execute(sql.SQL("TRUNCATE {}").format(
                    sql.SQL(", ").join(sql.Identifier(t) for t in TABLES)))
                for t, rows in tables.items():
                    if rows:
                        cur.executemany(insert_sql(t, "%s"), [row_values(t, r) for r in rows])
                for r, allowed in ROLE_TABLES.items():
                    name = role_name(r)
                    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
                    verb = "ALTER" if cur.fetchone() else "CREATE"
                    cur.execute(sql.SQL(verb + " ROLE {} " + ROLE_OPTIONS + " PASSWORD {}").format(
                        sql.Identifier(name), sql.Literal(passwords[name])))
                    cur.execute(sql.SQL("REVOKE ALL ON {} FROM {}").format(
                        sql.SQL(", ").join(sql.Identifier(t) for t in TABLES),
                        sql.Identifier(name)))
                    cur.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
                        sql.SQL(", ").join(sql.Identifier(t) for t in sorted(allowed)),
                        sql.Identifier(name)))

    def for_role(self, role: Role) -> RoleDB:
        passwords = load_role_passwords(self._roles_path, list(ROLE_TABLES))
        base = conninfo_to_dict(self._dsn)
        info = {k: base[k] for k in ("host", "port", "dbname", "sslmode") if k in base}
        conninfo = make_conninfo(**info, user=role_name(role), password=passwords[role_name(role)])
        return PostgresRoleDB(role, conninfo, self._timeout_s)
