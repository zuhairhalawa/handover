import pytest

from handover.access import HOME_DATAPACK, POLICY, AccessDenied, GuardedMeko
from handover.events import EventLog
from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.ops import MekoOps

LOGICAL = ["clinical", "pharmacy", "billing", "shared_learnings", "guidelines"]


class Env:
    pass


class _Fake(FakeMeko):
    def last_message(self, conv):
        return self.messages[conv[1]][-1]


@pytest.fixture
def env(tmp_path):
    e = Env()
    e.fake = _Fake()
    client = MekoClient("http://fake/mcp", None, transport=e.fake.transport())
    e.ops = MekoOps(client, registry_path=tmp_path / "kb.json", sleep=lambda s: None)
    e.ids = {n: e.ops.ensure_datapack(n) for n in LOGICAL}
    e.log = EventLog(tmp_path / "events.jsonl")
    e.tmp = tmp_path
    return e


def conv_for(env, role):
    dp = env.ids[HOME_DATAPACK[role]]
    cid = env.ops.start_conversation(dp, f"t/{role}", agent_id=role)
    return (dp, cid)


def guard(env, role, **kw):
    return GuardedMeko(env.ops, role, env.ids, env.log, conversation=conv_for(env, role), **kw)


def test_billing_cannot_read_clinical(env):
    g = guard(env, "billing")
    with pytest.raises(AccessDenied):
        g.search("clinical", "discharge note")
    ev = env.log.events()[-1]
    assert ev["kind"] == "access_denied"
    assert (ev["role"], ev["action"], ev["datapack"]) == ("billing", "read", "clinical")
    msg = env.fake.last_message(g.conversation)
    assert msg["metadata"] is not None
    import json
    meta = json.loads(msg["metadata"])
    assert meta["refused"] is True and meta["role"] == "billing" and meta["datapack"] == "clinical"
    assert not any(c == "context_search" for c, _ in env.fake.calls)


def test_pharmacist_reads_shared_learnings(env):
    g = guard(env, "pharmacist")
    env.ops.add_memory(env.ids["shared_learnings"], g.conversation[1], "check renal dose", {})
    res = g.search("shared_learnings", "renal dose")
    assert res.hits
    name, args = [c for c in env.fake.calls if c[0] == "context_search"][-1]
    assert args["datapack_id"] == env.ids["shared_learnings"]
    assert args["agent_id"] == "pharmacist"
    assert args["conversation_id"] == g.conversation[1]


def test_isolated_arm_hides_shared_learnings(env):
    g = guard(env, "pharmacist", shared_enabled=False)
    with pytest.raises(AccessDenied):
        g.search("shared_learnings", "x")
    assert env.log.events()[-1]["kind"] == "access_denied"
    # other reads still work
    g.search("pharmacy", "x")


def test_intake_cannot_write_pharmacy(env):
    g = guard(env, "intake")
    with pytest.raises(AccessDenied) as e:
        g.add_memory("pharmacy", "note", {})
    assert e.value.action == "write" and e.value.role == "intake"
    assert not any(c == "memory_add" for c, _ in env.fake.calls)


def test_unknown_logical_name_is_denied_not_keyerror(env):
    g = guard(env, "intake")
    with pytest.raises(AccessDenied):
        g.check("read", "nonsense")
    assert env.log.events()[-1]["kind"] == "access_denied"


def test_check_returns_real_id_and_allowed_writes_pass_agent_id(env):
    g = guard(env, "intake")
    assert g.check("write", "clinical") == env.ids["clinical"]
    g.add_memory("clinical", "n", {"a": 1})
    g.add_message("in", "out", metadata={"k": 1})
    g.put_artifact("clinical", "a.txt", b"x", "text/plain")
    for tool in ("memory_add", "artifact_put", "conversation_add_message"):
        _, args = [c for c in env.fake.calls if c[0] == tool][-1]
        assert args["agent_id"] == "intake"
    assert g.ops is env.ops


def test_denied_without_conversation_still_logs_and_raises(env):
    g = GuardedMeko(env.ops, "billing", env.ids, env.log)
    with pytest.raises(AccessDenied):
        g.check("write", "clinical")
    assert env.log.events()[-1]["kind"] == "access_denied"


def test_policy_matches_brief():
    assert POLICY["billing"] == {"read": {"billing"}, "write": {"billing"}}
    assert POLICY["intake"]["write"] == {"clinical"}
    assert POLICY["pharmacist"]["write"] == {"pharmacy"}
    assert POLICY["discharge"]["read"] == {"clinical", "pharmacy", "shared_learnings", "guidelines"}


def test_add_message_writes_to_own_conversation_and_checks_home_write(env):
    g = guard(env, "pharmacist")
    g.add_message("in", "out")
    _, args = [c for c in env.fake.calls if c[0] == "conversation_add_message"][-1]
    assert args["datapack_id"] == g.conversation[0] and args["conversation_id"] == g.conversation[1]
    assert HOME_DATAPACK == {"intake": "clinical", "discharge": "clinical", "pharmacist": "pharmacy", "billing": "billing"}


def test_put_artifact_denied_for_intake_on_pharmacy(env):
    g = guard(env, "intake")
    with pytest.raises(AccessDenied):
        g.put_artifact("pharmacy", "a.txt", b"x", "text/plain")
    assert not any(c == "artifact_put" for c, _ in env.fake.calls)


def test_billing_cannot_read_shared_learnings(env):
    with pytest.raises(AccessDenied):
        guard(env, "billing").search("shared_learnings", "x")


def test_discharge_writes_clinical_not_pharmacy(env):
    g = guard(env, "discharge")
    g.add_memory("clinical", "n", {})
    with pytest.raises(AccessDenied):
        g.add_memory("pharmacy", "n", {})


def test_refusal_still_raised_when_trace_write_fails(env):
    g = guard(env, "billing")
    env.fake.fail_with = {"error": "boom"}
    with pytest.raises(AccessDenied):
        g.check("read", "clinical")
    kinds = [e["kind"] for e in env.log.events()]
    assert kinds == ["access_denied", "refusal_trace_failed"]


def test_conversation_outside_home_datapack_is_rejected(env):
    cid = env.ops.start_conversation(env.ids["pharmacy"], "t/x", agent_id="intake")
    with pytest.raises(ValueError, match="intake"):
        GuardedMeko(env.ops, "intake", env.ids, env.log, conversation=(env.ids["pharmacy"], cid))
