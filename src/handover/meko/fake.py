"""In-memory fake of the Meko MCP server for tests (no network)."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import uuid
from email.parser import BytesParser
from email.policy import HTTP

import httpx


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _band(score: float) -> str:
    return "high" if score >= 0.75 else "mid" if score >= 0.50 else "low"


S3_HOST = "fake-s3.example"
FOREIGN_ACCOUNT = "3f2b8c1e-5d4a-4e7b-9c60-1a2b3c4d5e6f"  # a realistic account uuid; callers must never print it
_NO_CONVERSATION_NEEDED = {"conversation_create"}


class FakeMeko:
    """In-memory Meko mirroring the real Cloud names and shapes.

    Tool results are wrapped as structuredContent {"result": "<JSON string>"}; nearly every tool
    needs a conversation_id (else {"error": "conversation_id_required", ...}); datapack_list is a
    list of {datapack_id, datapack_name, ...}; conversation_create returns {"id": ...}; knowledge
    upload is presigned (POST the bytes to the returned URL, served by this same transport).
    """

    def __init__(
        self,
        memory_add_delay: float = 0.0,
        memory_add_empty: bool = False,
        kb_index_polls: int = 0,
        kb_fail: bool = False,
        s3_status: int = 204,
        strict_datapacks: bool = False,
        id_prefix: str = "",
    ):
        self.memory_add_delay = memory_add_delay
        self.memory_add_empty = memory_add_empty
        self.kb_index_polls = kb_index_polls  # status calls answering "indexing" before "indexed"
        self.kb_fail = kb_fail
        self.s3_status = s3_status
        # A second account does not know the first account's datapacks: calls naming one are refused.
        self.strict_datapacks = strict_datapacks
        self.id_prefix = id_prefix  # a second fake needs ids that differ from the first account's
        self.fail_with: dict | list | None = None  # if set, every tool call returns this payload (isError false)
        self.omit_band = False  # if set, context_search returns no match_quality, as local Meko does
        self.datapacks: dict[str, str] = {}
        self.calls: list[tuple[str, dict]] = []
        self.conversations: dict[str, dict] = {}
        self.messages: dict[str, list[dict]] = {}
        self.memories: dict[str, dict] = {}
        self.promoted: dict[str, dict] = {}
        self.knowledge: dict[str, dict] = {}
        self.pending_uploads: dict[str, dict] = {}
        self.s3_posts: list[dict] = []
        self.artifacts: dict[str, dict] = {}
        self.token_usage: list[dict] = []
        self._status_polls: dict[str, int] = {}
        self._n = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{self.id_prefix}{prefix}-{self._n}"

    def _uuid(self) -> str:
        self._n += 1
        return str(uuid.UUID(int=self._n + (1 << 64 if self.id_prefix else 0)))

    # -- JSON-RPC -------------------------------------------------------------
    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == S3_HOST:
            return self._handle_s3(request)
        body = json.loads(request.content)
        method = body.get("method")
        rid = body.get("id")
        if method == "initialize":
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18"}},
                headers={"mcp-session-id": "fake-session"},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            tools = [{"name": n[6:]} for n in dir(self) if n.startswith("_tool_")]
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}})
        if method == "tools/call":
            name = body["params"]["name"]
            args = body["params"].get("arguments", {})
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": self._call(name, args)})
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"unknown method {method}"}}
        )

    def _call(self, name: str, args: dict) -> dict:
        self.calls.append((name, args))
        if self.fail_with is not None:
            return self._ok(self.fail_with)
        fn = getattr(self, f"_tool_{name}", None)
        if fn is None:
            return self._err(f"unknown tool {name}")
        dp = args.get("datapack_id")
        if self.strict_datapacks and dp is not None and dp not in self.datapacks.values():
            return self._ok({"error": "datapack_access_denied", "detail": f"account {FOREIGN_ACCOUNT} has no access to datapack {dp}"})
        if name not in _NO_CONVERSATION_NEEDED and not args.get("conversation_id"):
            return self._ok({
                "error": "conversation_id_required",
                "detail": f"{name} needs a conversation_id (create one with conversation_create)",
            })
        try:
            return self._ok(fn(**args))
        except _ToolError as e:
            return self._err(str(e))

    @staticmethod
    def _ok(payload) -> dict:
        text = json.dumps(payload)
        return {"content": [{"type": "text", "text": text}], "structuredContent": {"result": text}}

    @staticmethod
    def _err(message: str) -> dict:
        return {"content": [{"type": "text", "text": message}], "isError": True}

    # -- fake S3 --------------------------------------------------------------
    def _handle_s3(self, request: httpx.Request) -> httpx.Response:
        if self.s3_status >= 400:
            return httpx.Response(self.s3_status, text="<Error>AccessDenied</Error>")
        raw = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content
        msg = BytesParser(policy=HTTP).parsebytes(raw)
        fields: dict[str, str] = {}
        data = b""
        for part in msg.iter_parts():
            fname = part.get_param("name", header="content-disposition")
            payload = part.get_payload(decode=True) or b""
            if fname == "file":
                data = payload
            else:
                fields[fname] = payload.decode()
        pending = self.pending_uploads.get(fields.get("key", ""))
        if pending is None:
            return httpx.Response(403, text="<Error>unknown key</Error>")
        if len(data) != pending["size"]:
            code = "EntityTooSmall" if len(data) < pending["size"] else "EntityTooLarge"
            return httpx.Response(400, text=f"<Error>{code}</Error>")
        if hashlib.sha256(data).hexdigest() != pending["content_hash"]:
            return httpx.Response(400, text="<Error>BadDigest</Error>")
        self.s3_posts.append({"key": fields["key"], "fields": fields, "bytes": data})
        pending["bytes"] = data
        return httpx.Response(204)

    # -- tools ----------------------------------------------------------------
    def _tool_datapack_list(self, **_):
        return [
            {"datapack_id": i, "datapack_name": n, "grant": "owner", "created_by_agent_id": "meko_agent"}
            for n, i in self.datapacks.items()
        ]

    def _tool_datapack_create(self, name, **_):
        if name in self.datapacks:
            raise _ToolError(f"datapack {name} exists")
        self.datapacks[name] = self._id("dp")
        return {"datapack_id": self.datapacks[name], "datapack_name": name}

    def _owner_error(self, conversation_id, agent_id):
        conv = self.conversations.get(conversation_id)
        if conv is None:
            raise _ToolError("unknown conversation")
        if agent_id is not None and agent_id != conv["agent_id"]:
            return {"error": "agent_id_mismatch", "detail": f"conversation belongs to {conv['agent_id']!r}"}
        return None

    def _tool_conversation_create(self, datapack_id=None, title="", agent_id=None, session_id="", **_):
        if session_id:
            # Local Meko (1.20261126.1) derives the conversation from session_id alone, across datapacks:
            # a second create with the same session_id returns that conversation, refused to any other agent.
            for conv in self.conversations.values():
                if conv["session_id"] == session_id:
                    if conv["agent_id"] != agent_id:
                        return {"error": "agent_id_mismatch",
                                "detail": "The conversation belongs to another agent. Use the agent_id that created it."}
                    return {"id": conv["id"], "agent_id": agent_id, "title": conv["title"], "metadata": {}}
        cid = self._id("conv")
        self.conversations[cid] = {
            "id": cid, "agent_id": agent_id, "title": title, "datapack_id": datapack_id,
            "session_id": session_id or None,
        }
        self.messages[cid] = []
        return {"id": cid, "agent_id": agent_id, "title": title, "metadata": {}}

    def _tool_conversation_add_message(self, conversation_id, input="", output="", seed=None, **rest):
        if err := self._owner_error(conversation_id, rest.get("agent_id")):
            return err
        home = self.conversations[conversation_id]["datapack_id"]
        if home is not None and rest.get("datapack_id") not in (None, home):
            # A conversation lives in one datapack (verified on Cloud).
            return {"error": "agent_id_mismatch", "detail": f"conversation lives in datapack {home!r}"}
        msgs = self.messages[conversation_id]
        if seed is not None and any(m.get("seed") == seed for m in msgs):
            return {"status": "accepted", "duplicate": True, "conversation_id": conversation_id}
        msgs.append({"input": input, "output": output, "seed": seed, **rest})
        return {"status": "accepted", "message_id": self._id("msg"), "conversation_id": conversation_id}

    def _tool_conversation_list(self, datapack_id=None, limit=20, offset=0, **_):
        rows = list(reversed([c for c in self.conversations.values() if c["datapack_id"] == datapack_id]))
        page = rows[offset : offset + limit]
        return {
            "conversations": [
                {
                    "id": c["id"], "agent_id": c["agent_id"], "title": c["title"],
                    "started_at": "2026-12-05T00:00:00Z", "last_activity_at": "2026-12-05T00:00:00Z",
                    "first_message": "", "messages": len(self.messages[c["id"]]), "memories_added": 0,
                    "llm_calls": 0, "user_id": "u-1", "user_email_id": "synthetic@example.invalid",
                }
                for c in page
            ],
            "has_more": offset + limit < len(rows), "limit": limit, "offset": offset,
        }

    def _tool_conversation_get(self, conversation_id, include_messages=False, agent_id=None, **_):
        if err := self._owner_error(conversation_id, agent_id):
            return err
        out = {**self.conversations[conversation_id], "message_count": len(self.messages[conversation_id])}
        if include_messages:
            out["messages"] = self.messages[conversation_id]
        return out

    def _tool_track_token_usage(self, **args):
        self.token_usage.append(args)
        return {"ok": True}

    def _tool_memory_add(self, conversation_id, text, datapack_id=None, metadata=None, **_):
        if self.memory_add_delay:
            time.sleep(self.memory_add_delay)
        if self.memory_add_empty:
            return {"results": []}
        mid = self._id("mem")
        meta = json.loads(metadata) if metadata else {}
        self.memories[mid] = {"id": mid, "datapack_id": datapack_id, "text": text, "metadata": meta}
        return {"results": [{"id": mid, "memory": text, "event": "ADD"}]}

    def _tool_memory_get_all(self, conversation_id, datapack_id=None, promoted=False, page=None, page_size=None, **_):
        pool = self.promoted if promoted else self.memories
        rows = [
            {
                "id": m["id"], "data": m["text"], "agent_id": "x", "conversation_id": conversation_id,
                "user_id": "u-1", "user_name": "Synthetic User", "user_email": "synthetic@example.invalid",
                "created_at": "2026-12-05T00:00:00Z", "is_mine": True,
            }
            for m in pool.values() if m["datapack_id"] == datapack_id
        ]
        size = min(page_size or 20, 100)
        page = page or 1
        pages = max(1, -(-len(rows) // size))
        return {
            "memories": rows[(page - 1) * size : page * size],
            "total": len(rows), "page": page, "page_size": size, "total_pages": pages,
        }

    def _tool_memory_promote(self, conversation_id, memory_ids, datapack_id=None, **_):
        for mid in memory_ids:
            mem = self.memories.pop(mid, None)
            if mem is None:
                raise _ToolError(f"unknown memory {mid}")
            self.promoted[mid] = mem
            did = self._uuid()
            self.knowledge[did] = {
                "id": did, "datapack_id": datapack_id, "name": f"promoted-{mid}",
                "text": mem["text"], "metadata": mem["metadata"], "chunk_id": str(uuid.uuid4()),
            }
        return {"promoted": len(memory_ids)}

    def _tool_memory_delete_by_id(self, conversation_id, memory_id, datapack_id=None, **_):
        if memory_id in self.promoted:  # real Meko: promotion is one-way
            return {"error": "memory_is_promoted",
                    "detail": "promoted memory is evicted from the private memory store and cannot be deleted"}
        if self.memories.pop(memory_id, None) is None:
            raise _ToolError(f"unknown memory {memory_id}")
        return {"deleted": True, "memory_id": memory_id}

    def _tool_knowledgebase_upload_document(
        self, filename, size, content_hash, conversation_id, content_head_base64, datapack_id=None, **_
    ):
        head = base64.b64decode(content_head_base64)
        if len(head) != min(size, 3072):
            raise _ToolError("VALIDATION_ERROR: content_head_base64 does not match size")
        for doc in self.knowledge.values():
            if doc["datapack_id"] == datapack_id and doc.get("content_hash") == content_hash:
                return {"already_uploaded": True, "url": "", "fields": {}, "key": doc["key"]}
        key = f"kb/{datapack_id}/{self._id('up')}/{filename}"
        self.pending_uploads[key] = {
            "filename": filename, "size": size, "content_hash": content_hash, "datapack_id": datapack_id,
        }
        return {
            "already_uploaded": False,
            "url": f"https://{S3_HOST}/bucket",
            "fields": {"key": key, "policy": "fake-policy", "x-amz-signature": "fake-sig"},
            "key": key,
            "expires_in": 300,
        }

    def _tool_knowledgebase_document_status(self, document_key, **_):
        pending = self.pending_uploads.get(document_key)
        if pending is None:
            raise _ToolError(f"unknown document key {document_key}")
        if "bytes" not in pending:
            return {"document_key": document_key, "state": "awaiting_upload"}
        if self.kb_fail:
            return {"document_key": document_key, "state": "failed", "message": "indexing failed"}
        polls = self._status_polls.get(document_key, 0)
        self._status_polls[document_key] = polls + 1
        if polls < self.kb_index_polls:
            return {"document_key": document_key, "state": "indexing", "document_status": "PROCESSING"}
        if not any(d.get("key") == document_key for d in self.knowledge.values()):
            did = self._uuid()
            self.knowledge[did] = {
                "id": did, "datapack_id": pending["datapack_id"], "name": pending["filename"],
                "text": pending["bytes"].decode("utf-8"), "metadata": {},
                "content_hash": pending["content_hash"], "key": document_key, "chunk_id": str(uuid.uuid4()),
            }
        return {
            "state": "completed", "document_status": "COMPLETED", "document_key": document_key,
            "filename": pending["filename"], "chunks_processed": 1, "document": {}, "message": "ok",
        }

    def _tool_knowledgebase_search(self, query, datapack_id=None, limit=10, **_):
        q = _tokens(query)
        out = []
        for d in self.knowledge.values():
            if d["datapack_id"] != datapack_id:
                continue
            sc = len(q & _tokens(d["text"])) / len(q) if q else 0.0
            if sc > 0:
                out.append(self._kb_hit(d, sc))
        return {"results": sorted(out, key=lambda h: -h["rerank_score"])[:limit]}

    @staticmethod
    def _kb_hit(d: dict, score: float) -> dict:
        return {
            # an opaque chunk id, unrelated to the document id (as on real Meko)
            "id": d.get("chunk_id") or str(uuid.uuid5(uuid.NAMESPACE_OID, d["id"])), "chunk_text": d["text"], "document_id": d["id"], "metadata_filters": {},
            "distance": 1.0 - score, "match_type": "hybrid", "rank": score, "rerank_score": score,
        }

    def _tool_knowledgebase_delete_document(self, document_id, conversation_id, datapack_id=None, **_):
        try:
            uuid.UUID(document_id)
        except ValueError:
            return {"error": "invalid_document_id", "detail": "document_id must be a UUID — take it from knowledgebase_search hits."}
        if self.knowledge.pop(document_id, None) is None:
            raise _ToolError(f"unknown document {document_id}")
        return {"chunks_deleted": 1, "document_id": document_id, "s3_deleted": True}

    def _tool_artifact_put(self, conversation_id, filename, content_base64, content_type="", datapack_id=None, **_):
        content = base64.b64decode(content_base64)
        h = hashlib.sha256(content).hexdigest()
        self.artifacts[h] = {
            "filename": filename, "content": content, "content_type": content_type,
            "datapack_id": datapack_id, "conversation_id": conversation_id,
        }
        return {
            "artifact_id": self._uuid(), "content_hash": h, "filename": filename, "content_type": content_type,
            "size_bytes": len(content), "stored_in": "inline",
        }

    def _tool_context_search(self, conversation_id, query="", datapack_id=None, **_):
        q = _tokens(query)

        def score(text: str) -> float:
            return len(q & _tokens(text)) / len(q) if q else 0.0

        def hits(items):
            out = [{**i, "score": score(i["text"])} for i in items]
            return sorted((h for h in out if h["score"] > 0), key=lambda h: -h["score"])

        mem = hits(m for m in self.memories.values() if m["datapack_id"] == datapack_id)
        kb = sorted(
            (self._kb_hit(d, score(d["text"])) for d in self.knowledge.values()
             if d["datapack_id"] == datapack_id and score(d["text"]) > 0),
            key=lambda h: -h["rerank_score"],
        )
        conv = hits(
            {"id": f"{conversation_id}#{n}", "text": f"{m['input']} {m['output']}"}
            for n, m in enumerate(self.messages.get(conversation_id, []))
        )
        best = max([h["score"] for h in mem + conv] + [h["rerank_score"] for h in kb], default=0.0)
        out = {
            "results": {"knowledge_base": kb, "memory": mem, "conversation": {"hits": conv, "thread": []}},
            "token_savings": {"total_tokens": 0},
        }
        if not self.omit_band:
            band = _band(best)
            out.update(match_quality=band, agent_hint=f"{band} match")
        return out


class CloudFakeMeko(FakeMeko):
    """FakeMeko plus the Cloud-only self-learning and AMP tools (simple, stateful, real argument names).

    Self-learning: ``add_shortfall`` plants a weak search under a to-do; ``selflearning_verify`` answers
    ``improved`` once a knowledge document was added to that datapack after the shortfall, else
    ``no_change`` with ``nothing_added_since_last_run``. AMP: one cluster per name; the writer's address
    appears after ``compute_address_after`` ``amp_compute_list`` calls. Reply shapes are assumptions
    (no captured Cloud shapes for these tools); MekoOps parses them tolerantly.
    """

    AMP_HOST = "amp-writer.fake-amp.example"

    def __init__(self, *args, compute_address_after: int = 0, verify_indexing_once: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.compute_address_after = compute_address_after
        self.verify_indexing_once = verify_indexing_once
        self.http_timeouts: list[tuple[str, dict]] = []  # (tool, request timeout) per tools/call
        self.shortfalls: dict[str, dict[str, list[dict]]] = {}  # datapack -> todo id -> rows
        self._kb_mark: dict[str, int] = {}  # log id -> knowledge count of its datapack when planted
        self.clusters: dict[str, dict] = {}
        self.amp_password = "fake-Cl0ud-admin-" + uuid.UUID(int=7).hex[:12]
        self._compute_polls = 0

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != S3_HOST:
            body = json.loads(request.content)
            if body.get("method") == "tools/call":
                self.http_timeouts.append((body["params"]["name"], dict(request.extensions.get("timeout") or {})))
        return super()._handle(request)

    def add_shortfall(self, datapack_id: str, todo_id: str, query: str, state: str = "open") -> str:
        log_id = self._uuid()
        self.shortfalls.setdefault(datapack_id, {}).setdefault(todo_id, []).append({
            "query": query, "band": "low", "best_score": 0.21, "reason": "nothing_matched", "count": 2,
            "state": state, "log_id": log_id, "test_prompt_id": None, "latest_run": None,
            "datapack_id": datapack_id,
        })
        self._kb_mark[log_id] = self._kb_count(datapack_id)
        return log_id

    def _kb_count(self, datapack_id) -> int:
        return sum(d["datapack_id"] == datapack_id for d in self.knowledge.values())

    # -- self-learning ----------------------------------------------------------------------------
    def _tool_selflearning_status(self, datapack_id="", last="", **_):
        todos = [{"id": tid, "group": "fix", "state": "todo", "title": f"Fix {tid}", "why": "weak searches",
                  "searches": sum(r["count"] for r in rows), "points": 5, "shortfall": [{"category": "coverage"}],
                  "examples": [r["query"] for r in rows[:3]]}
                 for tid, rows in self.shortfalls.get(datapack_id, {}).items()]
        todos.append({"id": "save_test_prompts", "group": "setup", "state": "todo", "title": "Save test prompts",
                      "why": "", "searches": 0, "points": 0, "shortfall": [], "examples": []})
        return {"datapack_id": datapack_id, "quality": {"pct": 40, "potential_pct": 60, "searches": 5, "high": 2},
                "todos": todos, "open_fixes": [t["id"] for t in todos if t["searches"]],
                "breakdown": {}, "history": [], "hint": ""}

    def _tool_selflearning_shortfalls(self, todo_id, datapack_id="", page=1, last="", **_):
        rows = [{k: v for k, v in r.items() if k != "datapack_id"}
                for r in self.shortfalls.get(datapack_id, {}).get(todo_id, [])]
        return {"todo_id": todo_id, "shortfalls": rows, "page": page, "has_more": False}

    def _tool_selflearning_verify(self, datapack_id="", log_id="", test_prompt_id="", **_):
        row = next((r for rows in self.shortfalls.get(datapack_id, {}).values() for r in rows
                    if r["log_id"] == log_id), None)
        if row is None:
            return {"error": "not_found", "detail": "unknown log_id for this datapack"}
        if self.verify_indexing_once:
            self.verify_indexing_once = False
            return {"outcome": "no_change", "indexing": True, "before": {"band": "low"}, "after": {"band": "low"}}
        if self._kb_count(datapack_id) <= self._kb_mark[log_id]:
            return {"outcome": "no_change", "nothing_added_since_last_run": True, "before": "low", "after": "low"}
        row["state"] = "verified"
        return {"outcome": "improved", "before": {"band": "low"}, "after": {"band": "high"},
                "test_prompt_id": self._uuid(), "indexing": False}

    # -- AMP ----------------------------------------------------------------------------------------
    def _tool_amp_cluster_list(self, datapack_id="", **_):
        return {"clusters": [{"id": c["id"], "name": c["name"], "engine": "postgres", "status": "ready"}
                             for c in self.clusters.values() if c["datapack_id"] == datapack_id]}

    def _tool_amp_cluster_create(self, name, datapack_id="", with_writer=False, connectivity_mode=None,
                                 allowed_cidrs=None, cpu=None, memory=None, password=None, **_):
        if password is not None and not 8 <= len(password) <= 128:
            return {"error": "VALIDATION_ERROR", "detail": "password must be 8-128 printable ASCII"}
        if connectivity_mode == "ingress_external" and not allowed_cidrs:
            return {"error": "VALIDATION_ERROR", "detail": "allowed_cidrs is required for ingress_external"}
        if any(c["name"] == name and c["datapack_id"] == datapack_id for c in self.clusters.values()):
            return {"error": "ALREADY_EXISTS", "detail": f"cluster {name} exists"}
        cid, bid = self._uuid(), self._uuid()
        self.clusters[cid] = {"id": cid, "name": name, "datapack_id": datapack_id, "branch_id": bid,
                              "writer": with_writer, "cidrs": list(allowed_cidrs or []),
                              "password": password or self.amp_password}
        out = {"cluster": {"id": cid, "name": name, "default_branch_id": bid}}
        if with_writer:
            out["compute"] = {"id": self._uuid(), "type": "read_write", "cpu": cpu or "500m", "memory": memory or "4Gi"}
            if password is None:  # generated and returned once only when the caller sets none
                out["compute"]["cloud_admin_password"] = self.amp_password
        return out

    def _tool_amp_branch_list(self, cluster_id, datapack_id="", **_):
        c = self.clusters.get(cluster_id)
        if c is None:
            return {"error": "NOT_FOUND", "detail": "unknown cluster"}
        return {"branches": [{"id": c["branch_id"], "name": "main", "is_default": True}]}

    def _tool_amp_compute_list(self, cluster_id, branch_id, datapack_id="", **_):
        c = self.clusters.get(cluster_id)
        if c is None or c["branch_id"] != branch_id:
            return {"error": "NOT_FOUND", "detail": "unknown cluster or branch"}
        self._compute_polls += 1
        ready = self._compute_polls > self.compute_address_after
        return {"computes": [{"id": "compute-1", "type": "read_write", "state": "running" if ready else "starting",
                              "address": f"{self.AMP_HOST}:5432" if ready else None}]}


class _ToolError(Exception):
    pass
