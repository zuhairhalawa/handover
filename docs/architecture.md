# How Handover is built

Synthetic data. Not for clinical use.

This page is for someone who wants to read the code. The README says what the project does and how to
run it. [meko.md](meko.md) lists every Meko call. [evaluation.md](evaluation.md) says how a run is
scored.

## One admission

Code decides the order. The four agents never talk to each other directly. Each one gets the findings
of the agents before it as part of its task, and everything else it knows comes from its own tools.

```mermaid
sequenceDiagram
    participant P as Pipeline (code)
    participant A as Agent (intake, pharmacist, discharge, billing)
    participant G as Access guard
    participant M as Meko
    participant D as Patient database
    participant R as Reviewer

    P->>M: conversation_create in the agent's home store
    P->>A: task: the admission id and the earlier agents' findings
    loop until the agent hands in its findings
        A->>G: search_context(store, query)
        G->>M: context_search, if the policy allows that store
        A->>D: sql(SELECT ...) on the agent's own connection
    end
    A->>P: submit_findings: flags, each with its source
    P->>M: conversation_add_message, memory_add, track_token_usage
    P->>R: a flag that carries a lesson sentence (pharmacist and discharge only)
    R->>M: on approval: memory_add, memory_promote, knowledgebase_upload_document
```

The pipeline is [`pipeline.py`](../src/handover/pipeline.py). The agent loop is
[`agents/runner.py`](../src/handover/agents/runner.py). It ends when the model calls `submit_findings`
with valid arguments. A bad tool call gets an error result the model can read. Two bad turns in a row
end the agent as incomplete. A refusal from the guard or the database is an ordinary error result,
so the agent can carry on with what it may read.

## The four agents and their tools

| Agent | Tools | Home store |
|---|---|---|
| Intake | `search_context`, `sql`, `read_notes`, `record_intake` | clinical |
| Pharmacist | `search_context`, `sql`, `read_notes` | pharmacy |
| Discharge | `search_context`, `sql`, `read_notes`, `write_summary` | clinical |
| Billing | `sql`, `code_stay` | billing |

The billing agent has no search tool, because its policy leaves it nothing to search. The prompts are
in [`agents/prompts/`](../src/handover/agents/prompts). A test checks that no prompt names a planted
medicine, a local brand or a local rule, so an agent can only learn those from the record, a
guideline or a lesson.

A flag is the unit of output:

| Field | Meaning |
|---|---|
| `kind` | What sort of danger: an interaction, a duplicate, an allergy, a dose, a gap in the record |
| `drugs` | The medicines it is about |
| `evidence` | The words from the patient's record that support it |
| `source` | `guideline`, `learning` or `own_knowledge` |
| `source_ref` | The id of the guideline or lesson the search returned |
| `severity` | `high`, `medium` or `low` |
| `lesson` | Optional. One general sentence about this hospital, with no patient in it |

A flag is a risk for a clinician to look at. It is never a treatment instruction.

## Access is checked in two places

**The guard on Meko.** Every request an agent makes to Meko goes through
[`GuardedMeko`](../src/handover/access.py). It holds one table:

| Agent | May read | May write |
|---|---|---|
| Intake | clinical, shared lessons, guideline library | clinical |
| Pharmacist | clinical, pharmacy, shared lessons, guideline library | pharmacy |
| Discharge | clinical, pharmacy, shared lessons, guideline library | clinical |
| Billing | billing | billing |

A refused request raises `AccessDenied`, is written to the run's event log, and is also written as a
message into the agent's own Meko conversation. So the refusal can be read back from Meko later. The
refusal stands even if that trace cannot be written.

**The patient database.** Each agent has its own connection, limited to its own tables:

| Agent | Tables |
|---|---|
| Intake, pharmacist | patients, admissions, drugs, home_meds, inpatient_orders, allergies, labs, notes |
| Discharge | the same, and procedures |
| Billing | patients, admissions, procedures, home_meds, drugs |

There are two back ends behind one interface ([`meddb/`](../src/handover/meddb)):

- SQLite for local runs. The connection is read-only and an authorizer denies any read of a table
  outside the agent's list.
- Postgres inside Meko for the Meko Cloud run. Each agent has its own login role with `GRANT SELECT`
  on its tables only. Transactions are read-only with a statement timeout.

A cheap check in code also turns away anything that is not one `SELECT`. The real limit is the
database's own. On Meko Cloud, asked for the notes on the billing agent's login, Postgres answers
`permission denied for table notes`.

Each agent's database is also scoped to this patient's stays so far, so an agent cannot read a later
admission or another patient.

## A lesson's life

```mermaid
stateDiagram-v2
    [*] --> pending: a pharmacist or discharge flag carries a lesson sentence
    pending --> rejected: the reviewer says no
    pending --> approved: the reviewer says yes
    approved --> revoked: the reviewer takes it back
    rejected --> [*]
    revoked --> [*]
```

The code is [`learning.py`](../src/handover/learning.py).

1. **Proposed.** Code, not a model, decides which flags become proposals: a flag of high or medium
   severity from the pharmacist or discharge agent that carries a lesson sentence. The proposal goes
   into a ledger, a JSON file, with the sentence and the line quoted from the record.
2. **Reviewed.** A reviewer sees the sentence and the line. In the scored runs the reviewer is a
   script with one published rule: approve only if the proposal names a medicine, quotes at least 20
   characters of the record, does not come from a guideline, and no approved lesson already names
   the same medicines. On Meko Cloud a person answers at the terminal.
3. **Approved.** Three writes to Meko: the sentence is added as a memory in the pharmacy store, that
   memory is promoted, and a document holding the sentence is uploaded to the shared lessons store.
   The document holds the sentence, the reviewer's name and the date. The line from the patient's
   record is not in it.
4. **Found.** A later agent searches the shared lessons store. The search result carries the
   document's id, and the agent puts that id in its flag's `source_ref`. A catch counts as "from a
   lesson" only when the flag names the lesson.
5. **Revoked.** The document is deleted from the shared lessons store, so no search returns it. The
   ledger keeps the entry and the reason. A revoked lesson cannot be proposed again.

Every step is also written as a message in the conversation of the agent that raised the lesson.

## Two ways to run the same admissions

| | With shared lessons | Without |
|---|---|---|
| Name in the code | `shared` | `isolated` |
| Guideline library | yes | yes |
| Meko conversations, memory, artifacts | yes | yes |
| Shared lessons store | searchable | hidden by the guard |
| Proposals and review | yes | none |

Each way gets its own five stores, named after the run, so the two never mix.

## Where things are kept

| Where | What |
|---|---|
| Meko | Conversations, memories, lessons, guidelines, discharge summaries, token counts |
| `runs/<run>/<arm>/results.jsonl` | Each admission's findings, appended as it finishes, so a stopped run resumes |
| `runs/<run>/<arm>/ledger.json` | Every proposal and the decision on it |
| `runs/<run>/<arm>/events.jsonl` | Every call and refusal. Never committed, because raw events hold Meko ids |
| `recorded/<run>/` | What is committed: the replay bundle, scores, report, saved judge verdicts |

`handover audit` rebuilds one admission's story from Meko alone, in a fresh process, without the
run's local files. It is the check that the trace in Meko is complete.

## Things that fail, and what the code does

| What | Handling |
|---|---|
| Meko Cloud's free limits are for the life of the account | [`meko/budget.py`](../src/handover/meko/budget.py) counts calls in a file and refuses at 80% of each limit. A refusal stops the run cleanly |
| `memory_add` is slow on Meko Cloud | [`meko/queue.py`](../src/handover/meko/queue.py) sends it from a background queue and drains it at the end of each admission |
| Meko returns account fields in some answers | [`meko/redact.py`](../src/handover/meko/redact.py) removes them before anything reaches a log, a report or a bundle. A test scans the recorded files for ids |
| A run stops halfway | Results are appended per admission. The same command resumes |
| Uploading the same guideline twice | A small registry of name and content hash skips it |
| The model miscopies a lesson's id | In a scored run the flag is not credited to the lesson: the id has to match a search hit exactly. The first Meko Cloud run's false-alarm check missed three flags this way, so it now also matches a flag by the medicines it names |

## What the tests cover

`uv run pytest -q` runs 569 tests in a few seconds with no network. They use a stand-in for Meko
([`meko/fake.py`](../src/handover/meko/fake.py)) and scripted models. The capability probe
(`handover probe`) checks a real server against the same list of tool names the stand-in uses.
