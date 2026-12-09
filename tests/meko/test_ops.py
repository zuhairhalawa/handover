import hashlib
import json

import httpx
import pytest

from handover.meko import ops as ops_mod
from handover.meko.client import MekoClient, MekoError
from handover.meko.fake import FakeMeko
from handover.meko.ops import MekoOps


def make(fake=None, tmp_path=None, **ops_kw):
    fake = fake or FakeMeko()
    client = MekoClient("http://fake/mcp", None, transport=fake.transport())
    ops_kw.setdefault("registry_path", (tmp_path or _TMP) / "kb_registry.json")
    ops_kw.setdefault("http", httpx.Client(transport=fake.transport()))
    ops_kw.setdefault("sleep", lambda s: None)
    return fake, MekoOps(client, **ops_kw)


@pytest.fixture(autouse=True)
def _tmp(tmp_path):
    global _TMP
    _TMP = tmp_path


def names(fake):
    return [c for c, _ in fake.calls]


def test_ensure_datapack_is_idempotent_and_matches_datapack_name():
    fake, ops = make()
    a = ops.ensure_datapack("clinical")
    b = ops.ensure_datapack("clinical")
    assert a == b and names(fake).count("datapack_create") == 1
    assert fake.datapacks["clinical"] == a


def test_control_conversation_is_created_lazily_once():
    fake, ops = make()
    assert names(fake) == []
    ops.ensure_datapack("a")
    ops.ensure_datapack("b")
    creates = [a for c, a in fake.calls if c == "conversation_create"]
    assert len(creates) == 1
    assert creates[0] == {"title": "handover-control", "agent_id": "handover"}


def test_every_tool_call_carries_a_conversation_id_except_conversation_create():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ops.add_memory(dp, conv, "a fact", {})
    ops.list_memories(dp)
    for tool, args in fake.calls:
        if tool != "conversation_create":
            assert args.get("conversation_id"), tool


def test_missing_conversation_id_yields_the_real_error_shape():
    fake, ops = make()
    with pytest.raises(MekoError, match="conversation_id_required"):
        ops._call("datapack_list")


def test_datapack_list_that_is_not_a_list_raises_and_never_creates():
    fake, ops = make()
    fake.fail_with = {"surprise": True}
    with pytest.raises(MekoError, match="unexpected result shape"):
        ops.ensure_datapack("x")
    assert "datapack_create" not in names(fake)


def test_datapack_list_wrapped_in_result_is_read_and_never_creates_a_second_copy():
    # Meko Cloud began answering {"result": [...]} for datapack_list on 8 Dec 2026.
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    fake.fail_with = {"result": [{"datapack_id": dp, "datapack_name": "clinical"}]}
    assert ops.list_datapacks() == [{"datapack_id": dp, "datapack_name": "clinical"}]
    assert ops.ensure_datapack("clinical") == dp
    assert names(fake).count("datapack_create") == 1


def test_any_reply_wrapped_in_result_is_unwrapped():
    fake, ops = make()
    fake.fail_with = {"result": [{"id": "c1", "name": "showcase-meddb"}]}
    assert ops._call("amp_cluster_list", conversation_id="c") == [{"id": "c1", "name": "showcase-meddb"}]
    fake.fail_with = {"result": [], "more": True}  # an object with other keys is left alone
    assert ops._call("amp_cluster_list", conversation_id="c") == {"result": [], "more": True}


def test_search_returns_bands_and_sources():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ops.upload_knowledge(dp, "kb1", "Document: kb1\nwarfarin ibuprofen bleeding", {})
    res = ops.search(dp, conv, "warfarin ibuprofen")
    assert res.match_quality == "high"
    assert res.hits and res.hits[0].source == "knowledge"
    assert res.hits[0].score == 1.0
    assert res.hits[0].metadata["document_id"]
    low = ops.search(dp, conv, "zebra giraffe warfarin elephant")
    assert low.match_quality == "low"


def test_search_reports_no_band_when_meko_returns_none():
    # Local Meko returns scores but no match_quality; we must not invent "low" next to a strong hit.
    fake, ops = make()
    fake.omit_band = True
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ops.upload_knowledge(dp, "kb1", "Document: kb1\nwarfarin ibuprofen bleeding", {})
    res = ops.search(dp, conv, "warfarin ibuprofen")
    assert res.hits[0].score == 1.0
    assert res.match_quality is None


def test_search_reports_no_band_for_an_unknown_value():
    ops = stub_ops({"context_search": {
        "results": {"knowledge_base": [], "memory": [], "conversation": {"hits": []}},
        "match_quality": "superb", "agent_hint": "",
    }})
    assert ops.search("dp", "c", "q").match_quality is None


def test_search_sources_memory_and_conversation():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ops.add_memory(dp, conv, "patient allergic penicillin", {"k": 1})
    ops.add_message(dp, conv, "agent", "hello cardiology", "ok")
    res = ops.search(dp, conv, "patient allergic penicillin")
    assert {h.source for h in res.hits} >= {"memory"}
    res2 = ops.search(dp, conv, "hello cardiology")
    assert "conversation" in {h.source for h in res2.hits}


def test_search_requires_conversation_id():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    with pytest.raises(MekoError):
        ops.search(dp, "", "warfarin")


def test_search_without_results_wrapper_raises():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    fake.fail_with = {"memory": [], "knowledge_base": [], "match_quality": "low"}
    with pytest.raises(MekoError, match="unexpected result shape"):
        ops.search(dp, conv, "q")


def test_artifact_roundtrip_hash_is_sha256():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    h = ops.put_artifact(dp, conv, "a.txt", b"hello", "text/plain")
    assert h == hashlib.sha256(b"hello").hexdigest()
    assert fake.artifacts[h]["content"] == b"hello"


# -- knowledge ---------------------------------------------------------------
def test_upload_knowledge_presigned_flow_polls_and_registers():
    fake, ops = make(FakeMeko(kb_index_polls=2))
    dp = ops.ensure_datapack("clinical")
    doc = ops.upload_knowledge(dp, "guide.md", "Document: guide.md\nwarfarin ibuprofen bleeding", {"a": 1})
    req = dict(fake.calls)["knowledgebase_upload_document"]
    body = b"Document: guide.md\nwarfarin ibuprofen bleeding"
    assert req["filename"] == "guide.md"
    assert req["size"] == len(body)
    assert req["content_hash"] == hashlib.sha256(body).hexdigest()
    assert req["datapack_id"] == dp and req["conversation_id"]
    assert len(fake.s3_posts) == 1 and fake.s3_posts[0]["bytes"] == body
    assert names(fake).count("knowledgebase_document_status") == 3
    assert fake.knowledge[doc]["name"] == "guide.md"
    assert ops.list_knowledge(dp)[0]["id"] == doc


def test_upload_knowledge_adds_extension_when_name_has_none():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    ops.upload_knowledge(dp, "kb1", "Document: kb1\ntext here", {})
    assert dict(fake.calls)["knowledgebase_upload_document"]["filename"] == "kb1.txt"
    assert ops.list_knowledge(dp)[0]["name"] == "kb1"


def test_upload_knowledge_is_idempotent_across_instances(tmp_path):
    fake, ops = make(tmp_path=tmp_path)
    dp = ops.ensure_datapack("clinical")
    d1 = ops.upload_knowledge(dp, "n", "Document: n\nsame text", {})
    fake.calls.clear()
    _, ops2 = make(fake, tmp_path=tmp_path)
    d2 = ops2.upload_knowledge(dp, "n", "Document: n\nsame text", {})
    assert d1 == d2 and fake.calls == [] and len(fake.s3_posts) == 1
    assert [d["id"] for d in ops2.list_knowledge(dp)] == [d1]


def test_changed_content_replaces_the_old_document():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    d1 = ops.upload_knowledge(dp, "n", "Document: n\nfirst text", {})
    d2 = ops.upload_knowledge(dp, "n", "Document: n\nsecond text", {})
    assert d1 != d2 and d1 not in fake.knowledge and d2 in fake.knowledge
    assert [d["id"] for d in ops.list_knowledge(dp)] == [d2]


def test_already_uploaded_skips_the_s3_post():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    ops.upload_knowledge(dp, "n", "Document: n\ndup text", {})
    _, other = make(fake, tmp_path=_TMP / "other")  # empty registry, same server
    doc = other.upload_knowledge(dp, "n", "Document: n\ndup text", {})
    assert len(fake.s3_posts) == 1 and doc in fake.knowledge


def test_index_timeout_raises(tmp_path):
    fake, ops = make(FakeMeko(kb_index_polls=10**6), poll_interval=10.0, poll_timeout=300.0)
    dp = ops.ensure_datapack("clinical")
    with pytest.raises(MekoError, match="timed out"):
        ops.upload_knowledge(dp, "n", "Document: n\ntext", {})
    assert names(fake).count("knowledgebase_document_status") <= 32
    assert ops.list_knowledge(dp) == []


def test_index_failure_raises():
    fake, ops = make(FakeMeko(kb_fail=True))
    dp = ops.ensure_datapack("clinical")
    with pytest.raises(MekoError, match="failed"):
        ops.upload_knowledge(dp, "n", "Document: n\ntext", {})
    assert ops.list_knowledge(dp) == []


def test_s3_rejection_raises():
    fake, ops = make(FakeMeko(s3_status=403))
    dp = ops.ensure_datapack("clinical")
    with pytest.raises(MekoError, match="403"):
        ops.upload_knowledge(dp, "n", "Document: n\ntext", {})


def test_poll_sleeps_use_the_injected_sleep():
    slept = []
    fake, ops = make(FakeMeko(kb_index_polls=2), sleep=slept.append)
    dp = ops.ensure_datapack("clinical")
    ops.upload_knowledge(dp, "n", "Document: n\ntext", {})
    assert slept == [10.0, 10.0]


def test_delete_knowledge_uses_document_id_and_updates_registry():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    doc = ops.upload_knowledge(dp, "n", "Document: n\ntext", {})
    ops.delete_knowledge(dp, doc)
    sent = dict(fake.calls)["knowledgebase_delete_document"]
    assert sent["document_id"] == doc and sent["datapack_id"] == dp and sent["conversation_id"]
    assert ops.list_knowledge(dp) == [] and doc not in fake.knowledge


# -- memory ------------------------------------------------------------------
def test_add_memory_sends_metadata_as_json_string():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ids = ops.add_memory(dp, conv, "heparin dose rule", {"k": 1})
    assert ids
    sent = dict(fake.calls)["memory_add"]
    assert json.loads(sent["metadata"]) == {"k": 1}


def test_list_memories_pages_through_all_pages(monkeypatch):
    monkeypatch.setattr(ops_mod, "MEMORY_PAGE_SIZE", 2)
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    for i in range(5):
        ops.add_memory(dp, conv, f"fact {i}", {})
    mems = ops.list_memories(dp)
    assert len(mems) == 5
    assert [a["page"] for c, a in fake.calls if c == "memory_get_all"] == [1, 2, 3]


def test_promote_turns_memory_into_knowledge():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ids = ops.add_memory(dp, conv, "heparin dose rule", {})
    assert ids and len(ops.list_memories(dp)) == 1
    ops.promote_memories(dp, ids)
    assert any("heparin" in d["text"] for d in fake.knowledge.values())
    assert ops.list_memories(dp) == []
    assert dict(fake.calls)["memory_promote"]["conversation_id"]


def test_track_tokens_sums_and_get_conversation():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ops.add_message(dp, conv, "agent", "in", "out", reasoning="r", plan="p", metadata={"x": 1}, seed="s1")
    ops.track_tokens(conv, "step", "m", 10, 5)
    args = dict(fake.calls)["track_token_usage"]
    assert args["total_tokens"] == 15
    added = dict(fake.calls)["conversation_add_message"]
    assert added["plan"] == ["p"] and json.loads(added["metadata"]) == {"x": 1}
    got = ops.get_conversation(dp, conv, "agent")
    assert len(got["messages"]) == 1


def test_error_key_with_is_error_false_raises():
    fake, ops = make()
    fake.fail_with = {"error": "boom", "detail": "bad"}
    with pytest.raises(MekoError) as e:
        ops.start_conversation("dp", "t", "agent")
    assert "boom" in str(e.value) and e.value.tool == "conversation_create"


# -- result-shape carry-ins -----------------------------------------------------
def stub_ops(payloads: dict, tmp_path=None):
    """MekoOps over a transport answering each tool with a fixed payload (real {"result": json} wrapping)."""
    payloads = {"conversation_create": {"id": "ctl"}, **payloads}

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        m, rid = body.get("method"), body.get("id")
        if m == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": {}})
        if m == "notifications/initialized":
            return httpx.Response(202)
        payload = payloads[body["params"]["name"]]
        sc = {"result": json.dumps(payload)}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": {"structuredContent": sc}})

    return MekoOps(
        MekoClient("http://stub/mcp", None, transport=httpx.MockTransport(handle)),
        registry_path=_TMP / "stub_registry.json",
    )


def test_missing_keys_raise_mekoerror_not_keyerror():
    ops = stub_ops({
        "datapack_list": [],
        "datapack_create": {"nope": 1},
        "conversation_create": {"nope": 1},
    })
    for call in (lambda: ops.ensure_datapack("x"), lambda: ops.start_conversation("dp", "t", "agent")):
        with pytest.raises(MekoError, match="unexpected result shape"):
            call()


def test_datapack_listing_without_id_raises_mekoerror():
    ops = stub_ops({"datapack_list": [{"datapack_name": "x"}]})
    with pytest.raises(MekoError, match="unexpected result shape"):
        ops.ensure_datapack("x")


def test_add_memory_skips_results_without_an_id():
    ops = stub_ops({"memory_add": {"results": [{"text": "no id"}, {"id": "m1"}, "m2"]}})
    assert ops.add_memory("dp", "c", "t", {}) == ["m1", "m2"]


def test_put_artifact_requires_server_content_hash():
    ops = stub_ops({"artifact_put": {"ok": True}})
    with pytest.raises(MekoError, match="content_hash"):
        ops.put_artifact("dp", "c", "f.txt", b"hi", "text/plain")


def test_hit_field_names_are_mapped_tolerantly():
    ops = stub_ops({"context_search": {
        "results": {
            "knowledge_base": [{"chunk_id": "k1", "document_id": "d1", "chunk_text": "kb text", "score": 0.9}],
            "memory": [{"id": "m1", "memory": "mem text", "score": 0.5}],
            "conversation": {"hits": [{"id": "c1", "content": "conv text", "relevance": 0.4}], "thread": []},
        },
        "match_quality": "mid", "agent_hint": "h",
    }})
    res = ops.search("dp", "c", "q")
    by = {h.source: h for h in res.hits}
    assert by["knowledge"].id == "k1" and by["knowledge"].text == "kb text" and by["knowledge"].score == 0.9
    assert by["memory"].text == "mem text" and by["conversation"].score == 0.4
    assert res.match_quality == "mid" and res.agent_hint == "h"


# -- fix round 1 ---------------------------------------------------------------
def test_ensure_datapack_refuses_listing_without_datapack_name():
    ops = stub_ops({"datapack_list": [{"name": "x"}]})  # no datapack_create payload: calling it would blow up
    with pytest.raises(MekoError, match="no datapack_name.*'name'"):
        ops.ensure_datapack("x")


def test_already_uploaded_still_waits_for_indexing_and_registers_a_uuid():
    import uuid

    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    ops.upload_knowledge(dp, "n", "Document: n\ndup text", {})
    other_fake_ops = make(fake, tmp_path=_TMP / "other", sleep=lambda s: None)[1]
    n_status = names(fake).count("knowledgebase_document_status")
    doc = other_fake_ops.upload_knowledge(dp, "n", "Document: n\ndup text", {})
    assert names(fake).count("knowledgebase_document_status") == n_status + 1
    uuid.UUID(doc)
    assert other_fake_ops.list_knowledge(dp)[0]["key"].startswith("kb/")


def test_document_id_comes_from_one_knowledgebase_search():
    import uuid

    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    text = "Document: n\n" + "warfarin " * 60
    doc = ops.upload_knowledge(dp, "n", text, {})
    uuid.UUID(doc)
    searches = [a for c, a in fake.calls if c == "knowledgebase_search"]
    assert len(searches) == 1 and searches[0]["query"] == text[:200] and searches[0]["datapack_id"] == dp
    assert searches[0]["conversation_id"] == ops.control_conversation


@pytest.mark.parametrize("search_payload", [{"results": []}, {"results": [{"document_id": "kb/some/key"}]}])
def test_missing_or_non_uuid_document_id_raises_and_registers_nothing(search_payload):
    ops = stub_ops({
        "knowledgebase_upload_document": {"already_uploaded": True, "url": "", "fields": {}, "key": "k"},
        "knowledgebase_document_status": {"state": "completed"},
        "knowledgebase_search": search_payload,
    })
    with pytest.raises(MekoError, match="document_id"):
        ops.upload_knowledge("dp", "n", "Document: n\ntext", {})
    assert ops.list_knowledge("dp") == []


@pytest.mark.parametrize("status", [{}, {"state": ""}, {"state": "banana"}, {"status": "completed"}])
def test_unknown_or_missing_state_raises_at_once(status):
    ops = stub_ops({
        "knowledgebase_upload_document": {"already_uploaded": True, "url": "", "fields": {}, "key": "k"},
        "knowledgebase_document_status": status,
    })
    with pytest.raises(MekoError, match="unexpected result shape"):
        ops.upload_knowledge("dp", "n", "Document: n\ntext", {})


def test_knowledge_hit_fields_map_text_score_and_metadata():
    ops = stub_ops({"context_search": {
        "results": {
            "knowledge_base": [
                {"id": "k1", "chunk_text": "kb one", "document_id": "d1", "metadata_filters": {}, "distance": 0.2,
                 "match_type": "hybrid", "rank": 3.0, "rerank_score": 0.91},
                {"id": "k2", "chunk_text": "kb two", "document_id": "d2", "distance": 0.25, "match_type": "semantic"},
                {"id": "k3", "chunk_text": "kb far", "document_id": "d3", "distance": 1.7},
            ],
            "memory": [], "conversation": {"hits": [], "thread": []},
        },
        "match_quality": "high", "agent_hint": "",
    }})
    h1, h2, h3 = ops.search("dp", "c", "q").hits
    assert (h1.id, h1.text, h1.score) == ("k1", "kb one", 0.91)
    assert h1.metadata == {"document_id": "d1", "match_type": "hybrid"}
    assert h2.score == pytest.approx(0.75) and h3.score == 0.0


def test_hits_with_no_text_raise_instead_of_looking_empty():
    ops = stub_ops({"context_search": {
        "results": {"knowledge_base": [{"id": "k1", "mystery": "x"}], "memory": [], "conversation": {"hits": []}},
        "match_quality": "low", "agent_hint": "",
    }})
    with pytest.raises(MekoError, match="no text"):
        ops.search("dp", "c", "q")


def test_conversation_ownership_is_enforced_with_the_real_error():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "triage")
    ops.add_message(dp, conv, "triage", "in", "out")
    with pytest.raises(MekoError, match="agent_id_mismatch"):
        ops.add_message(dp, conv, "pharmacy", "in", "out")
    with pytest.raises(MekoError, match="agent_id_mismatch"):
        ops.get_conversation(dp, conv, "pharmacy")
    assert len(ops.get_conversation(dp, conv, "triage")["messages"]) == 1


def test_start_conversation_titles_by_session_and_lists_by_title_prefix(monkeypatch):
    monkeypatch.setattr(ops_mod, "CONVERSATION_PAGE_SIZE", 2)
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    a = ops.start_conversation(dp, "ignored", "triage", session_id="A01")
    ops.start_conversation(dp, "ignored", "pharmacy", session_id="A01")
    ops.start_conversation(dp, "ignored", "triage", session_id="A02")
    ops.start_conversation(dp, "plain", "triage")
    creates = [x for c, x in fake.calls if c == "conversation_create" and x.get("datapack_id") == dp]
    assert creates[0] == {"datapack_id": dp, "title": "A01/triage", "agent_id": "triage", "session_id": "A01/triage"}
    assert creates[3]["title"] == "plain" and "session_id" not in creates[3]
    rows = ops.list_conversations(dp)
    assert len(rows) == 4
    assert [x["offset"] for c, x in fake.calls if c == "conversation_list"] == [0, 2]
    mine = ops.list_conversations(dp, session_id="A01")
    assert [c["title"] for c in mine] == ["A01/pharmacy", "A01/triage"] and a in {c["id"] for c in mine}
    assert ops.list_conversations(dp, session_id="A0") == []  # "A0/" must not match "A01/..."
    assert not any({"user_id", "user_email_id"} & set(r) for r in rows)
    assert "synthetic@example.invalid" not in json.dumps(rows)


def test_control_conversation_calls_use_the_control_agent_id():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    ops.upload_knowledge(dp, "n", "Document: n\ntext", {})
    ops.list_memories(dp)
    for tool in ("knowledgebase_upload_document", "knowledgebase_document_status", "knowledgebase_search", "memory_get_all"):
        args = [a for c, a in fake.calls if c == tool]
        assert args and all(a["agent_id"] == "handover" for a in args), tool


def test_list_memories_strips_personal_fields_and_maps_text_from_data():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    conv = ops.start_conversation(dp, "t", "agent")
    ops.add_memory(dp, conv, "heparin dose rule", {})
    raw = dict(fake.calls)["conversation_create"]  # sanity: fake really returns personal fields
    row = fake._tool_memory_get_all(conversation_id="c", datapack_id=dp)["memories"][0]
    assert {"user_id", "user_name", "user_email"} <= set(row)
    (mem,) = ops.list_memories(dp)
    assert not ({"user_id", "user_name", "user_email"} & set(mem))
    assert mem["text"] == "heparin dose rule" and mem["data"] == "heparin dose rule" and mem["is_mine"] is True
    assert "synthetic@example.invalid" not in json.dumps(mem)


def test_delete_rejects_a_non_uuid_id_with_the_real_error():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    with pytest.raises(MekoError, match="invalid_document_id"):
        ops.delete_knowledge(dp, "kb/some/key")


def test_document_id_lookup_skips_promoted_memory_hits():
    import uuid

    real = str(uuid.uuid4())
    ops = stub_ops({
        "knowledgebase_upload_document": {"already_uploaded": True, "url": "", "fields": {}, "key": "k"},
        "knowledgebase_document_status": {"state": "completed"},
        "knowledgebase_search": {"count": 2, "results": [
            {"id": "m", "chunk_text": "a memory", "document_id": str(uuid.uuid4()),
             "metadata_filters": {"source": "memory", "memory_id": "mem-1"}},
            {"id": "d", "chunk_text": "Document: n\nthe doc", "document_id": real, "metadata_filters": {}},
        ]},
    })
    assert ops.upload_knowledge("dp", "n", "Document: n\ntext", {}) == real


def test_document_id_lookup_raises_when_only_memory_hits():
    import uuid

    ops = stub_ops({
        "knowledgebase_upload_document": {"already_uploaded": True, "url": "", "fields": {}, "key": "k"},
        "knowledgebase_document_status": {"state": "completed"},
        "knowledgebase_search": {"count": 1, "results": [
            {"id": "m", "chunk_text": "a memory", "document_id": str(uuid.uuid4()),
             "metadata_filters": {"source": "memory", "memory_id": "mem-1"}},
        ]},
    })
    with pytest.raises(MekoError, match="document_id"):
        ops.upload_knowledge("dp", "n", "Document: n\ntext", {})
    assert ops.list_knowledge("dp") == []


def test_agent_id_is_forwarded_when_given_and_omitted_otherwise():
    fake, ops = make()
    dp = ops.ensure_datapack("d")
    conv = ops.start_conversation(dp, "t", agent_id="intake")
    ops.add_memory(dp, conv, "m", {})
    ops.search(dp, conv, "m")
    ops.put_artifact(dp, conv, "a.txt", b"x", "text/plain")
    for tool in ("memory_add", "context_search", "artifact_put"):
        assert "agent_id" not in [a for c, a in fake.calls if c == tool][-1]
    ids = ops.add_memory(dp, conv, "m2", {}, agent_id="intake")
    ops.search(dp, conv, "m2", agent_id="intake")
    ops.put_artifact(dp, conv, "b.txt", b"x", "text/plain", agent_id="intake")
    ops.promote_memories(dp, ids, agent_id="intake")
    for tool in ("memory_add", "context_search", "artifact_put", "memory_promote"):
        assert [a for c, a in fake.calls if c == tool][-1]["agent_id"] == "intake"


def test_fake_conversation_lives_in_one_datapack():
    fake, ops = make()
    a, b = ops.ensure_datapack("a"), ops.ensure_datapack("b")
    conv = ops.start_conversation(a, "t", agent_id="x")
    ops.add_message(a, conv, "x", "i", "o")
    with pytest.raises(MekoError, match="agent_id_mismatch"):
        ops.add_message(b, conv, "x", "i", "o")


# -- final fix wave: no blind retry of creates, S3 transport errors --------------------------------

def _busy_once(fake, tool):
    """A transport answering HTTP 429 to the first tools/call of ``tool`` (after it reached the fake)."""
    seen = {"n": 0}

    def handle(req):
        resp = fake._handle(req)
        if req.url.host != "fake-s3.example":
            body = json.loads(req.content)
            if body.get("method") == "tools/call" and body["params"]["name"] == tool and seen["n"] == 0:
                seen["n"] += 1
                return httpx.Response(429, text="slow down")
        return resp

    return httpx.MockTransport(handle)


@pytest.mark.parametrize("tool", ["datapack_create", "conversation_create"])
def test_creates_are_not_retried_on_429(tool):
    fake = FakeMeko()
    ops = MekoOps(MekoClient("http://fake/mcp", None, transport=_busy_once(fake, tool), sleep=lambda s: None),
                  registry_path=_TMP / "kb.json", sleep=lambda s: None)
    with pytest.raises(MekoError) as e:
        if tool == "datapack_create":
            ops.control_conversation  # noqa: B018 - created first, outside the 429
            ops.ensure_datapack("clinical")
        else:
            ops.start_conversation("dp", "t", agent_id="intake")
    assert "429" in str(e.value) and names(fake).count(tool) == 1


def test_s3_transport_error_is_a_meko_error():
    def s3_down(req):
        raise httpx.ConnectError("s3 unreachable")

    fake, ops = make(http=httpx.Client(transport=httpx.MockTransport(s3_down)))
    dp = ops.ensure_datapack("guidelines")
    with pytest.raises(MekoError) as e:
        ops.upload_knowledge(dp, "g1", "Document: g1\nDocument: g1\nwarfarin text\n", {})
    assert e.value.tool == "knowledge_upload" and "ConnectError" in str(e.value)
    assert ops.list_knowledge(dp) == []


def test_document_id_needs_a_hit_starting_with_its_document_line():
    import uuid

    other, mine = str(uuid.uuid4()), str(uuid.uuid4())
    ops = stub_ops({
        "knowledgebase_upload_document": {"already_uploaded": True, "url": "", "fields": {}, "key": "k"},
        "knowledgebase_document_status": {"state": "completed"},
        "knowledgebase_search": {"results": [
            {"id": "a", "chunk_text": "Document: n-old\nsimilar text", "document_id": other},  # another document
            {"id": "b", "chunk_text": "text that mentions Document: n inside", "document_id": other},
            {"id": "c", "chunk_text": "Document: n\ntext", "document_id": mine},
        ]},
    })
    assert ops.upload_knowledge("dp", "n", "Document: n\ntext", {}) == mine


def test_no_matching_document_line_raises_and_registers_nothing():
    import uuid

    ops = stub_ops({
        "knowledgebase_upload_document": {"already_uploaded": True, "url": "", "fields": {}, "key": "k"},
        "knowledgebase_document_status": {"state": "completed"},
        "knowledgebase_search": {"results": [
            {"id": "a", "chunk_text": "Document: other\ntext", "document_id": str(uuid.uuid4())}]},
    })
    with pytest.raises(MekoError, match="Document: n"):
        ops.upload_knowledge("dp", "n", "Document: n\ntext", {})
    assert ops.list_knowledge("dp") == []


def test_agents_sharing_a_patient_session_get_their_own_conversations():
    # Local Meko returns the same conversation for a repeated session_id, refused to any other agent.
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    a = ops.start_conversation(dp, "x", agent_id="intake", session_id="r1/shared/A01")
    b = ops.start_conversation(dp, "x", agent_id="discharge", session_id="r1/shared/A01")
    assert a != b
    assert sorted(r["title"] for r in ops.list_conversations(dp, session_id="r1/shared/A01")) == [
        "r1/shared/A01/discharge", "r1/shared/A01/intake"]


def test_fake_refuses_a_repeated_session_to_another_agent():
    fake, ops = make()
    dp = ops.ensure_datapack("clinical")
    ops._dict("conversation_create", datapack_id=dp, title="t", agent_id="intake", session_id="s")
    with pytest.raises(MekoError, match="agent_id_mismatch"):
        ops._dict("conversation_create", datapack_id=dp, title="t", agent_id="discharge", session_id="s")
