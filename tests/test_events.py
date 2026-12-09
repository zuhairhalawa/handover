from handover.events import EventLog


def test_eventlog_appends_numbered_lines(tmp_path):
    log = EventLog(tmp_path / "e.jsonl")
    log.record("a", x=1)
    log.record("b")
    ev = log.events()
    assert [e["seq"] for e in ev] == [1, 2] and ev[0]["x"] == 1 and "ts" in ev[0]


def test_eventlog_resumes_numbering(tmp_path):
    p = tmp_path / "e.jsonl"
    EventLog(p).record("a")
    assert EventLog(p).record("b")["seq"] == 2


def test_record_is_thread_safe(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    log = EventLog(tmp_path / "t.jsonl")

    def work(_):
        for _ in range(50):
            log.record("x")

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(work, range(8)))
    seqs = [e["seq"] for e in log.events()]
    assert sorted(seqs) == list(range(1, 401))
