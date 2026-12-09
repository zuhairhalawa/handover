"""Backend-neutral model types. History is backend-native: the runner only appends what a
backend's ``assistant_message`` / ``tool_results_message`` return, and never edits it."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Stop = Literal["end", "tool_use", "max_tokens", "refusal", "bad_tool_json"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ModelTurn:
    text: str
    tool_calls: list[ToolCall]
    input_tokens: int
    output_tokens: int
    model: str
    stop: Stop
    raw: Any = field(default=None, repr=False)
    reasoning: str = ""  # readable thinking (summaries), if the backend returns any
    # Of input_tokens, how many were read from or written to the prompt cache (priced apart from the rest).
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class ModelClient(Protocol):
    def complete(self, system: str, history: list[dict], tools: list[ToolSpec]) -> ModelTurn: ...

    def assistant_message(self, turn: ModelTurn) -> dict: ...

    def tool_results_message(self, results: list[tuple[str, str, bool]]) -> dict: ...
