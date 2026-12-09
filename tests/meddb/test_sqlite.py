import pytest

from handover.meddb.base import QueryDenied, ROLE_TABLES, TABLES
from handover.meddb.sqlite import SQLiteMedDB


def sample():
    return {
        "patients": [{"id": "P01", "display_name": "Test One", "age": 70, "sex": "F"}],
        "admissions": [
            {"id": "A01", "patient_id": "P01", "seq": 1, "ward": "W1", "reason": "r",
             "admitted_at": "2026-01-01", "discharged_at": None}
        ],
        "drugs": [{"name": "Lasix", "generic": "furosemide", "drug_class": "loop", "is_local_brand": 1}],
        "home_meds": [{"admission_id": "A01", "drug": "Lasix", "dose": "40mg", "route": "po", "freq": "daily"}],
        "notes": [{"admission_id": "A01", "author_role": "intake", "kind": "intake", "text": "hello"}],
        "procedures": [{"admission_id": "A01", "code": "X1", "description": "d"}],
    }


@pytest.fixture
def db(tmp_path):
    d = SQLiteMedDB(tmp_path / "med.db")
    d.load(sample())
    return d


def test_role_tables():
    assert "notes" not in ROLE_TABLES["billing"]
    assert ROLE_TABLES["billing"] == {"patients", "admissions", "procedures", "home_meds", "drugs"}
    assert "procedures" in ROLE_TABLES["discharge"]
    assert "procedures" not in ROLE_TABLES["pharmacist"]
    assert ROLE_TABLES["pharmacist"] == ROLE_TABLES["intake"]
    assert set(TABLES) >= ROLE_TABLES["discharge"]


def test_billing_denied_notes(db):
    with pytest.raises(QueryDenied) as e:
        db.for_role("billing").query("SELECT * FROM notes")
    assert e.value.role == "billing"


def test_billing_denied_notes_via_join(db):
    with pytest.raises(QueryDenied):
        db.for_role("billing").query(
            "SELECT * FROM admissions a JOIN notes n ON n.admission_id = a.id")


def test_pharmacist_join_drugs(db):
    rows = db.for_role("pharmacist").query(
        "SELECT h.drug, d.generic FROM home_meds h JOIN drugs d ON d.name = h.drug "
        "WHERE h.admission_id = ?", ("A01",))
    assert rows == [{"drug": "Lasix", "generic": "furosemide"}]


def test_count_star_and_cte_allowed(db):
    r = db.for_role("intake")
    assert r.query("SELECT count(*) AS n FROM patients") == [{"n": 1}]
    assert r.query("WITH x AS (SELECT id FROM patients) SELECT id FROM x") == [{"id": "P01"}]


def test_pharmacist_denied_procedures(db):
    with pytest.raises(QueryDenied):
        db.for_role("pharmacist").query("SELECT * FROM procedures")


@pytest.mark.parametrize("sql", [
    "DELETE FROM patients",
    "INSERT INTO patients VALUES ('x','y',1,'M')",
    "UPDATE patients SET age = 1",
    "DROP TABLE patients",
    "ATTACH DATABASE ':memory:' AS x",
    "PRAGMA writable_schema = 1",
    "SELECT * FROM patients; DELETE FROM patients",
    "",
])
def test_non_select_denied(db, sql):
    with pytest.raises(QueryDenied):
        db.for_role("intake").query(sql)
    assert db.for_role("intake").query("SELECT count(*) AS n FROM patients") == [{"n": 1}]


def test_sqlite_master_denied(db):
    with pytest.raises(QueryDenied):
        db.for_role("intake").query("SELECT * FROM sqlite_master")


def test_row_cap(db):
    db.load({"patients": [{"id": f"P{i}", "display_name": "n", "age": 1, "sex": "M"} for i in range(300)]})
    assert len(db.for_role("intake").query("SELECT * FROM patients")) == 200


def test_empty_dataset_loads(tmp_path):
    d = SQLiteMedDB(tmp_path / "e.db")
    d.load({})
    assert d.for_role("intake").query("SELECT * FROM patients") == []


def test_load_idempotent(db):
    db.load(sample())
    assert db.for_role("intake").query("SELECT count(*) AS n FROM patients") == [{"n": 1}]


def test_unknown_table(db):
    with pytest.raises(ValueError):
        db.load({"nope": [{"a": 1}]})


# --- fix round 1 ---
import sqlite3

from handover.meddb.base import QueryError
from handover.meddb.sqlite import SQLiteRoleDB


def test_literals_with_comment_markers_run_unchanged(db):
    r = db.for_role("intake")
    assert r.query("SELECT '--' AS a, '/*' AS b, ';' AS c") == [{"a": "--", "b": "/*", "c": ";"}]
    assert r.query("SELECT id FROM patients WHERE display_name = '--'") == []
    assert r.query("SELECT id FROM patients -- trailing comment") == [{"id": "P01"}]


DENIED_BILLING = [
    "SELECT (SELECT text FROM notes LIMIT 1)",
    "WITH x AS (SELECT text FROM notes) SELECT * FROM x",
    "SELECT * FROM admissions WHERE id IN (SELECT admission_id FROM notes)",
    "SELECT * FROM admissions, notes",
    "SELECT * FROM admissions NATURAL JOIN notes",
    "SELECT id FROM admissions UNION SELECT text FROM notes",
    "SELECT * FROM main.notes",
    "SELECT * FROM sqlite_schema",
    "SELECT * FROM sqlite_temp_master",
    "SELECT * FROM pragma_table_info('notes')",
    "SELECT * FROM pragma_table_list",
    "SELECT * FROM json_each((SELECT text FROM notes))",
    "SELECT count(*) FROM notes",
    "WITH x AS (SELECT 1) DELETE FROM patients",
]


@pytest.mark.parametrize("sql", DENIED_BILLING)
def test_billing_denied_matrix(db, sql):
    with pytest.raises(QueryDenied):
        db.for_role("billing").query(sql)


def test_role_connection_direct_layers(db):
    r = SQLiteRoleDB(db.path, "billing")
    with pytest.raises(sqlite3.DatabaseError):
        r._conn.execute("DELETE FROM patients")
    with pytest.raises(sqlite3.DatabaseError):
        r._conn.execute("SELECT * FROM notes").fetchall()
    assert db.for_role("intake").query("SELECT count(*) AS n FROM patients") == [{"n": 1}]


def test_path_with_uri_metacharacters(tmp_path):
    d = tmp_path / "a#b?c%d"
    d.mkdir()
    sq = SQLiteMedDB(d / "med.db")
    sq.load(sample())
    before = sorted(p.name for p in tmp_path.iterdir())
    r = sq.for_role("intake")
    assert r.query("SELECT id FROM patients") == [{"id": "P01"}]
    with pytest.raises(sqlite3.DatabaseError):
        SQLiteRoleDB(sq.path, "intake")._conn.execute("DELETE FROM patients")
    assert sorted(p.name for p in tmp_path.iterdir()) == before


@pytest.mark.parametrize("sql,params", [
    ("SELECT FROM", ()),
    ("SELECT nope FROM patients", ()),
    ("SELECT * FROM patients WHERE id = ?", ()),
    ("SELECT * FROM patients WHERE id = ?", ("a", "b")),
])
def test_query_error(db, sql, params):
    with pytest.raises(QueryError):
        db.for_role("intake").query(sql, params)


def test_query_timeout(tmp_path):
    d = SQLiteMedDB(tmp_path / "t.db", timeout_s=0.3)
    d.load({})
    r = d.for_role("intake")
    with pytest.raises(QueryError, match="timed out"):
        r.query("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) "
                "SELECT count(*) FROM c")
    assert r.query("SELECT 1 AS one") == [{"one": 1}]
