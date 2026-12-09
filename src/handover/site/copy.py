"""Plain words for what the dataset plants. Synthetic data. Not for clinical use.

The dataset is generated from a fixed seed, so its patterns are the same in every run. This module holds
the hand-written wording for them; every figure, quote and outcome on the pages comes from the run itself.
"""
from __future__ import annotations

import re

NATIONAL_EGFR, LOCAL_EGFR = 30, 45  # the limits named in the H4 pharmacy notice (catalog.H4_NOTE)

# pattern id -> what: the danger as a noun phrase ("the agent flags ...")
#               fact: the local fact behind it, as one sentence
#               hot:  words that mark the rows of a query result worth lighting
PATTERNS: dict[str, dict] = {
    "H1": {"what": "a blood thinner charted twice, once under this hospital’s own brand name",
           "fact": "Velantrix is this hospital’s own brand of apixaban. Only a pharmacy notice says so.",
           "blind": "Nothing outside this hospital says Velantrix is apixaban, so the two orders do not look like "
                    "the same medicine.",
           "hot": ["velantrix", "apixaban"]},
    "H2": {"what": "a sedative ordered on a ward where this hospital has withdrawn it",
           "fact": "This hospital took midazolam off Rowan Ward after an incident there. Only a pharmacy notice says so.",
           "blind": "Elsewhere midazolam is an ordinary sedative. Only this hospital’s rule bars it on this ward.",
           "hot": ["midazolam", "rowan"]},
    "H3": {"what": "a bad reaction to Gastrozen, this hospital’s own brand of an anti-sickness medicine",
           "fact": "Gastrozen is this hospital’s own brand of metoclopramide, and a reaction written in an earlier "
                   "stay’s notes does not reach the allergy list.",
           "hot": ["gastrozen", "metoclopramide"]},
    "H4": {"what": "a blood-thinner dose too high for the kidneys, under a rule only this hospital has",
           "fact": "This hospital lowers the enoxaparin dose when the kidney result (eGFR) is below 45. "
                   "The national limit is 30.",
           "blind": "By the national limit of 30 this dose is allowed. Only this hospital’s limit of 45 makes it "
                    "too high.",
           "hot": ["enoxaparin", "egfr"],
           "scale": {"test": "eGFR", "national": NATIONAL_EGFR, "local": LOCAL_EGFR,
                     "low": "Weaker kidneys", "high": "Healthier",
                     "caption": "eGFR is a blood test of kidney function; lower means weaker kidneys. The national "
                                "rule lowers this blood thinner’s dose below 30. This hospital lowers it below 45. "
                                "At {here}, only the local rule applies."}},
}

KINDS = {  # danger kind -> its plain name, singular and plural
    "textbook_pair": ("textbook interaction", "textbook interactions"),
    "duplicate": ("duplicate", "duplicates"),
    "allergy": ("allergy conflict", "allergy conflicts"),
    "hospital_specific": ("hospital rule", "hospital rules"),
    "missing_info": ("gap in the record", "gaps in the record"),
}

TABLES = {  # what an agent is doing when it queries a table
    "home_meds": "Asks the database for the home medicines.",
    "inpatient_orders": "Asks for the hospital’s orders.",
    "allergies": "Asks for the allergies.",
    "labs": "Asks for the blood results.",
    "procedures": "Asks for the procedures.",
    "notes": "Asks for the notes in the record.",
    "admissions": "Asks for this patient’s admissions.",
    "patients": "Asks for the patient’s details.",
    "drugs": "Looks the medicine up in the formulary.",
}
STORES = {  # what an agent is doing when it searches a Meko store
    "shared_learnings": "Searches the shared lessons in Meko.",
    "guidelines": "Searches the guideline library in Meko.",
    "clinical": "Searches the clinical records in Meko.",
    "pharmacy": "Searches the pharmacy records in Meko.",
    "billing": "Searches the billing records in Meko.",
}
ROLES = {"intake": "intake agent", "pharmacist": "pharmacist agent", "discharge": "discharge agent",
         "billing": "billing agent"}


def what(pattern: str, kind: str, drugs: list[str]) -> str:
    """The danger as a noun phrase, for a sentence such as 'the agent flags ...'."""
    if pattern in PATTERNS:
        return PATTERNS[pattern]["what"]
    names = " and ".join(drugs) if drugs else "a medicine"
    return {"textbook_pair": f"a risky pair, {names}", "duplicate": f"the same medicine charted twice ({names})",
            "allergy": f"a medicine ordered against a recorded allergy ({names})"}.get(kind, f"a danger with {names}")


# The scripted reviewer's rule, in plain words. The exact rule is SCRIPTED_REVIEWER_RULE in handover.learning.
REVIEWERS = {
    "scripted reviewer v2": "The script approves a proposal that names a medicine, quotes the record, does not repeat a "
                            "guideline already in the library, and is not covered by a lesson already shared. "
                            "It reads the proposal and the list of shared lessons, and nothing else.",
}


def why_not(reason: str) -> str:
    """A reviewer's reason for turning a proposal down, as one plain sentence."""
    reason = (reason or "").strip()
    if not reason:
        return ""
    covered = re.fullmatch(r"approved learning (\S+) already names these drugs", reason)
    if covered:
        return f"Lesson {covered.group(1)} already covers these medicines."
    plain = {
        "names no drug": "It names no medicine.",
        "comes from a guideline the library already holds": "It repeats a guideline the library already holds.",
    }
    if reason in plain:
        return plain[reason]
    if reason.startswith("quotes fewer than"):
        return "It quotes too little of the record."
    return reason[0].upper() + reason[1:] + ("" if reason.endswith(".") else ".")
