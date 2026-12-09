"""Fresh-process auditor: rebuild one patient's story from Meko alone. Synthetic data only.

``audit`` takes a ``MekoOps`` and the datapack ids, nothing else: no event log, no ledger, no
results file. It lists each home datapack's conversations for the session, reads them back with
``conversation_get`` and rebuilds the timeline per agent. The one local file it can touch is the
knowledge registry that ``MekoOps.list_knowledge`` reads (Meko has no list-documents tool).
It must not import ``handover.events`` or ``handover.learning``; the few constants it needs are
repeated below on purpose.
"""
from __future__ import annotations

import json
import re

from handover.meko.client import MekoError
from handover.meko.ops import MekoOps
from handover.meko.redact import redact

NOTICE = "Synthetic data. Not for clinical use."
PIPELINE = ("intake", "pharmacist", "discharge", "billing")
HOME = {"intake": "clinical", "pharmacist": "pharmacy", "discharge": "clinical", "billing": "billing"}
KNOWLEDGE_PACKS = ("guidelines", "shared_learnings")
NOT_EXPOSED = ("not recorded in this conversation (conversation_get exposes no token fields; the agent's final "
               "message metadata carries them for runs made by this engine)")
CLIP = 240
_DOC_LINE = re.compile(r"^Document:\s*(.+)$", re.M)


def _clip(text, n: int = CLIP) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[:n] + "..."


def _band_text(band) -> str:
    """Meko's match band for a search, or a plain statement that it gave none (local Meko)."""
    return f"match band **{band}**" if band else "no match band returned"


def _meta(msg: dict) -> dict:
    m = msg.get("metadata")
    if isinstance(m, str):
        try:
            m = json.loads(m)
        except ValueError:
            return {}
    return m if isinstance(m, dict) else {}


def _find(pattern: str, text: str) -> str:
    m = re.search(pattern, text or "", re.M)
    return m.group(1).strip() if m else ""


class _Conv:
    def __init__(self, role: str, datapack: str, row: dict, data: dict):
        self.role, self.datapack, self.row, self.data = role, datapack, row, data
        self.id = str(row["id"])
        self.messages = [m for m in data.get("messages") or [] if isinstance(m, dict)]


def audit(ops: MekoOps, datapack_ids: dict[str, str], session_id: str, flag_index: int | None = None,
          billing_ops: MekoOps | None = None, replay: bool = False) -> str:
    parts = session_id.split("/")
    run_id, arm, admission = (parts + ["", "", ""])[:3] if len(parts) >= 3 else ("", "", parts[-1])
    out: list[str] = [f"# Audit of {session_id}", "", NOTICE, "",
                      "Rebuilt from Meko alone in a fresh process: conversations, messages, memories and "
                      "knowledge documents. No event log, ledger or results file was read. The only local "
                      f"file that may be read is the knowledge registry ({ops.registry_path}) that MekoOps owns, "
                      "because Meko has no list-documents tool (learning documents are found by searching Meko; the registry is "
                      "only an extra). Every Meko call needs a conversation, so this audit opens one control "
                      "conversation (handover-control) per account; that is unavoidable.", ""]
    notes: list[str] = []

    def ops_for(role: str) -> MekoOps:
        return billing_ops if role == "billing" and billing_ops is not None else ops

    # -- find and read this patient's conversations -------------------------------------------
    listings: dict[tuple[int, str], list[dict]] = {}
    convs: list[_Conv] = []
    for role in PIPELINE:
        o, dp = ops_for(role), datapack_ids.get(HOME[role])
        if not dp:
            notes.append(f"{role}: no {HOME[role]} datapack id given.")
            continue
        try:
            rows = listings.setdefault((id(o), dp), o.list_conversations(dp, session_id))
            for row in [r for r in rows if r.get("agent_id") == role and r.get("id")]:
                convs.append(_Conv(role, dp, row, o.get_conversation(dp, str(row["id"]), agent_id=row["agent_id"])))
        except MekoError as e:
            notes.append(f"{role}: Meko refused or failed the read: {e}")
        if not any(c.role == role for c in convs) and not any(n.startswith(f"{role}:") for n in notes):
            notes.append(f"{role}: no conversation found for this session.")
    out += ["## Timeline", ""]
    flags: list[tuple[int, _Conv, dict]] = []
    refusals: list[tuple[_Conv, dict, dict]] = []
    approvals: list[tuple[_Conv, dict, dict]] = []
    for c in convs:
        out += [f"### {c.role} (conversation {c.id}, datapack {c.datapack}, {len(c.messages)} messages)", ""]
        for i, m in enumerate(c.messages, 1):
            md = _meta(m)
            tags = [f"status={md['status']}" + (f" ({md['reason']})" if md.get("reason") else "")] \
                if "status" in md else []
            if md.get("refused"):
                tags.append("REFUSED")
                refusals.append((c, m, md))
            for k in ("learning_approved", "learning_revoked"):
                if md.get(k):
                    tags.append(f"{k}={md[k]}")
                    approvals.append((c, m, md))
            out.append(f"{i}. {' | '.join(tags) or 'message'}")
            out.append(f"   - input: {_clip(m.get('input'))}")
            out.append(f"   - output: {_clip(m.get('output'))}")
            if m.get("reasoning"):
                out.append(f"   - reasoning: {_clip(m['reasoning'])}")
            if m.get("plan"):
                out.append(f"   - plan: {_clip(m['plan'] if isinstance(m['plan'], str) else '; '.join(map(str, m['plan'])))}")
            for f in md.get("flags") or []:
                flags.append((len(flags), c, f))
                out.append(f"   - flag #{len(flags) - 1}: [{f.get('severity')}] {f.get('kind')} | drugs: "
                           f"{', '.join(f.get('drugs') or [])} | source: {f.get('source')}"
                           f"{(': ' + str(f['source_ref'])) if f.get('source_ref') else ''}")
                out.append(f"     evidence: {_clip(f.get('evidence'))}")
            if md.get("missing_info"):
                out.append(f"   - missing info: {_clip('; '.join(map(str, md['missing_info'])))}")
        out.append("")
    out += [f"Not found: {n}" for n in notes] + ([""] if notes else [])

    # -- tokens ---------------------------------------------------------------------------------
    out += ["## Tokens", ""]
    for c in convs:
        toks = [t for m in c.messages if isinstance(t := _meta(m).get("tokens"), dict)]
        if toks:
            out.append(f"- {c.role}: {sum(int(t.get('input') or 0) for t in toks):,} in / "
                       f"{sum(int(t.get('output') or 0) for t in toks):,} out (from the final message metadata)")
        else:
            out.append(f"- {c.role}: {NOT_EXPOSED}")
    out.append("")

    # -- recalled items --------------------------------------------------------------------------
    chosen = flags if flag_index is None else [t for t in flags if t[0] == flag_index]
    if flag_index is not None and not chosen:
        raise ValueError(f"no flag #{flag_index} in this session (found {len(flags)} flags)")
    out += ["## Recalled at decision time", "",
            "What each agent's searches returned when it ran, as written into its final message in Meko.", ""]
    shown_recall = False
    for c in convs:
        for m in c.messages:
            md = _meta(m)
            if not md.get("recalled") or (flag_index is not None and c is not chosen[0][1]):
                continue
            cites = {str(f.get(k)) for _, cc, f in (chosen if flag_index is not None else flags) if cc is c
                     for k in ("source_ref", "source_ref_raw") if f.get(k)}
            for r in md["recalled"]:
                shown_recall = True
                out.append(f"- {c.role} searched {r.get('datapack')} for {r.get('query')!r}: "
                           f"{_band_text(r.get('match_quality'))}, {len(r.get('hits') or [])} hits")
                for h in r.get("hits") or []:
                    cited = h.get("id") in cites or h.get("doc") in cites or (h.get("document_id") or None) in cites
                    out.append(f"  - score {h.get('score')} ({h.get('source')}) {h.get('doc') or h.get('id')}"
                               f"{' <- cited by the flag' if cited else ''}: {_clip(h.get('text'), 120)}")
    if not shown_recall:
        out.append("No recorded searches in this session.")
    out.append("")
    if replay:
        out += ["## Replayed now (not what the agent saw)", "",
                "Each flag's query (drugs and kind) searched again now. Bands and scores here come from this "
                "search, not from the agent's run.", ""]
        for n, c, f in chosen:
            query = " ".join([*(f.get("drugs") or []), str(f.get("kind", "")).replace("_", " ")])
            out += [f"### Flag #{n} by {c.role}: {f.get('kind')} (query: {query!r})", ""]
            if c.role == "billing":
                out += ["Billing may not search knowledge datapacks.", ""]
                continue
            for pack in KNOWLEDGE_PACKS:
                if pack not in datapack_ids:
                    continue
                if pack == "shared_learnings" and arm == "isolated":
                    out += [f"- {pack}: hidden from agents in the isolated arm; not searched.", ""]
                    continue
                try:
                    res = ops.search(datapack_ids[pack], c.id, query, agent_id=c.role)
                except MekoError as e:
                    out += [f"- {pack}: search failed: {e}", ""]
                    continue
                out.append(f"- {pack}: {_band_text(res.match_quality)}, {len(res.hits)} hits")
                for h in sorted(res.hits, key=lambda h: -h.score)[:5]:
                    out.append(f"  - score {h.score:.2f} ({h.source}) {_find(_DOC_LINE.pattern, h.text) or h.id}")
                out.append("")

    # -- learnings -------------------------------------------------------------------------------
    out += ["## Learnings", ""]
    if not approvals:
        out += ["No learning was approved or revoked in this session's conversations.", ""]
    shared = datapack_ids.get("shared_learnings")
    for c, m, md in approvals:
        revoked = bool(md.get("learning_revoked"))
        cid = str(md.get("learning_revoked") or md.get("learning_approved"))
        name = f"learning-{run_id}-{cid}"
        out.append(f"### {cid}: {'revoked' if revoked else 'approved'} (raised by {c.role})")
        out.append(f"- Message: {_clip(m.get('output'))}")
        text = ""
        if shared:
            try:
                res = ops.search(shared, c.id, f"Document: {name}", agent_id=c.role)
                text = next((h.text for h in res.hits if f"Document: {name}" in h.text), "")
            except MekoError as e:
                out.append(f"- Knowledge search failed: {e}")
        reviewer = _find(r"Approved by (.+?)\.?$", str(m.get("output") or ""))
        when, source = "", "approval message"
        if text:
            out.append(f"- Knowledge document {name} found in shared_learnings by search.")
            reviewer = _find(r"^Reviewed by:\s*(.+)$", text) or reviewer
            when = _find(r"^Date:\s*(.+)$", text)
            if ev := _find(r"^Evidence:\s*(.+)$", text):
                out.append(f"- Evidence in the document: {_clip(ev)}")
            source = "the knowledge document text"
        else:
            try:  # extra: the local registry may still know the document
                doc = next((d for d in ops.list_knowledge(shared) if d["name"] == name), None) if shared else None
            except MekoError:
                doc = None
            if doc is not None:
                reviewer = (doc.get("metadata") or {}).get("reviewer") or reviewer
                source = "registry metadata"
                out.append(f"- Knowledge document {name} is in the local registry but search did not return it.")
            else:
                out.append(f"- Knowledge document {name}: search returned nothing"
                           f"{' (consistent with the revoke)' if revoked else ''}.")
        if revoked:
            out.append(f"- Revoked: {_clip(md.get('reason') or m.get('output'))}")
        else:
            out.append(f"- Approved by **{reviewer or 'unknown'}**{(' on ' + when) if when else ''} (from {source}).")
        out.append("")

    # -- refusals --------------------------------------------------------------------------------
    out += ["## Refusals", ""]
    if not refusals:
        out.append("No refusals recorded in this session's conversations.")
    for c, m, md in refusals:
        out.append(f"- {c.role} was refused to {md.get('action')} datapack {md.get('datapack')!r}: "
                   f"{_clip(m.get('output'))}")
    out.append("")

    # -- memories --------------------------------------------------------------------------------
    out += ["## Memories", ""]
    rules = {str(m.get("output") or "").rsplit(" Approved by", 1)[0] for _, m, md in approvals}
    shown = 0
    for logical in ("clinical", "pharmacy", "billing"):
        o, dp = (billing_ops if logical == "billing" and billing_ops else ops), datapack_ids.get(logical)
        if not dp:
            continue
        try:
            rows = o.list_memories(dp)
        except MekoError as e:
            out.append(f"- {logical}: could not list memories: {e}")
            continue
        for r in rows:
            text = str(r.get("text") or r.get("data") or "")
            if admission and re.search(rf"\b{re.escape(admission)}\b", text) or text in rules:
                shown += 1
                out.append(f"- {logical} memory {r.get('id')}: {_clip(text)}")
    if not shown:
        out.append("No memories mention this admission.")
    out += ["", "Artifacts: Meko offers no artifact listing tool, so none are rebuilt here.", "", NOTICE, ""]
    return redact("\n".join(out))
