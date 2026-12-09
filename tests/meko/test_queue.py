import time

from handover.events import EventLog
from handover.meko.client import MekoClient
from handover.meko.fake import FakeMeko
from handover.meko.queue import MemoryQueue
from handover.meko.ops import MekoOps


def setup(tmp_path, **kw):
    fake = FakeMeko(**kw)
    ops = MekoOps(MekoClient("http://fake/mcp", None, transport=fake.transport()))
    dp = ops.ensure_datapack("c")
    conv = ops.start_conversation(dp, "t", "agent")
    log = EventLog(tmp_path / "e.jsonl")
    return fake, ops, dp, conv, log


def kinds(log):
    return [e["kind"] for e in log.events()]


def test_queue_logs_added(tmp_path):
    fake, ops, dp, conv, log = setup(tmp_path)
    q = MemoryQueue(ops, log)
    q.submit(dp, conv, "fact one", {})
    q.drain()
    assert "memory_added" in kinds(log)
    assert len(fake.memories) == 1


def test_queue_does_not_block_and_logs_empty(tmp_path):
    fake, ops, dp, conv, log = setup(tmp_path, memory_add_delay=0.2, memory_add_empty=True)
    q = MemoryQueue(ops, log)
    t = time.monotonic()
    q.submit(dp, conv, "fact", {})
    assert time.monotonic() - t < 0.1
    q.drain()
    assert "memory_empty" in kinds(log)


def test_queue_times_out(tmp_path):
    fake, ops, dp, conv, log = setup(tmp_path, memory_add_delay=0.5)
    q = MemoryQueue(ops, log, timeout_s=0.1)
    q.submit(dp, conv, "fact", {})
    q.drain()
    assert "memory_timeout" in kinds(log)


def test_queue_forwards_agent_id(tmp_path):
    fake, ops, dp, conv, log = setup(tmp_path)
    q = MemoryQueue(ops, log)
    q.submit(dp, conv, "fact", {}, agent_id="agent")
    q.submit(dp, conv, "fact two", {})
    q.drain()
    adds = [a for n, a in fake.calls if n == "memory_add"]
    assert adds[0]["agent_id"] == "agent"
    assert "agent_id" not in adds[1]
