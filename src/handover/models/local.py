"""Local backend: an OpenAI-compatible chat completions server (LM Studio, llama-server)."""
from __future__ import annotations

import json

import openai

from handover.models.base import ModelTurn, Stop, ToolCall, ToolSpec

# OpenAI wants one "tool" message per call; the protocol returns one dict per batch, so the
# batch is stored as this wrapper in history and expanded when the request is built.
TOOL_BATCH = "tool_batch"


TIMEOUT_S = 180.0  # a slow local model may take minutes per turn, but never hang forever
MAX_RETRIES = 2
# LM Studio answers 400 when the model's raw output does not parse into its chat format
# ("does not match the expected peg-native format", seen with gpt-oss-20b). Sampling again
# usually parses, so a 400 gets this many fresh attempts before it is raised.
RESAMPLE_ON_400 = 2


class LocalModel:
    def __init__(self, base_url: str, model: str, client: openai.OpenAI | None = None,
                 max_tokens: int | None = None):
        self.model = model
        self.max_tokens = max_tokens  # None: the server's default
        # Local servers ignore the key, but the client requires one.
        self.client = client if client is not None else openai.OpenAI(
            base_url=base_url, api_key="not-needed", timeout=TIMEOUT_S, max_retries=MAX_RETRIES)

    @staticmethod
    def _expand(history: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in history:
            if m.get("role") == TOOL_BATCH:
                out.extend(m["messages"])
            else:
                out.append(m)
        return out

    def complete(self, system: str, history: list[dict], tools: list[ToolSpec]) -> ModelTurn:
        kwargs: dict = dict(
            model=self.model,
            messages=[{"role": "system", "content": system}, *self._expand(history)],
        )
        if self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        if tools:
            kwargs["tools"] = [
                {"type": "function",
                 "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
                for t in tools
            ]
            kwargs["tool_choice"] = "auto"
        for attempt in range(RESAMPLE_ON_400 + 1):
            try:
                resp = self.client.chat.completions.create(**kwargs)
                break
            except openai.BadRequestError:
                if attempt == RESAMPLE_ON_400:
                    raise
        choice = resp.choices[0]
        msg = choice.message
        usage = getattr(resp, "usage", None)
        calls: list[ToolCall] = []
        bad = False
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except (json.JSONDecodeError, TypeError):
                args = None
            if not isinstance(args, dict):
                bad = True
                args = {}
            calls.append(ToolCall(tc.id, tc.function.name, args))
        stop: Stop
        if getattr(msg, "refusal", None):
            stop = "refusal"
        elif bad:
            stop = "bad_tool_json"
        elif choice.finish_reason == "length":
            stop = "max_tokens"
        elif calls:
            stop = "tool_use"
        else:
            stop = "end"
        return ModelTurn(
            text=msg.content or "",
            tool_calls=calls,
            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            model=str(getattr(resp, "model", None) or self.model),
            stop=stop,
            raw=msg,
            reasoning=str(getattr(msg, "reasoning_content", None) or ""),
        )

    def assistant_message(self, turn: ModelTurn) -> dict:
        msg = turn.raw
        out: dict = {"role": "assistant", "content": msg.content}
        if msg.tool_calls:
            # Keep the raw argument strings (even broken ones) so history matches what the model said.
            out["tool_calls"] = [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls
            ]
        return out

    def tool_results_message(self, results: list[tuple[str, str, bool]]) -> dict:
        return {"role": TOOL_BATCH, "messages": [
            {"role": "tool", "tool_call_id": i, "content": f"Error: {c}" if e else c} for i, c, e in results
        ]}
