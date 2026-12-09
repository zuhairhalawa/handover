"""Fixtures for the role-agent tests: FakeMeko, a one-patient SQLite DB from generate(). Synthetic data."""
from __future__ import annotations

import httpx
import pytest

from handover.access import HOME_DATAPACK, GuardedMeko
from handover.agents.types import AgentContext
from handover.data.generate import generate
from handover.events import EventLog
from handover.meddb.sqlite import SQLiteMedDB
from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.ops import MekoOps
from handover.meko.queue import MemoryQueue

LOGICAL = ["clinical", "pharmacy", "billing", "shared_learnings", "guidelines"]


def scoped_tables(admission_id: str) -> dict[str, list[dict]]:
    """Tables holding only this admission's patient, admissions up to this one, plus the drugs catalog."""
    ds, _ = generate()
    tables = ds.tables()
    adm = next(a for a in tables["admissions"] if a["id"] == admission_id)
    pid = adm["patient_id"]
    ids = {a["id"] for a in tables["admissions"] if a["patient_id"] == pid and a["seq"] <= adm["seq"]}
    out = {
        "patients": [p for p in tables["patients"] if p["id"] == pid],
        "admissions": [a for a in tables["admissions"] if a["id"] in ids],
        "drugs": tables["drugs"],
        "allergies": [r for r in tables["allergies"] if r["patient_id"] == pid and r["recorded_in"] in ids],
    }
    for t in ("home_meds", "inpatient_orders", "labs", "procedures", "notes"):
        out[t] = [r for r in tables[t] if r["admission_id"] in ids]
    return out


class RoleEnv:
    def __init__(self, tmp_path, fake: FakeMeko, ops: MekoOps, ids: dict, log: EventLog, medb: SQLiteMedDB):
        self.tmp_path, self.fake, self.ops, self.ids, self.log, self.medb = tmp_path, fake, ops, ids, log, medb

    def ctx(self, role, admission_id="A08", shared_enabled=True) -> AgentContext:
        dp = self.ids[HOME_DATAPACK[role]]
        conv = (dp, self.ops.start_conversation(dp, f"t/{role}", agent_id=role))
        meko = GuardedMeko(self.ops, role, self.ids, self.log, conversation=conv, shared_enabled=shared_enabled)
        return AgentContext(role=role, admission_id=admission_id, conversation=conv, meko=meko,
                            db=self.medb.for_role(role), log=self.log, queue=MemoryQueue(self.ops, self.log))


@pytest.fixture
def role_env(tmp_path):
    fake = FakeMeko()
    client = MekoClient("http://fake/mcp", None, transport=fake.transport())
    ops = MekoOps(client, registry_path=tmp_path / "kb.json", sleep=lambda s: None,
                  http=httpx.Client(transport=fake.transport()))
    ids = {n: ops.ensure_datapack(n) for n in LOGICAL}
    log = EventLog(tmp_path / "events.jsonl")
    medb = SQLiteMedDB(tmp_path / "med.sqlite")
    medb.load(scoped_tables("A08"))  # A08 is a readmission of A02's patient
    return RoleEnv(tmp_path, fake, ops, ids, log, medb)


def assert_strict(schema: dict) -> None:
    """Strict tool-schema rules: every object closed and fully required; no type lists or unions
    (except the documented ``anyOf`` string-or-null form)."""
    def walk(node, path="$"):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False, f"{path}: additionalProperties must be false"
                assert set(node.get("required", [])) == set(node.get("properties", {})), \
                    f"{path}: every property must be required"
            assert not isinstance(node.get("type"), list), f"{path}: type arrays are not allowed"
            if "anyOf" in node:
                assert node["anyOf"] == [{"type": "string"}, {"type": "null"}], f"{path}: unions are not allowed"
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    assert schema.get("type") == "object"
    walk(schema)
