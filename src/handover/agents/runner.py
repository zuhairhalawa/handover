"""The agent tool loop. Backend-neutral: it only talks to a ModelClient.

The loop ends when the model calls ``submit_findings`` with valid arguments. Bad tool calls
(unknown tool, broken JSON, schema mismatch, invalid findings) get an error tool result; two
consecutive bad turns end the agent as ``incomplete`` (``bad_tool_calls``). Access and query
refusals are ordinary error results the agent can work around. ``BudgetExceeded`` stops the agent.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Callable

from handover.access import AccessDenied
from handover.agents.types import AgentContext, AgentResult, Findings
from handover.meddb.base import QueryDenied, QueryError
from handover.meko.budget import BudgetExceeded
from handover.meko.client import MekoError
from handover.meko.redact import redact
from handover.models.base import ModelClient, ModelTurn, ToolCall, ToolSpec

SUBMIT_FINDINGS = "submit_findings"
MAX_BAD_TURNS = 2
MAX_REASONING_CHARS = 4000  # kept from the end
MAX_RECALLED = 12  # searches kept in the trace
MAX_SQL = 12  # sql calls kept in the trace (latest)
TOOL_RESULT_CHARS = 2048  # tool result text kept in each tool_call event
SQL_TOOL = "sql"

_FLAG_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string"},
        "drugs": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "string"},
        "source": {"type": "string", "enum": ["guideline", "learning", "own_knowledge"]},
        "source_ref": {"anyOf": [{"type": "string"}, {"type": "null"}]},  # documented strict form
        "severity": {"type": "string", "enum": ["high", "medium", "low"]},
        "lesson": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "required": ["kind", "drugs", "evidence", "source", "source_ref", "severity", "lesson"],
    "additionalProperties": False,
}

SUBMIT_SPEC = ToolSpec(
    name=SUBMIT_FINDINGS,
    description=(
        "Submit your final findings for this admission. Call this exactly once, when you are done. "
        "Each flag names the drugs involved, the evidence from the record, where the rule came from "
        "(guideline, learning or own_knowledge, with source_ref naming it or null), a severity, and lesson: "
        "null unless your instructions ask you to write one."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "flags": {"type": "array", "items": _FLAG_SCHEMA},
            "missing_info": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
        },
        "required": ["flags", "missing_info", "summary"],
        "additionalProperties": False,
    },
)

NUDGE = f"Continue with the tools. When you are done, call {SUBMIT_FINDINGS} with your findings."
STEPS_LEFT_NOTE = ("[Note from the system: {n} steps left. Make any required record call now, then call "
                   f"{SUBMIT_FINDINGS}. Unfinished work is lost.]")
STEPS_LEFT_AT = 2
# A model can get stuck sending the same call again and again (seen with a local model: 12 identical
# queries, then the step limit). The call is answered from the first result instead of being re-run.
REPEAT_NOTE = ("[Note from the system: you already made this exact call at step {n}. The answer has not changed and "
               "is repeated below. Do not send it again: use what you have, try something different, or call "
               f"{SUBMIT_FINDINGS}.]")

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
    "array": (list,), "object": (dict,), "null": (type(None),),
}


@dataclass
class Tool:
    spec: ToolSpec
    handler: Callable[[AgentContext, dict], str]


def _type_ok(value, expected) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        types = _JSON_TYPES.get(name)
        if types is None:
            return True  # unknown type keyword: do not reject
        if isinstance(value, bool) and name in ("integer", "number"):
            continue
        if isinstance(value, types):
            return True
    return False


def validate_args(schema: dict, args: dict) -> str | None:
    """Minimal check (required keys, top-level types, no extra keys when forbidden); None if fine."""
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    props: dict = schema.get("properties", {})
    missing = [k for k in schema.get("required", []) if k not in args]
    if missing:
        return f"missing required argument(s): {', '.join(missing)}"
    if schema.get("additionalProperties") is False:
        extra = sorted(set(args) - set(props))
        if extra:
            return f"unknown argument(s): {', '.join(extra)}"
    for key, value in args.items():
        expected = props.get(key, {}).get("type")
        if expected is not None and not _type_ok(value, expected):
            return f"argument {key!r} must be of type {expected}"
    return None


def _redacted(value):
    """``value`` with account ids and e-mail addresses removed from every string, at any depth."""
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    return redact(value) if isinstance(value, str) else value


def _clip_result(content: str) -> str:
    content = redact(content)
    return content if len(content) <= TOOL_RESULT_CHARS else content[:TOOL_RESULT_CHARS] + "..."


def _sql_entry(args, content: str, is_error: bool) -> dict:
    """One compact trace line for a sql call: the query and how many rows came back (None on error)."""
    args = args if isinstance(args, dict) else {}
    query = args.get("query")
    if not isinstance(query, str):
        query = next((v for v in args.values() if isinstance(v, str)), "")
    entry: dict = {"query": redact(query), "n_rows": None}
    if is_error:
        entry["error"] = redact(content)[:200]
        return entry
    try:
        rows = json.loads(content)
        entry["n_rows"] = len(rows) if isinstance(rows, list) else 1
    except ValueError:
        entry["n_rows"] = 0  # "No rows."
    return entry


def run_agent(
    ctx: AgentContext,
    model: ModelClient,
    system: str,
    task: str,
    tools: list[Tool],
    max_steps: int = 12,
) -> AgentResult:
    started = time.monotonic()
    by_name: dict[str, Tool] = {}
    for t in [*tools, *ctx.extra_tools]:
        by_name[t.spec.name] = t
    by_name.pop(SUBMIT_FINDINGS, None)
    specs = [t.spec for t in by_name.values()] + [SUBMIT_SPEC]
    conv_id = ctx.conversation[1]

    history: list[dict] = [{"role": "user", "content": task}]
    texts: list[str] = []
    steps = input_tokens = output_tokens = n_tool_calls = 0
    bad_streak = 0
    findings: Findings | None = None
    reason: str | None = None
    sql_calls: list[dict] = []
    answered: dict[str, tuple[int, str, bool]] = {}  # call signature -> (step, content, is_error)

    def call_tool(call: ToolCall) -> tuple[str, bool, bool]:
        """(content, is_error, is_bad_call) for one call. BudgetExceeded propagates."""
        nonlocal findings
        if call.name != SUBMIT_FINDINGS:
            sig = call.name + " " + json.dumps(call.arguments, sort_keys=True, default=str)
            if sig in answered:
                first_step, content, is_error = answered[sig]
                return f"{REPEAT_NOTE.format(n=first_step)}\n\n{content}", is_error, False
            content, is_error, is_bad = run_tool(call)
            if not is_bad:
                answered[sig] = (steps, content, is_error)
            return content, is_error, is_bad
        return run_tool(call)

    def run_tool(call: ToolCall) -> tuple[str, bool, bool]:
        nonlocal findings
        if call.name == SUBMIT_FINDINGS:
            problem = validate_args(SUBMIT_SPEC.input_schema, call.arguments)
            if problem is None:
                try:
                    findings = Findings.from_dict(call.arguments)
                except ValueError as e:
                    problem = str(e)
            if problem is not None:
                return (f"Invalid {SUBMIT_FINDINGS} arguments: {problem}. "
                        f"Fix them and resubmit with {SUBMIT_FINDINGS}.", True, True)
            return "Findings received.", False, False
        tool = by_name.get(call.name)
        if tool is None:
            names = ", ".join([*by_name, SUBMIT_FINDINGS])
            return f"Unknown tool {call.name!r}. Available tools: {names}.", True, True
        problem = validate_args(tool.spec.input_schema, call.arguments)
        if problem is not None:
            return f"Bad arguments for {call.name}: {problem}.", True, True
        try:
            out = tool.handler(ctx, call.arguments)
        except BudgetExceeded:
            raise
        except (AccessDenied, QueryDenied, QueryError, MekoError) as e:
            return f"{type(e).__name__}: {e}", True, False
        except Exception as e:  # noqa: BLE001 - a crashing tool must not crash the patient run
            ctx.log.record("tool_crashed", role=ctx.role, admission_id=ctx.admission_id, tool=call.name,
                           error_type=type(e).__name__, error=str(e))
            return f"Tool {call.name} failed: {type(e).__name__}: {e}", True, False
        return (out if isinstance(out, str) else str(out)), False, False

    try:
        while findings is None:
            if steps >= max_steps:
                reason = "max_steps"
                break
            steps += 1
            try:
                # On the last step only submit_findings is offered, so the agent hands in what it has.
                turn: ModelTurn = model.complete(system, history, [SUBMIT_SPEC] if steps == max_steps else specs)
            except BudgetExceeded:
                raise
            except Exception as e:  # noqa: BLE001 - a backend failure ends this agent, not the run
                ctx.log.record("model_error", role=ctx.role, admission_id=ctx.admission_id, step=steps,
                               error_type=type(e).__name__, error=str(e))
                reason = "model_error"
                break
            input_tokens += turn.input_tokens
            output_tokens += turn.output_tokens
            try:
                ctx.meko.ops.track_tokens(conv_id, name=f"{ctx.role}-turn-{steps}", model=turn.model,
                                          input_tokens=turn.input_tokens, output_tokens=turn.output_tokens)
            except MekoError as e:
                ctx.log.record("track_tokens_failed", role=ctx.role, admission_id=ctx.admission_id,
                               step=steps, error=str(e))
            cached = ({"cache_read_tokens": turn.cache_read_tokens, "cache_write_tokens": turn.cache_write_tokens}
                      if turn.cache_read_tokens or turn.cache_write_tokens else {})
            ctx.log.record("model_turn", role=ctx.role, admission_id=ctx.admission_id, step=steps,
                           model=turn.model, stop=turn.stop, input_tokens=turn.input_tokens,
                           output_tokens=turn.output_tokens, tools=[c.name for c in turn.tool_calls], **cached)
            for part in (turn.reasoning, turn.text):
                if part and part.strip():
                    texts.append(part.strip())
            if turn.stop == "refusal":
                reason = "refusal"
                break

            history.append(model.assistant_message(turn))
            if not turn.tool_calls:
                # A text-only answer (or one cut off): ask for tools / findings; counts as a bad turn.
                history.append({"role": "user", "content": NUDGE})
                bad_turn = True
            elif turn.stop in ("bad_tool_json", "max_tokens"):
                # Answer every call (the history must stay valid) but run none of them.
                why = ("Your tool call arguments were not valid JSON." if turn.stop == "bad_tool_json"
                       else "Your reply was cut off before the tool call was complete.")
                msg = f"{why} Send the tool call again with a valid JSON object."
                n_tool_calls += len(turn.tool_calls)
                history.append(model.tool_results_message([(c.id, msg, True) for c in turn.tool_calls]))
                bad_turn = True
            else:
                results: list[tuple[str, str, bool]] = []
                all_bad = True
                for call in turn.tool_calls:
                    n_tool_calls += 1
                    content, is_error, is_bad = call_tool(call)
                    ctx.log.record("tool_call", role=ctx.role, admission_id=ctx.admission_id, step=steps,
                                   tool=call.name, args=_redacted(call.arguments), is_error=is_error,
                                   content=_clip_result(content))
                    if call.name == SQL_TOOL:
                        sql_calls.append(_sql_entry(call.arguments, content, is_error))
                    results.append((call.id, content, is_error))
                    all_bad = all_bad and is_bad
                if findings is None and results and max_steps - steps == STEPS_LEFT_AT:
                    cid, content, err = results[-1]
                    results[-1] = (cid, f"{content}\n\n{STEPS_LEFT_NOTE.format(n=STEPS_LEFT_AT)}", err)
                history.append(model.tool_results_message(results))
                bad_turn = all_bad and findings is None
            if bad_turn:
                bad_streak += 1
                if bad_streak >= MAX_BAD_TURNS and findings is None:
                    reason = "bad_tool_calls"
                    break
            else:
                bad_streak = 0
    except BudgetExceeded as e:
        ctx.log.record("agent_budget_exceeded", role=ctx.role, admission_id=ctx.admission_id,
                       category=e.category)
        reason = "budget"

    status = "ok" if findings is not None else "incomplete"
    if status == "ok":
        reason = None
    summary = findings.summary if findings is not None else f"Incomplete: {reason}."
    reasoning = "\n\n".join(texts)
    if len(reasoning) > MAX_REASONING_CHARS:
        reasoning = "..." + reasoning[-(MAX_REASONING_CHARS - 3):]
    metadata = {
        "flags": findings.to_dict()["flags"] if findings is not None else [],
        "missing_info": findings.missing_info if findings is not None else [],
        "status": status,
        "reason": reason,
        "admission_id": ctx.admission_id,
        "recalled": ctx.recalled[-MAX_RECALLED:],  # the latest searches, closest to the decision
        "sql": sql_calls[-MAX_SQL:],  # the latest queries and their row counts
        "tokens": {"input": input_tokens, "output": output_tokens},
    }

    def write_final(md: dict) -> None:
        ctx.meko.add_message(input=task, output=summary, reasoning=reasoning, metadata=md)

    try:
        try:
            write_final(metadata)
        except MekoError as e:  # maybe the recall payload was refused: retry once without it
            ctx.log.record("recalled_dropped", role=ctx.role, admission_id=ctx.admission_id, error=str(e))
            smaller = {**{k: v for k, v in metadata.items() if k != "recalled"}, "recalled_dropped": True}
            try:
                write_final(smaller)
            except MekoError as e2:
                # Meko Cloud refuses a message whose text looks like a database attack (a query with
                # UNION SELECT got HTTP 403, 8 Dec 2026). The query text is left out, not disguised: the
                # row counts stay in the message and the full queries stay in the local event log.
                ctx.log.record("sql_text_dropped", role=ctx.role, admission_id=ctx.admission_id, error=str(e2))
                write_final({**smaller, "sql_text_dropped": True,
                             "sql": [{"n_rows": c.get("n_rows"), **({"error": True} if "error" in c else {})}
                                     for c in smaller["sql"]]})
    except BudgetExceeded as e:
        # The trace could not be saved: the agent is incomplete, but its findings are kept.
        ctx.log.record("final_message_failed", role=ctx.role, admission_id=ctx.admission_id,
                       error_type=type(e).__name__, error=str(e))
        status, reason = "incomplete", "budget"
    except (MekoError, AccessDenied) as e:
        ctx.log.record("final_message_failed", role=ctx.role, admission_id=ctx.admission_id,
                       error_type=type(e).__name__, error=str(e))

    result = AgentResult(
        role=ctx.role, findings=findings, status=status, reason=reason, steps=steps,
        input_tokens=input_tokens, output_tokens=output_tokens, tool_calls=n_tool_calls,
        seconds=round(time.monotonic() - started, 3),
    )
    ctx.log.record("agent_done", role=ctx.role, admission_id=ctx.admission_id, status=status,
                   reason=reason, steps=steps, tool_calls=n_tool_calls)
    return result
