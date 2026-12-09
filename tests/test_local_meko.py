"""Opt-in: seed and run one patient against a local Meko server. Synthetic data.

Skipped unless HANDOVER_LOCAL_MEKO_URL is set (for example http://127.0.0.1:7777/mcp). The model is a
ScriptedModel, so no model server is needed. Never point this at Meko Cloud: it creates datapacks.
"""
from __future__ import annotations

import os
import uuid

import pytest

from handover import pipeline as P
from handover.config import CLOUD_HOST
from handover.data.generate import generate
from handover.events import EventLog
from handover.learning import Ledger, ScriptedReviewer
from handover.meko.client import MekoClient
from handover.meko.ops import MekoOps
from handover.meko.queue import MemoryQueue
from handover.pipeline_scope import sqlite_scoper
from tests.test_pipeline import plain

URL = os.environ.get("HANDOVER_LOCAL_MEKO_URL", "")

pytestmark = [
    pytest.mark.local_meko,
    pytest.mark.skipif(not URL, reason="HANDOVER_LOCAL_MEKO_URL not set"),
]


def test_seed_and_one_patient_on_local_meko(tmp_path):
    assert CLOUD_HOST not in URL, "local Meko only: this test creates datapacks"
    client = MekoClient(URL, os.environ.get("HANDOVER_LOCAL_MEKO_TOKEN") or None)
    ops = MekoOps(client, registry_path=tmp_path / "kb.json", amp_state_path=tmp_path / "amp.json")
    dataset, _ = generate()
    run_id = f"lt{uuid.uuid4().hex[:8]}"
    ids = P.seed(ops, None, dataset, P.arm_prefix(run_id, "shared"))
    assert set(ids) == set(P.LOGICAL)
    log = EventLog(tmp_path / "events.jsonl")
    env = P.RunEnv(
        run_id=run_id, arm="shared", ops=ops, billing_ops=None, ids=ids,
        scoped_db=sqlite_scoper(dataset.tables(), tmp_path / "db"), model=plain(1),
        reviewer=ScriptedReviewer(set(P.guideline_docs())), ledger=Ledger(tmp_path / "ledger.json"), log=log,
        queue=MemoryQueue(ops, log), out_dir=tmp_path / "out",
    )
    res = P.run_patient("A01", env)
    assert res.status == "ok", [e for e in log.events() if e["kind"] in ("patient_failed", "final_message_failed")]
    assert [s.role for s in res.stages] == ["intake", "pharmacist", "discharge", "billing"]
    session = env.session_id("A01")
    titles = {r.get("title") for r in ops.list_conversations(ids["clinical"], session_id=session)}
    assert f"{session}/intake" in titles
