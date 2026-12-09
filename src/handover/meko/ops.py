"""Typed operations over Meko MCP tools.

All Meko tool names and argument names live here (and in fake.py), nowhere else.
They are the expected names; Task 4's probe confirms them against the real server.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

import httpx

from handover.meko.client import MekoClient, MekoError, MekoTimeout
from handover.paths import runs_dir


# Every Meko tool name used by MekoOps (real Cloud names, verified from research/meko-tools-cloud.json);
# the capability probe checks the server against this.
EXPECTED_TOOLS: frozenset[str] = frozenset({
    "datapack_list", "datapack_create", "conversation_create", "conversation_add_message",
    "track_token_usage", "conversation_get", "memory_add", "memory_get_all", "memory_promote", "memory_delete_by_id",
    "knowledgebase_upload_document", "knowledgebase_document_status", "knowledgebase_delete_document",
    "context_search", "artifact_put", "knowledgebase_search", "conversation_list",
})

# Cloud-only tools used by the showcase (Task 14). Local Meko has none of them, so they are kept apart
# from EXPECTED_TOOLS; the probe checks them only against Meko Cloud. Argument names follow
# research/meko-tools-cloud.json (none of these tools takes an agent_id).
CLOUD_TOOLS: frozenset[str] = frozenset({
    "selflearning_status", "selflearning_shortfalls", "selflearning_verify",
    "amp_cluster_list", "amp_cluster_create", "amp_branch_list", "amp_compute_list",
})

# Optional-feature tools and prefixes the probe looks for (not required by MekoOps itself).
TOOL_DATAPACK_LIST = "datapack_list"
TOOL_DATAPACK_CREATE = "datapack_create"
TOOL_AMP_BUDGET = "amp_core_budget"
TOOL_SELFLEARNING_STATUS = "selflearning_status"
AMP_PREFIX = "amp_"
SELFLEARNING_PREFIX = "selflearning_"

CONTROL_TITLE = "handover-control"
CONTROL_AGENT = "handover"
MEMORY_PAGE_SIZE = 100  # server caps at 100
CONVERSATION_PAGE_SIZE = 100
REGISTRY_NAME = ".kb_registry.json"  # default: <project root>/runs/.kb_registry.json
AMP_STATE_NAME = ".amp_admin.json"  # cloud_admin passwords (shown once by Meko); 0600, under runs/
AMP_CLUSTER_NAME = "showcase-meddb"
# The login role of the writer. Meko calls its password ``cloud_admin_password``, but on Meko Cloud the role that
# logs in with it is ``admin`` (checked 8 Dec 2026: ``cloud_admin`` is refused, ``admin`` connects).
AMP_ADMIN_USER = "admin"
AMP_DBNAME = "postgres"
AMP_DEFAULT_PORT = 5432
# Free tier caps AMP at 0.5 vCPU; AMP needs 8 GiB per vCPU (amp_cluster_create schema), so 500m / 4Gi.
AMP_CPU = "500m"
AMP_MEMORY = "4Gi"
AMP_POLL_INTERVAL = 15.0
AMP_TIMEOUT = 600.0
AMP_CREATE_TIMEOUT = 420.0  # amp_cluster_create blocks while AMP provisions (up to ~5 min)
KB_EXTENSIONS = (".pdf", ".txt", ".text", ".md", ".json", ".csv", ".xml", ".html", ".htm")
KB_PENDING_STATES = frozenset({
    "awaiting_upload", "uploading", "uploaded", "pending", "queued", "registered", "processing",
    "indexing", "in_progress", "started",
})
PERSONAL_CONVERSATION_FIELDS = ("user_id", "user_email_id")
PERSONAL_MEMORY_FIELDS = ("user_id", "user_name", "user_email")
KB_DONE_STATES = frozenset({"indexed", "ready", "completed", "complete", "done", "processed", "success"})
KB_FAILED_STATES = frozenset({"failed", "error", "rejected", "indexing_failed", "upload_failed"})


@dataclass
class Hit:
    source: Literal["memory", "knowledge", "conversation"]
    id: str
    text: str
    score: float
    metadata: dict = field(default_factory=dict)


@dataclass
class SearchResult:
    hits: list[Hit]
    match_quality: Literal["high", "mid", "low"] | None  # None when Meko returned no band (local Meko)
    agent_hint: str
    raw: dict


def _first(item: dict, keys: tuple[str, ...], default=""):
    for k in keys:
        if item.get(k) not in (None, ""):
            return item[k]
    return default


def _hit(source: str, item: dict) -> Hit:
    # Knowledge-base hits are verified (id, chunk_text, document_id, distance, rerank_score,
    # match_type); memory and conversation hit fields are not, so those are matched tolerantly.
    meta = dict(item.get("metadata") or {})
    for k in ("document_id", "match_type"):
        if item.get(k):
            meta.setdefault(k, item[k])
    if item.get("rerank_score") is not None:
        score = float(item["rerank_score"])
    elif item.get("distance") is not None:
        score = max(0.0, 1.0 - float(item["distance"]))
    else:
        score = float(_first(item, ("score", "relevance", "similarity"), 0.0) or 0.0)
    return Hit(
        source=source,  # type: ignore[arg-type]
        id=str(_first(item, ("id", "memory_id", "chunk_id", "document_id"))),
        text=str(_first(item, ("chunk_text", "text", "data", "memory", "chunk", "content"))),
        score=score,
        metadata=meta,
    )


def _hits(tool: str, source: str, items) -> list[Hit]:
    items = [i for i in items or [] if isinstance(i, dict)]
    hits = [_hit(source, i) for i in items]
    if hits and not any(h.text for h in hits):
        # Unknown field names must not silently look like empty results.
        raise MekoError(tool, f"unexpected result shape: {source} hits carry no text, keys {sorted(items[0])}")
    return hits


def datapack_name(dp: dict) -> str:
    return str(dp.get("datapack_name", ""))


def _rows(tool: str, res, keys: tuple[str, ...]) -> list[dict]:
    """A list reply, or the first list under one of ``keys`` in an object reply."""
    if isinstance(res, dict):
        res = next((res[k] for k in keys if isinstance(res.get(k), list)), None)
        if res is None:
            raise MekoError(tool, f"unexpected result shape: no list under {', '.join(keys)}")
    if not isinstance(res, list):
        raise MekoError(tool, f"unexpected result shape: expected a list, got {type(res).__name__}")
    return [r for r in res if isinstance(r, dict)]


def _host_port(address: str, port=None) -> tuple[str, int]:
    """``host:port`` or a bare host (port from the row, else 5432); a URL scheme is ignored."""
    address = address.split("://", 1)[-1].split("/", 1)[0]
    if address.count(":") == 1:
        host, _, p = address.partition(":")
        return host, int(p)
    return address, int(port or AMP_DEFAULT_PORT)


def amp_state_key(datapack_id: str, name: str) -> str:
    return f"{datapack_id}/{name}"


def _plan_list(plan: str) -> list[str]:
    return [line.strip() for line in plan.splitlines() if line.strip()]


def _filename(name: str) -> str:
    return name if name.lower().endswith(KB_EXTENSIONS) else f"{name}.txt"


class MekoOps:
    """Typed operations over the real Meko Cloud tools.

    Almost every Meko tool needs a ``conversation_id`` (for trace nesting). Account-level calls and
    per-datapack calls with no natural conversation use a lazily created "control conversation"
    (``handover-control``), cached on the instance.

    Knowledge registry: Meko has no list-documents tool and a local name->document map would not
    survive across processes, so MekoOps owns a small JSON file (default ``runs/.kb_registry.json``,
    path injectable) shaped ``{datapack_id: {name: {document_id, key, content_hash, metadata}}}``.
    ``list_knowledge`` reads it; ``upload_knowledge`` skips when the same name and content hash are
    already registered (so a repeated ``seed`` never creates duplicates, which matters because Cloud
    limits are lifetime). Knowledge uploaded outside MekoOps is not visible in it.
    """

    def __init__(
        self,
        client: MekoClient,
        *,
        registry_path: Path | str | None = None,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        poll_interval: float = 10.0,
        poll_timeout: float = 300.0,
        amp_state_path: Path | str | None = None,
    ):
        self.client = client
        self.registry_path = Path(registry_path) if registry_path is not None else runs_dir() / REGISTRY_NAME
        self._http = http
        self._sleep = sleep
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self._control: str | None = None
        self._control_lock = threading.Lock()
        self._registry_lock = threading.Lock()
        self.amp_state_path = Path(amp_state_path) if amp_state_path is not None else runs_dir() / AMP_STATE_NAME
        self.amp_cluster_id: str | None = None  # set once amp_ensure_cluster found or created the cluster

    # -- plumbing -------------------------------------------------------------
    def _call(self, tool: str, **args):
        """``_timeout`` / ``_retry`` (see MekoClient.call) pass through and are not sent to Meko."""
        result = self.client.call(tool, **args)
        # Meko reports many failures as {"error": ..., "detail": ...} with isError false.
        if isinstance(result, dict) and "error" in result:
            detail = result.get("detail")
            msg = str(result["error"]) + (f" ({detail})" if detail else "")
            raise MekoError(tool, msg)
        # A reply that is not an object (a list of rows, say) may arrive wrapped as {"result": ...}:
        # Meko Cloud began doing this on 8 Dec 2026. Unwrap it, so both forms read the same.
        if isinstance(result, dict) and set(result) == {"result"}:
            result = result["result"]
        return result

    def _dict(self, tool: str, **args) -> dict:
        result = self._call(tool, **args)
        if not isinstance(result, dict):
            raise MekoError(tool, f"unexpected result shape: expected an object, got {type(result).__name__}")
        return result

    def _key(self, tool: str, result, key: str | tuple[str, ...]):
        keys = (key,) if isinstance(key, str) else key
        if isinstance(result, dict):
            for k in keys:
                if result.get(k) not in (None, ""):
                    return result[k]
        got = sorted(result) if isinstance(result, dict) else type(result).__name__
        raise MekoError(tool, f"unexpected result shape: missing {' or '.join(map(repr, keys))}, got keys {got}")

    def _ctl(self, **args) -> dict:
        """Args for a call on the control conversation (agent_id must match its creator)."""
        return {"conversation_id": self.control_conversation, "agent_id": CONTROL_AGENT, **args}

    @property
    def control_conversation(self) -> str:
        with self._control_lock:
            if self._control is None:
                res = self._dict("conversation_create", _retry=False, title=CONTROL_TITLE, agent_id=CONTROL_AGENT)
                self._control = str(self._key("conversation_create", res, "id"))
            return self._control

    def _http_client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(timeout=120.0)
        return self._http

    # -- datapacks / conversations ----------------------------------------
    def list_datapacks(self) -> list[dict]:
        res = self._call(TOOL_DATAPACK_LIST, conversation_id=self.control_conversation)
        if isinstance(res, dict) and isinstance(res.get("datapacks"), list):
            res = res["datapacks"]
        if not isinstance(res, list):
            # Never treat an odd reply as "no datapacks": that would burn a lifetime datapack slot.
            got = sorted(res) if isinstance(res, dict) else type(res).__name__
            raise MekoError(TOOL_DATAPACK_LIST, f"unexpected result shape: expected a list, got {got}")
        return res

    def ensure_datapack(self, name: str, known: list[dict] | None = None) -> str:
        """Id of datapack ``name``, creating it only if absent. ``known`` is an already fetched listing."""
        listing = self.list_datapacks() if known is None else known
        if listing and not any(isinstance(dp, dict) and "datapack_name" in dp for dp in listing):
            # A wrong name field would look like "absent" and burn a lifetime datapack slot.
            seen = sorted({k for dp in listing if isinstance(dp, dict) for k in dp})
            raise MekoError(TOOL_DATAPACK_LIST, f"unexpected result shape: no datapack_name in entries, keys {seen}")
        for dp in listing:
            if isinstance(dp, dict) and datapack_name(dp) == name:
                return str(self._key(TOOL_DATAPACK_LIST, dp, "datapack_id"))
        # Not retried on 429/503: a create that went through would burn a second lifetime slot.
        res = self._dict(TOOL_DATAPACK_CREATE, _retry=False, name=name, conversation_id=self.control_conversation)
        return str(self._key(TOOL_DATAPACK_CREATE, res, ("datapack_id", "id")))

    # -- probe-only calls (optional Meko features) ------------------------
    def amp_budget(self) -> dict:
        return self._dict(TOOL_AMP_BUDGET, conversation_id=self.control_conversation)

    def selflearning_status(self, datapack_id: str | None = None) -> dict:
        """Quality, to-dos and open fixes of a datapack (the account default when ``datapack_id`` is None)."""
        args: dict = {"conversation_id": self.control_conversation}
        if datapack_id is not None:
            args["datapack_id"] = datapack_id
        return self._dict(TOOL_SELFLEARNING_STATUS, **args)

    def selflearning_shortfalls(self, datapack_id: str, todo_id: str) -> list[dict]:
        """The distinct searches behind one to-do (first page), each with query, band, state and log_id."""
        res = self._call("selflearning_shortfalls", datapack_id=datapack_id, todo_id=todo_id,
                         conversation_id=self.control_conversation)
        return _rows("selflearning_shortfalls", res, ("shortfalls", "searches", "items", "results", "rows"))

    def selflearning_verify(
        self, datapack_id: str, log_id: str | None = None, test_prompt_id: str | None = None
    ) -> dict:
        """Replay one weak search (counts as a search). Give ``log_id`` or ``test_prompt_id``, not both."""
        if (log_id is None) == (test_prompt_id is None):
            raise ValueError("selflearning_verify needs exactly one of log_id or test_prompt_id")
        args: dict = {"datapack_id": datapack_id, "conversation_id": self.control_conversation}
        if log_id is not None:
            args["log_id"] = log_id
        else:
            args["test_prompt_id"] = test_prompt_id
        return self._dict("selflearning_verify", **args)

    # -- AMP Postgres (Cloud) ---------------------------------------------
    def _amp(self, tool: str, datapack_id: str, **args) -> dict | list:
        return self._call(tool, datapack_id=datapack_id, conversation_id=self.control_conversation, **args)

    def _load_amp_state(self) -> dict:
        try:
            data = json.loads(self.amp_state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise MekoError("amp_state", f"unreadable AMP state file {self.amp_state_path}") from None
        return data if isinstance(data, dict) else {}

    def _save_amp_state(self, data: dict) -> None:
        self.amp_state_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.amp_state_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.chmod(self.amp_state_path, 0o600)

    def amp_ensure_cluster(
        self, datapack_id: str, allowed_cidr: str, *, poll_interval: float = AMP_POLL_INTERVAL,
        timeout: float = AMP_TIMEOUT,
    ) -> str:
        """Admin DSN (keyword form, ``sslmode=require``) for the showcase AMP cluster in ``datapack_id``.

        The admin password is generated here and saved (``amp_state_path``, mode 0600, under the
        git-ignored runs/) BEFORE ``amp_cluster_create`` is sent with it, keyed by datapack id and cluster
        name, so a create that times out or fails mid-way never loses it. The create is sent once (no
        429/503 retry: it is not idempotent) with a long per-call timeout; ALREADY_EXISTS falls back to the
        listing. An existing cluster named ``AMP_CLUSTER_NAME`` is reused with the saved password. Then
        ``amp_compute_list`` is polled until the writer has an address (``timeout`` seconds, injectable
        sleep). The password never reaches logs or error text; the returned DSN holds it: never print it.
        """
        net = ipaddress.ip_network(allowed_cidr, strict=True)
        if net.prefixlen < (24 if net.version == 4 else 48) or net.is_unspecified:
            raise ValueError("allowed_cidr must be one address or a small range (/24 or narrower)")
        key = amp_state_key(datapack_id, AMP_CLUSTER_NAME)
        state = self._load_amp_state()
        found = self._amp_find_cluster(datapack_id)
        if found is None:
            record = state.get(key) or {}
            if not record.get("password"):
                record = {"password": secrets.token_urlsafe(24)}
            record.pop("cluster_id", None)
            state[key] = record
            self._save_amp_state(state)  # before the call: the password is never only in flight
            found = self._amp_create(datapack_id, net, record["password"])
            self.amp_cluster_id = found
            record["cluster_id"] = found
            self._save_amp_state(state)
        self.amp_cluster_id = found
        record = state.get(key) or {}
        if not record.get("password"):
            raise MekoError("amp_cluster_list", (
                f"cluster {AMP_CLUSTER_NAME!r} exists but its admin password is not stored in "
                f"{self.amp_state_path}; delete the cluster (amp_cluster_delete) or restore the file"))
        if record.get("cluster_id") != found:
            record["cluster_id"] = found
            self._save_amp_state(state)
        branch_id = self._amp_main_branch(datapack_id, found)
        host, port = self._amp_wait_address(datapack_id, found, branch_id, poll_interval, timeout)
        from psycopg.conninfo import make_conninfo

        return make_conninfo(host=host, port=str(port), dbname=AMP_DBNAME, user=AMP_ADMIN_USER,
                             password=record["password"], sslmode="require")

    def _amp_find_cluster(self, datapack_id: str) -> str | None:
        clusters = _rows("amp_cluster_list", self._amp("amp_cluster_list", datapack_id),
                         ("clusters", "items", "results"))
        found = next((c for c in clusters if c.get("name") == AMP_CLUSTER_NAME), None)
        return str(_first(found, ("cluster_id", "id"))) if found is not None else None

    def _amp_create(self, datapack_id: str, net, password: str) -> str:
        """Send amp_cluster_create once; the cluster id. Error text never carries the password."""
        tool = "amp_cluster_create"
        try:
            res = self._call(
                tool, _timeout=AMP_CREATE_TIMEOUT, _retry=False, datapack_id=datapack_id,
                conversation_id=self.control_conversation, name=AMP_CLUSTER_NAME, with_writer=True,
                connectivity_mode="ingress_external", allowed_cidrs=[str(net)], cpu=AMP_CPU, memory=AMP_MEMORY,
                password=password,
            )
        except (MekoTimeout, httpx.TimeoutException):
            # AMP may still finish the create; the password is saved, so a rerun reuses the cluster.
            raise MekoError(tool, (
                f"timed out after {AMP_CREATE_TIMEOUT:.0f}s waiting for the reply; the cluster may still be "
                "created (its password is saved locally), so run again to reuse it")) from None
        except MekoError as e:
            if "ALREADY_EXISTS" in e.message.upper():
                found = self._amp_find_cluster(datapack_id)
                if found is not None:
                    return found
            raise MekoError(tool, e.message.replace(password, "<redacted>")) from None
        except Exception as e:  # any other failure: keep the type, scrub the text
            raise MekoError(tool, f"{type(e).__name__}: {str(e).replace(password, '<redacted>')}") from None
        if not isinstance(res, dict):
            raise MekoError(tool, "unexpected result shape: expected an object")
        inner = res.get("cluster") if isinstance(res.get("cluster"), dict) else {}
        cluster_id = _first(res, ("cluster_id",)) or _first(inner, ("cluster_id", "id")) or _first(res, ("id",))
        if not cluster_id:
            raise MekoError(tool, f"unexpected result shape: no cluster id, keys {sorted(res)}")
        return str(cluster_id)

    def _amp_main_branch(self, datapack_id: str, cluster_id: str) -> str:
        res = self._amp("amp_branch_list", datapack_id, cluster_id=cluster_id)
        branches = _rows("amp_branch_list", res, ("branches", "items", "results"))
        if not branches:
            raise MekoError("amp_branch_list", "cluster has no branch")
        main = next((b for b in branches if b.get("name") == "main" or b.get("is_default")), branches[0])
        return str(_first(main, ("branch_id", "id")))

    def _amp_wait_address(
        self, datapack_id: str, cluster_id: str, branch_id: str, poll_interval: float, timeout: float
    ) -> tuple[str, int]:
        waited = 0.0
        while True:
            res = self._amp("amp_compute_list", datapack_id, cluster_id=cluster_id, branch_id=branch_id)
            computes = _rows("amp_compute_list", res, ("computes", "compute", "endpoints", "items", "results"))
            writers = [c for c in computes if c.get("type", c.get("compute_type", "read_write")) == "read_write"]
            for c in writers or computes:
                addr = _first(c, ("address", "host", "endpoint"))
                if addr:
                    return _host_port(str(addr), c.get("port"))
            if waited >= timeout:
                raise MekoError("amp_compute_list", f"timed out after {timeout:.0f}s waiting for the writer address")
            self._sleep(poll_interval)
            waited += poll_interval

    def start_conversation(
        self, datapack_id: str, title: str, agent_id: str, session_id: str | None = None
    ) -> str:
        """Create a conversation owned by ``agent_id``; later add_message/get_conversation must use the same id."""
        if session_id is not None:
            # Rows from conversation_list carry no session id, so the title is the lookup key.
            title = f"{session_id}/{agent_id}"
        args: dict = dict(datapack_id=datapack_id, title=title, agent_id=agent_id)
        if session_id is not None:
            # Local Meko maps one session_id to one conversation owned by one agent, so each agent gets its
            # own session ("<session>/<agent>"); the patient grouping lives in the title prefix.
            args["session_id"] = title
        res = self._dict("conversation_create", _retry=False, **args)  # not idempotent: never resent on 429/503
        return str(self._key("conversation_create", res, "id"))

    def list_conversations(self, datapack_id: str, session_id: str | None = None) -> list[dict]:
        """Conversations of a datapack, newest first, without personal fields (user_id, user_email_id).

        conversation_list rows have no session id, so ``session_id`` filters client-side on titles
        starting ``"<session_id>/"`` (the title start_conversation builds when given a session_id).
        """
        out: list[dict] = []
        offset = 0
        while True:
            res = self._dict(
                "conversation_list", datapack_id=datapack_id, limit=CONVERSATION_PAGE_SIZE, offset=offset,
                **self._ctl(),
            )
            rows = self._key("conversation_list", res, "conversations")
            if not isinstance(rows, list):
                raise MekoError("conversation_list", "unexpected result shape: 'conversations' is not a list")
            out.extend(
                {k: v for k, v in r.items() if k not in PERSONAL_CONVERSATION_FIELDS}
                for r in rows if isinstance(r, dict)
            )
            if not res.get("has_more") or not rows:
                break
            offset += len(rows)
        if session_id is not None:
            prefix = f"{session_id}/"
            out = [r for r in out if str(r.get("title") or "").startswith(prefix)]
        return out

    def add_message(
        self,
        datapack_id: str,
        conversation_id: str,
        agent_id: str,
        input: str,
        output: str,
        reasoning: str = "",
        plan: str = "",
        metadata: dict | None = None,
        seed: str | None = None,
    ) -> None:
        """``agent_id`` must be the one that created the conversation (else Meko answers agent_id_mismatch)."""
        args: dict = dict(
            datapack_id=datapack_id, conversation_id=conversation_id, agent_id=agent_id,
            input=input, output=output, reasoning=reasoning, plan=_plan_list(plan),
            metadata=json.dumps(metadata or {}),
        )
        if seed is not None:
            args["seed"] = seed
        self._call("conversation_add_message", **args)

    def track_tokens(
        self, conversation_id: str, name: str, model: str, input_tokens: int, output_tokens: int
    ) -> None:
        self._call(
            "track_token_usage", conversation_id=conversation_id, name=name, model=model,
            input_tokens=input_tokens, output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
        )

    def get_conversation(self, datapack_id: str, conversation_id: str, agent_id: str) -> dict:
        return self._dict(
            "conversation_get", datapack_id=datapack_id, conversation_id=conversation_id,
            agent_id=agent_id, include_messages=True,
        )

    # -- memory -------------------------------------------------------------
    def add_memory(
        self, datapack_id: str, conversation_id: str, text: str, metadata: dict, *, agent_id: str | None = None
    ) -> list[str]:
        args: dict = dict(
            datapack_id=datapack_id, conversation_id=conversation_id, text=text, metadata=json.dumps(metadata),
        )
        if agent_id is not None:
            args["agent_id"] = agent_id
        res = self._dict("memory_add", **args)
        ids = []
        for r in res.get("results", []):
            if isinstance(r, dict):
                if r.get("id") is not None:
                    ids.append(str(r["id"]))
            elif r is not None:
                ids.append(str(r))
        return ids

    def list_memories(self, datapack_id: str) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            res = self._dict(
                "memory_get_all", datapack_id=datapack_id, page=page, page_size=MEMORY_PAGE_SIZE, **self._ctl(),
            )
            rows = self._key("memory_get_all", res, "memories")
            if not isinstance(rows, list):
                raise MekoError("memory_get_all", "unexpected result shape: 'memories' is not a list")
            for row in rows:
                if isinstance(row, dict):
                    row = {k: v for k, v in row.items() if k not in PERSONAL_MEMORY_FIELDS}
                    if "text" not in row and "data" in row:
                        row["text"] = row["data"]
                out.append(row)
            if page >= int(res.get("total_pages") or 1) or not rows:
                return out
            page += 1

    def promote_memories(self, datapack_id: str, memory_ids: list[str], *, agent_id: str | None = None) -> None:
        """Promote memories. ``agent_id`` must match the creator of the conversation used; the
        control conversation belongs to "handover", so leave it unset (default) here."""
        args = self._ctl()
        if agent_id is not None:
            args["agent_id"] = agent_id
        self._call("memory_promote", datapack_id=datapack_id, memory_ids=memory_ids, **args)

    def delete_memory(self, datapack_id: str, memory_id: str) -> None:
        """Delete one memory (control conversation, like promote)."""
        self._call("memory_delete_by_id", datapack_id=datapack_id, memory_id=memory_id, **self._ctl())

    # -- knowledge ----------------------------------------------------------
    def _load_registry(self) -> dict:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise MekoError("knowledge_registry", f"unreadable registry {self.registry_path}: {e}") from e
        if not isinstance(data, dict):
            raise MekoError("knowledge_registry", f"unreadable registry {self.registry_path}: not an object")
        return data

    def _save_registry(self, data: dict) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.registry_path.with_suffix(self.registry_path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.registry_path)

    def list_knowledge(self, datapack_id: str) -> list[dict]:
        with self._registry_lock:
            docs = self._load_registry().get(datapack_id, {})
        return [{"id": e["document_id"], "name": n, **e} for n, e in sorted(docs.items())]

    def _wait_indexed(self, document_key: str, datapack_id: str) -> dict:
        waited = 0.0
        while True:
            st = self._dict(
                "knowledgebase_document_status", document_key=document_key, datapack_id=datapack_id, **self._ctl(),
            )
            state = str(st.get("state") or "").lower()
            if state in KB_DONE_STATES:
                return st
            if state in KB_FAILED_STATES:
                raise MekoError("knowledgebase_document_status", f"document indexing failed: {st.get('error') or state}")
            if state not in KB_PENDING_STATES:
                raise MekoError(
                    "knowledgebase_document_status",
                    f"unexpected result shape: unknown document state {state!r}, keys {sorted(st)}",
                )
            if waited >= self.poll_timeout:
                raise MekoError(
                    "knowledgebase_document_status",
                    f"timed out after {self.poll_timeout:.0f}s waiting for indexing (last state {state!r})",
                )
            self._sleep(self.poll_interval)
            waited += self.poll_interval

    def _find_document_id(self, datapack_id: str, name: str, text: str) -> str:
        """The status reply has no document id and delete needs the UUID, so ask knowledgebase_search once.

        Only a hit whose chunk text starts with ``Document: <name>`` (the first line of every document we
        upload) is accepted: the top hit may be another document or a promoted memory. Otherwise MekoError,
        and nothing is registered.
        """
        res = self._call("knowledgebase_search", query=text[:200], datapack_id=datapack_id, limit=5, **self._ctl())
        rows = res
        if isinstance(res, dict):
            rows = next((res[k] for k in ("results", "hits", "knowledge_base", "documents") if isinstance(res.get(k), list)), None)
        if not isinstance(rows, list):
            rows = []
        header = f"Document: {name}"
        for r in rows:
            if not isinstance(r, dict) or (r.get("metadata_filters") or {}).get("source") == "memory":
                continue
            first = str(r.get("chunk_text") or "").lstrip().split("\n", 1)[0].rstrip()
            if first != header:
                continue
            try:
                return str(uuid.UUID(str(r.get("document_id"))))
            except ValueError:
                continue
        raise MekoError("knowledgebase_search", (
            f"no hit starting {header!r} with a document_id UUID among {len(rows)} hits; the upload of {name!r} "
            "was not registered"))

    def upload_knowledge(self, datapack_id: str, name: str, text: str, metadata: dict) -> str:
        """Upload ``text`` as a searchable document. Meko takes no metadata, so it is kept in the registry only.

        ``text`` must start with the line ``Document: <name>``: that is how the uploaded document is found again.
        """
        data = text.encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        with self._registry_lock:
            existing = self._load_registry().get(datapack_id, {}).get(name)
        if existing and existing.get("content_hash") == digest:
            return existing["document_id"]
        if existing:  # same name, new content: replace rather than leave a stale duplicate
            self.delete_knowledge(datapack_id, existing["document_id"])

        res = self._dict(
            "knowledgebase_upload_document", filename=_filename(name), size=len(data), content_hash=digest,
            content_head_base64=base64.b64encode(data[:3072]).decode("ascii"),
            datapack_id=datapack_id, **self._ctl(),
        )
        key = str(self._key("knowledgebase_upload_document", res, "key"))
        if not res.get("already_uploaded"):
            url = self._key("knowledgebase_upload_document", res, "url")
            fields = res.get("fields") or {}
            try:
                resp = self._http_client().post(url, data=fields, files={"file": (_filename(name), data)})
            except httpx.HTTPError as e:  # the presigned URL is not logged: it carries a signature
                raise MekoError("knowledge_upload", f"S3 upload failed: {type(e).__name__}") from None
            if resp.status_code >= 400:
                raise MekoError("knowledge_upload", f"S3 upload rejected: HTTP {resp.status_code}: {resp.text[:200]}")
        # Indexing is awaited in both cases (an earlier upload may still be indexing or may have failed).
        self._wait_indexed(key, datapack_id)
        doc_id = self._find_document_id(datapack_id, name, text)
        with self._registry_lock:
            reg = self._load_registry()
            reg.setdefault(datapack_id, {})[name] = {
                "document_id": doc_id, "key": key, "content_hash": digest, "metadata": metadata,
            }
            self._save_registry(reg)
        return doc_id

    def delete_knowledge(self, datapack_id: str, doc_id: str) -> None:
        self._call(
            "knowledgebase_delete_document", document_id=doc_id, datapack_id=datapack_id,
            conversation_id=self.control_conversation,  # this tool takes no agent_id
        )
        with self._registry_lock:
            reg = self._load_registry()
            docs = reg.get(datapack_id, {})
            for n in [n for n, e in docs.items() if e.get("document_id") == doc_id]:
                del docs[n]
            self._save_registry(reg)

    # -- search -------------------------------------------------------------
    def search(
        self, datapack_id: str, conversation_id: str, query: str, *, agent_id: str | None = None
    ) -> SearchResult:
        args: dict = dict(datapack_id=datapack_id, conversation_id=conversation_id, query=query)
        if agent_id is not None:
            args["agent_id"] = agent_id
        raw = self._dict("context_search", **args)
        results = self._key("context_search", raw, "results")
        if not isinstance(results, dict):
            raise MekoError("context_search", "unexpected result shape: 'results' is not an object")
        hits = _hits("context_search", "memory", results.get("memory"))
        hits += _hits("context_search", "knowledge", results.get("knowledge_base"))
        hits += _hits("context_search", "conversation", (results.get("conversation") or {}).get("hits"))
        # Local Meko returns scores but no match_quality. Report "no band" then, never a made-up one.
        band = str(raw.get("match_quality") or "").lower()
        return SearchResult(hits, band if band in ("high", "mid", "low") else None,  # type: ignore[arg-type]
                            raw.get("agent_hint", ""), raw)

    # -- artifacts ----------------------------------------------------------
    def put_artifact(
        self, datapack_id: str, conversation_id: str, filename: str, content: bytes, content_type: str,
        *, agent_id: str | None = None,
    ) -> str:
        args: dict = dict(
            datapack_id=datapack_id, conversation_id=conversation_id,
            filename=filename, content_base64=base64.b64encode(content).decode("ascii"),
            content_type=content_type,
        )
        if agent_id is not None:
            args["agent_id"] = agent_id
        res = self._dict("artifact_put", **args)
        h = res.get("content_hash")
        if not h:
            raise MekoError("artifact_put", f"unexpected result shape: no content_hash, got keys {sorted(res)}")
        return str(h)
