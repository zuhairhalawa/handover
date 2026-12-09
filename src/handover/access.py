"""Per-agent datapack access policy and the guard that enforces it.

Datapacks are addressed by logical name (clinical, pharmacy, billing, shared_learnings,
guidelines); ``datapacks`` maps each to its real Meko id.
"""
from __future__ import annotations

from typing import Literal

from handover.agents.types import Role
from handover.events import EventLog
from handover.meko.ops import MekoOps, SearchResult

POLICY: dict[Role, dict[str, set[str]]] = {
    "intake": {
        "read": {"clinical", "shared_learnings", "guidelines"},
        "write": {"clinical"},
    },
    "pharmacist": {
        "read": {"clinical", "pharmacy", "shared_learnings", "guidelines"},
        "write": {"pharmacy"},
    },
    "discharge": {
        "read": {"clinical", "pharmacy", "shared_learnings", "guidelines"},
        "write": {"clinical"},
    },
    "billing": {
        "read": {"billing"},
        "write": {"billing"},
    },
}

# Each agent's own conversation lives in its home datapack (a Meko conversation lives in one datapack).
HOME_DATAPACK: dict[Role, str] = {
    "intake": "clinical", "discharge": "clinical", "pharmacist": "pharmacy", "billing": "billing",
}


class AccessDenied(Exception):
    def __init__(self, role: Role, action: str, datapack: str):
        super().__init__(f"{role} may not {action} datapack {datapack!r}")
        self.role = role
        self.action = action
        self.datapack = datapack


class GuardedMeko:
    """Meko operations for one agent, limited to what POLICY allows its role.

    ``conversation`` is the agent's own ``(datapack_id, conversation_id)``, created with
    ``agent_id=role``. Refusals are traced into it. ``shared_enabled=False`` hides
    ``shared_learnings`` (the "isolated" arm).
    """

    def __init__(
        self,
        ops: MekoOps,
        role: Role,
        datapacks: dict[str, str],
        log: EventLog,
        conversation: tuple[str, str] | None = None,
        shared_enabled: bool = True,
    ):
        if conversation is not None and conversation[0] != datapacks.get(HOME_DATAPACK[role]):
            raise ValueError(
                f"conversation for role {role!r} must live in its home datapack "
                f"{HOME_DATAPACK[role]!r} (id {datapacks.get(HOME_DATAPACK[role])!r}), "
                f"got datapack id {conversation[0]!r}; datapacks={sorted(datapacks)}"
            )
        self.ops = ops
        self.role = role
        self.datapacks = datapacks
        self.log = log
        self.conversation = conversation
        self.shared_enabled = shared_enabled

    def _allowed(self, action: str, datapack: str) -> bool:
        if datapack == "shared_learnings" and not self.shared_enabled:
            return False
        return datapack in self.datapacks and datapack in POLICY[self.role].get(action, set())

    def check(self, action: Literal["read", "write"], datapack: str) -> str:
        """Real datapack id for ``datapack``, or log, trace and raise AccessDenied."""
        if self._allowed(action, datapack):
            return self.datapacks[datapack]
        self.log.record("access_denied", role=self.role, action=action, datapack=datapack)
        if self.conversation is not None:
            dp_id, conv_id = self.conversation
            try:
                self.ops.add_message(
                    dp_id, conv_id, self.role,
                    input=f"{action} {datapack}",
                    output=f"Refused: {self.role} may not {action} datapack {datapack}.",
                    metadata={"refused": True, "role": self.role, "action": action, "datapack": datapack},
                )
            except Exception as e:  # the refusal must stand even if the trace cannot be written
                self.log.record(
                    "refusal_trace_failed", role=self.role, action=action, datapack=datapack, error=str(e)
                )
        raise AccessDenied(self.role, action, datapack)

    def _conv_id(self) -> str:
        if self.conversation is None:
            raise ValueError("GuardedMeko has no conversation")
        return self.conversation[1]

    def search(self, datapack: str, query: str) -> SearchResult:
        dp_id = self.check("read", datapack)
        return self.ops.search(dp_id, self._conv_id(), query, agent_id=self.role)

    def add_memory(self, datapack: str, text: str, metadata: dict) -> list[str]:
        dp_id = self.check("write", datapack)
        return self.ops.add_memory(dp_id, self._conv_id(), text, metadata, agent_id=self.role)

    def add_message(
        self,
        input: str,
        output: str,
        reasoning: str = "",
        plan: str = "",
        metadata: dict | None = None,
        seed: str | None = None,
    ) -> None:
        self.check("write", HOME_DATAPACK[self.role])
        dp_id, conv_id = self.conversation or (None, None)
        if conv_id is None:
            raise ValueError("GuardedMeko has no conversation")
        self.ops.add_message(
            dp_id, conv_id, self.role, input, output,
            reasoning=reasoning, plan=plan, metadata=metadata, seed=seed,
        )

    def put_artifact(self, datapack: str, filename: str, content: bytes, content_type: str) -> str:
        dp_id = self.check("write", datapack)
        return self.ops.put_artifact(dp_id, self._conv_id(), filename, content, content_type, agent_id=self.role)
