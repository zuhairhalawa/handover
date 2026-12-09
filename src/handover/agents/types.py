"""Shared agent types."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Literal, get_args

if TYPE_CHECKING:  # runtime imports would be circular (access.py imports Role from here)
    from handover.access import GuardedMeko
    from handover.events import EventLog
    from handover.meddb.base import RoleDB
    from handover.meko.queue import MemoryQueue

Role = Literal["intake", "pharmacist", "discharge", "billing"]
Source = Literal["guideline", "learning", "own_knowledge"]
Severity = Literal["high", "medium", "low"]


def _str(d: dict, key: str, where: str) -> str:
    v = d.get(key)
    if not isinstance(v, str):
        raise ValueError(f"{where}.{key} must be a string")
    return v


def _str_list(d: dict, key: str, where: str) -> list[str]:
    v = d.get(key)
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError(f"{where}.{key} must be a list of strings")
    return list(v)


@dataclass
class Flag:
    kind: str
    drugs: list[str]
    evidence: str
    source: Source
    source_ref: str | None
    severity: Severity
    source_ref_raw: str | None = None  # the agent's own value when the pipeline mapped source_ref
    lesson: str | None = None  # one sentence stating a fact other records will not show; null for most flags

    @classmethod
    def from_dict(cls, d: Any, where: str = "flag") -> "Flag":
        if not isinstance(d, dict):
            raise ValueError(f"{where} must be an object")
        source = d.get("source")
        if source not in get_args(Source):
            raise ValueError(f"{where}.source must be one of {list(get_args(Source))}")
        severity = d.get("severity")
        if severity not in get_args(Severity):
            raise ValueError(f"{where}.severity must be one of {list(get_args(Severity))}")
        ref = d.get("source_ref")
        if ref is not None and not isinstance(ref, str):
            raise ValueError(f"{where}.source_ref must be a string or null")
        raw = d.get("source_ref_raw")
        if raw is not None and not isinstance(raw, str):
            raise ValueError(f"{where}.source_ref_raw must be a string or null")
        lesson = d.get("lesson")
        if lesson is not None and not isinstance(lesson, str):
            raise ValueError(f"{where}.lesson must be a string or null")
        return cls(kind=_str(d, "kind", where), drugs=_str_list(d, "drugs", where),
                   evidence=_str(d, "evidence", where), source=source, source_ref=ref, severity=severity,
                   source_ref_raw=raw, lesson=(lesson or "").strip() or None)


@dataclass
class Findings:
    flags: list[Flag]
    missing_info: list[str]
    summary: str

    @classmethod
    def from_dict(cls, d: Any) -> "Findings":
        """Validate submit_findings arguments; raises ValueError naming the bad field."""
        if not isinstance(d, dict):
            raise ValueError("findings must be an object")
        flags = d.get("flags")
        if not isinstance(flags, list):
            raise ValueError("findings.flags must be a list")
        return cls(
            flags=[Flag.from_dict(f, f"flags[{i}]") for i, f in enumerate(flags)],
            missing_info=_str_list(d, "missing_info", "findings"),
            summary=_str(d, "summary", "findings"),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AgentResult:
    role: Role
    findings: Findings | None
    status: Literal["ok", "incomplete"]
    reason: str | None
    steps: int
    input_tokens: int
    output_tokens: int
    tool_calls: int
    seconds: float

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "AgentResult":
        f = d.get("findings")
        return cls(role=d["role"], findings=Findings.from_dict(f) if f is not None else None,
                   status=d["status"], reason=d.get("reason"), steps=int(d["steps"]),
                   input_tokens=int(d["input_tokens"]), output_tokens=int(d["output_tokens"]),
                   tool_calls=int(d["tool_calls"]), seconds=float(d["seconds"]))


@dataclass
class AgentContext:
    role: Role
    admission_id: str
    conversation: tuple[str, str]  # the agent's own (datapack_id, conversation_id) == meko.conversation
    meko: "GuardedMeko"
    db: "RoleDB"
    log: "EventLog"
    queue: "MemoryQueue"
    extra_tools: list = field(default_factory=list)  # more runner Tools offered next to the role's own
    recalled: list = field(default_factory=list)  # one entry per search_context call, for the trace
    # search hit id -> {"document_id", "doc"} for every knowledge hit seen, so a flag citing a hit id
    # can be recorded under the document it came from
    hit_docs: dict = field(default_factory=dict)
