"""A model that replays fixed turns, for tests."""
from __future__ import annotations

import copy

from handover.models.base import ModelTurn, ToolSpec


class ScriptedModel:
    def __init__(self, turns: list[ModelTurn]):
        self.turns = list(turns)
        self.seen: list[list[dict]] = []  # a copy of the history at each call
        self.tools_seen: list[list[ToolSpec]] = []

    def complete(self, system: str, history: list[dict], tools: list[ToolSpec]) -> ModelTurn:
        if not self.turns:
            raise RuntimeError("ScriptedModel has no turns left")
        self.seen.append(copy.deepcopy(history))
        self.tools_seen.append(list(tools))
        return self.turns.pop(0)

    def assistant_message(self, turn: ModelTurn) -> dict:
        return {
            "role": "assistant",
            "content": turn.text,
            "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
        }

    def tool_results_message(self, results: list[tuple[str, str, bool]]) -> dict:
        return {"role": "tool_results",
                "results": [{"id": i, "content": c, "is_error": e} for i, c, e in results]}
