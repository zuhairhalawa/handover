"""Capability probe: what does this Meko server offer, and do our expected tools exist?

Spends at most one datapack listing (plus a create if absent), one control conversation,
one AMP budget call and one self-learning status call. Never prints or stores the token.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from handover.meko.client import MekoClient, MekoError
from handover.meko.ops import (
    AMP_PREFIX,
    CLOUD_TOOLS,
    EXPECTED_TOOLS,
    SELFLEARNING_PREFIX,
    TOOL_AMP_BUDGET,
    TOOL_DATAPACK_CREATE,
    TOOL_DATAPACK_LIST,
    TOOL_SELFLEARNING_STATUS,
    MekoOps,
    datapack_name,
)

PROBE_DATAPACK = "showcase-guidelines"
SYNTHETIC = "Synthetic data. Not for clinical use."


@dataclass
class ProbeReport:
    tools: list[str]
    has_amp: bool
    amp_usable: bool | None
    has_selflearning: bool
    selflearning_usable: bool | None
    missing_expected: list[str]
    notes: list[str] = field(default_factory=list)


def _check(notes: list[str], label: str, present: bool, call) -> tuple[bool | None, dict | None]:
    if not present:
        return None, None
    try:
        return True, call()
    except MekoError as e:
        notes.append(f"{label} not usable: {e.message}")
        return False, None


def _amp_summary(res: dict) -> str:
    return (
        f"amp budget: tier={res.get('tier')} next_tier={res.get('next_tier')} "
        f"used_cores={res.get('used_cores')} max_cores={res.get('max_cores')} at_limit={res.get('at_limit')}"
    )


def _selflearning_summary(res: dict) -> str:
    quality = res.get("quality") or {}
    todos = [str(t.get("id")) for t in res.get("todos") or [] if isinstance(t, dict)]
    return (
        f"selflearning: quality searches={quality.get('searches')} high={quality.get('high')} "
        f"pct={quality.get('pct')}; todo ids: {', '.join(todos) or 'none'}"
    )


def run_probe(ops: MekoOps, client: MekoClient, out_dir: Path, target: str) -> ProbeReport:
    schemas = client.list_tools()
    names = sorted(t["name"] for t in schemas)
    nameset = set(names)
    notes: list[str] = []

    if {TOOL_DATAPACK_LIST, TOOL_DATAPACK_CREATE} <= nameset:
        try:
            listing = ops.list_datapacks()  # the only datapack_list call; reused by ensure_datapack
            existing = sorted(datapack_name(d) for d in listing)
            notes.append(f"existing datapacks ({len(existing)}): {', '.join(existing) or 'none'}")
            ops.ensure_datapack(PROBE_DATAPACK, known=listing)
            notes.append(f"datapack {PROBE_DATAPACK!r} present")
        except MekoError as e:
            notes.append(f"datapack check failed: {e.message}")
    else:
        notes.append(f"datapack check skipped: {TOOL_DATAPACK_LIST}/{TOOL_DATAPACK_CREATE} missing")

    amp_usable, amp = _check(notes, TOOL_AMP_BUDGET, TOOL_AMP_BUDGET in nameset, ops.amp_budget)
    if amp is not None:
        notes.append(_amp_summary(amp))
    sl_usable, sl = _check(
        notes, TOOL_SELFLEARNING_STATUS, TOOL_SELFLEARNING_STATUS in nameset, ops.selflearning_status
    )
    if sl is not None:
        notes.append(_selflearning_summary(sl))

    report = ProbeReport(
        tools=names,
        has_amp=any(n.startswith(AMP_PREFIX) for n in names),
        amp_usable=amp_usable,
        has_selflearning=any(n.startswith(SELFLEARNING_PREFIX) for n in names),
        selflearning_usable=sl_usable,
        # The showcase's self-learning and AMP tools exist on Meko Cloud only.
        missing_expected=sorted((EXPECTED_TOOLS | (CLOUD_TOOLS if target == "cloud" else frozenset())) - nameset),
        notes=notes,
    )

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"meko-tools-{target}.json").write_text(
        json.dumps(schemas, indent=2, sort_keys=True), encoding="utf-8"
    )
    (out_dir / f"meko-probe-{target}.md").write_text(_markdown(report, target), encoding="utf-8")
    return report


def _usable(v: bool | None) -> str:
    return "n/a (tool absent)" if v is None else "yes" if v else "no"


def _markdown(r: ProbeReport, target: str) -> str:
    lines = [
        f"# Meko capability probe: {target}",
        "",
        SYNTHETIC,
        "",
        f"- Tools offered: {len(r.tools)}",
        f"- Missing expected tools: {', '.join(r.missing_expected) or 'none'}",
        f"- AMP tools present: {r.has_amp}; usable: {_usable(r.amp_usable)}",
        f"- Self-learning tools present: {r.has_selflearning}; usable: {_usable(r.selflearning_usable)}",
        "",
        "## Notes",
        *[f"- {n}" for n in r.notes],
        "",
        "## Tools",
        *[f"- `{n}`" for n in r.tools],
        "",
    ]
    return "\n".join(lines)
