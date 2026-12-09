"""Claude backend (Anthropic Messages API, beta namespace for server-side fallback)."""
from __future__ import annotations

from typing import Any

import anthropic

from handover.models.base import ModelTurn, Stop, ToolCall, ToolSpec

MODEL = "claude-opus-5-5"
MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"  # pairs with fallbacks="default" (not the array form)
# Opus 5.5 omits thinking text by default; "summarized" returns readable summaries (no beta needed).
THINKING = {"type": "adaptive", "display": "summarized"}
# An agent's requests in one stage share a growing prefix (tools, system, earlier turns). This marks the
# last block of each request, so the next request reads that prefix from the cache at a fraction of the price.
CACHE = {"type": "ephemeral"}


class ClaudeModel:
    def __init__(self, effort: str = "medium", client: anthropic.Anthropic | None = None):
        self.effort = effort
        self.client = client if client is not None else anthropic.Anthropic(timeout=180.0, max_retries=2)

    def complete(self, system: str, history: list[dict], tools: list[ToolSpec]) -> ModelTurn:
        resp = self.client.beta.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=history,
            tools=[
                {"name": t.name, "description": t.description, "input_schema": t.input_schema, "strict": True}
                for t in tools
            ],
            tool_choice={"type": "auto"},
            cache_control=CACHE,
            thinking=THINKING,
            output_config={"effort": self.effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        usage = resp.usage
        fresh, read, written = (int(getattr(usage, k, 0) or 0) for k in
                                ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        base: dict[str, Any] = dict(
            # Everything the model read. The API reports cached tokens apart from the rest.
            input_tokens=fresh + read + written,
            cache_read_tokens=read,
            cache_write_tokens=written,
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            model=str(getattr(resp, "model", MODEL) or MODEL),
            raw=resp,
        )
        # Check stop_reason before reading content: a refusal may carry empty or partial content.
        if resp.stop_reason == "refusal":
            return ModelTurn(text="", tool_calls=[], stop="refusal", **base)
        text = "".join(b.text for b in resp.content if b.type == "text")
        reasoning = "\n\n".join(
            b.thinking for b in resp.content if b.type == "thinking" and getattr(b, "thinking", "")
        )
        calls = [ToolCall(b.id, b.name, dict(b.input or {})) for b in resp.content if b.type == "tool_use"]
        stop: Stop
        if resp.stop_reason == "max_tokens":
            stop = "max_tokens"
        elif resp.stop_reason == "tool_use" or calls:
            stop = "tool_use"
        else:
            stop = "end"
        return ModelTurn(text=text, tool_calls=calls, stop=stop, reasoning=reasoning, **base)

    def assistant_message(self, turn: ModelTurn) -> dict:
        # The full content, thinking and fallback blocks included, unchanged (append-only history).
        return {"role": "assistant", "content": turn.raw.content}

    def tool_results_message(self, results: list[tuple[str, str, bool]]) -> dict:
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": i, "content": c, "is_error": e} for i, c, e in results
        ]}
