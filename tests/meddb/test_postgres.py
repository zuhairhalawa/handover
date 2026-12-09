import json
import os

import pytest

from handover.meddb.base import QueryDenied, QueryError
from handover.meddb import postgres as pgmod
from handover.meddb.postgres import PostgresMedDB, load_role_passwords


def test_role_passwords_generated_once(tmp_path):
    p = tmp_path / "runs" / ".amp_roles.json"
    a = load_role_passwords(p, ["intake", "billing"])
    b = load_role_passwords(p, ["intake", "billing"])
    assert a == b
    assert set(a) == {"hd_intake", "hd_billing"}
    assert all(len(v) >= 32 for v in a.values())
    assert json.loads(p.read_text()) == a
    assert (p.stat().st_mode & 0o077) == 0


def test_hardening_statements():
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC" in pgmod.HARDENING_SQL
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC" in pgmod.HARDENING_SQL
    assert "NOINHERIT" in pgmod.ROLE_OPTIONS and "CONNECTION LIMIT" in pgmod.ROLE_OPTIONS


pytestmark_amp = pytest.mark.skipif(not os.environ.get("AMP_DSN"), reason="AMP_DSN not set")


@pytest.fixture
def pg(tmp_path):
    d = PostgresMedDB(os.environ["AMP_DSN"], roles_path=tmp_path / ".amp_roles.json")
    d.load({
        "patients": [{"id": "P01", "display_name": "T", "age": 1, "sex": "F"}],
        "notes": [{"admission_id": "A01", "author_role": "intake", "kind": "k", "text": "t"}],
    })
    return d


@pytest.mark.amp
@pytestmark_amp
def test_pg_role_access(pg):
    assert pg.for_role("intake").query("SELECT id FROM patients") == [{"id": "P01"}]
    with pytest.raises(QueryDenied):
        pg.for_role("billing").query("SELECT * FROM notes")
    with pytest.raises(QueryDenied):
        pg.for_role("intake").query("DELETE FROM patients")


@pytest.mark.amp
@pytestmark_amp
def test_pg_load_idempotent(pg):
    pg.load({"patients": [{"id": "P01", "display_name": "T", "age": 1, "sex": "F"}]})
    assert pg.for_role("intake").query("SELECT count(*) AS n FROM patients") == [{"n": 1}]


@pytest.mark.amp
@pytestmark_amp
def test_pg_hardening_and_errors(pg):
    r = pg.for_role("intake")
    assert r.query("SELECT has_schema_privilege('hd_intake', 'public', 'CREATE') AS c") == [{"c": False}]
    assert r.query("SELECT has_table_privilege('hd_intake', 'procedures', 'SELECT') AS c") == [{"c": False}]
    with pytest.raises(QueryError):
        r.query("SELECT nope FROM patients")
