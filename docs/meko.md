# How Handover uses Meko

Synthetic data. Not for clinical use.

Meko is the only place the agents keep anything between steps. The program has no vector store, no
cache of lessons and no message bus of its own. If Meko is taken away, an agent can still read the
patient database, but it finds no guideline, no lesson and no earlier conclusion.

All Meko tool names and arguments live in one file, [`meko/ops.py`](../src/handover/meko/ops.py).
`uv run handover probe` checks a server against that list before a run.

## What each part of Meko holds

| Part of Meko | What it holds here | Why Meko and not a file |
|---|---|---|
| Datapacks | Five stores: clinical, pharmacy, billing, shared lessons, guideline library | The stores are the unit of access. The policy is a table of agent against store |
| Conversations | One per agent per admission. Session id `<run>/<arm>/<admission>`, agent id = the role | The trace of what each agent asked and concluded, readable by a later process |
| Memory | Facts an agent keeps about its admission, and each approved lesson | An approved lesson is promoted, so it outlives the conversation it came from |
| Knowledge | Ten guideline documents, and one document per approved lesson | Search returns the passage and the document's id, and the id is what a flag cites |
| Context search | The one way an agent finds a guideline or a lesson | One call searches memory, knowledge and conversations together |
| Artifacts | Each admission's discharge summary | The output a clinician would read, kept with the conversation that wrote it |
| Token tracking | The model's own token counts for every call | Cost per agent per admission, without a second system |
| Self-learning loop (Cloud) | Searches that found too little, and whether a fix helped | Meko measures its own retrieval. The program only supplies the fix |
| Postgres in a datapack (Cloud) | The patient tables, with one login per agent | Access is enforced by the database, not by our code |

## Every tool, and where it is called

Counts are from three recorded runs: the first scored run with shared lessons (40 admissions, local
Meko), and the three Meko Cloud runs (10, 3 and 10 admissions).

| Tool | Called when | Local run | Cloud run 1 | Cloud run 2 | Cloud run 3 |
|---|---|---|---|---|---|
| `datapack_list`, `datapack_create` | Before a run: make the five stores if they are missing | 5 created | 4 created | 0 created | 0 created |
| `conversation_create` | Each agent starts on an admission | 161 | 42 | 14 | 42 |
| `conversation_add_message` | An agent hands in its findings. Also every refusal, approval and revoke | 163 | 52 | 23 | 67 |
| `track_token_usage` | After every model call | 1,345 | 332 | 100 | 337 |
| `context_search` | An agent's `search_context` tool | 326 | 82 | 26 | 87 |
| `memory_add` | An agent records a fact. A lesson is approved | 83 | 24 | 8 | 24 |
| `memory_promote` | A lesson is approved | 3 | 4 | 2 | 4 |
| `knowledgebase_upload_document`, `knowledgebase_document_status` | Guidelines before a run. A lesson when approved. Then wait until it is indexed | 13 documents | 15 uploads | 2 uploads | 5 uploads |
| `knowledgebase_search` | Find the id of a document just uploaded | | 15 | 2 | 5 |
| `knowledgebase_delete_document` | A lesson is revoked | 0 | 1 | 1 | 1 |
| `memory_delete_by_id` | A lesson is revoked (refused by Meko for a promoted memory) | 0 | 1 | 1 | 1 |
| `artifact_put` | The discharge agent's summary | 40 | 10 | 3 | 10 |
| `conversation_list`, `conversation_get`, `memory_get_all` | `handover audit`: rebuild an admission from Meko alone | on demand | | | |
| `selflearning_status`, `selflearning_shortfalls`, `selflearning_verify` | After the Cloud run: fix one weak search | | 1 each | skipped | 1 each |
| `amp_cluster_list`, `amp_compute_list`, `amp_cluster_create`, `amp_branch_list` | Before the Cloud run: create or find the Postgres database | | 1 each | 1 each, none created | the three list tools, 1 each |

In all, 620 calls in the first Cloud run, 190 in the second and 600 in the third.

## The lesson, call by call

This is the path the shared-memory prize is about, so here it is in full.

1. The pharmacist agent, on admission 9, flags a dose and writes one sentence about this hospital's
   kidney limit. Its findings go to its conversation: `conversation_add_message`.
2. The reviewer approves. `memory_add` puts the sentence in the pharmacy store, `memory_promote`
   promotes it, and `knowledgebase_upload_document` puts a document with the sentence in the shared
   lessons store. `knowledgebase_document_status` is polled until the document is indexed.
3. Nine admissions later the intake agent calls `context_search` on the shared lessons store with the
   medicine's name. The hit carries the document's id.
4. The intake agent's flag has `source: learning` and that id as its reference. The page for
   admission 18 shows the query, the hit and its score as Meko returned them.
5. If the lesson is wrong, `knowledgebase_delete_document` removes it. The next `context_search`
   returns nothing. `handover cloud-check` runs that search again on Meko Cloud and records the
   answer: 0 results.

A different agent, on a different patient, with a person's approval in between. No prompt was
changed and no model was retrained.

## The self-learning loop

`handover showcase --cloud` ends with one pass of the loop, in
[`showcase.py`](../src/handover/showcase.py):

1. `selflearning_status` on the guideline library. Meko listed one to-do, `clarify_prompts`.
2. `selflearning_shortfalls` for that to-do. Meko returned the searches that found too little. The
   program took the first open one: the query "midazolam", in the low band.
3. The program uploaded one short document that answers it, with `knowledgebase_upload_document`.
4. `selflearning_verify` asked Meko to run the search again. Meko's verdict: improved.

The program decides what to write. Meko decides whether it helped. That was the first Cloud run. The
third did the same for the query "metoclopramide allergy", also in the low band, and Meko's verdict
was again improved. The second run was started with the loop switched off.

## Postgres inside Meko

In the second and third Cloud runs the patient tables were in a Postgres 18 database that Meko
created inside the clinical store ([`meddb/postgres.py`](../src/handover/meddb/postgres.py)).

- `amp_cluster_create` made the database during the first run, at the free plan's size: 0.5 vCPU and
  4 GiB. The second and third runs found it with `amp_cluster_list`.
- The program created one login role per agent and granted `SELECT` on that agent's tables only.
- In the second run, of three admissions, the agents ran 44 queries on their own logins: intake 12,
  pharmacist 12, discharge 14, billing 6. None failed.
- In the third run, of ten admissions, they ran 151: intake 44, pharmacist 40, discharge 45,
  billing 22. One failed, because the model named a column that does not exist.
- `handover cloud-check --my-ip` later ran three test queries on those logins. The pharmacist got 3
  rows of orders. Billing got 1 row of procedures. Billing asked for the notes and Postgres answered
  `permission denied for table notes`.

## Local Meko and Meko Cloud

| | Local Meko | Meko Cloud |
|---|---|---|
| Used for | The two scored comparisons, 40 admissions each way | Three shorter runs with a person approving |
| Search result | Scores, no quality band | Scores and a band: high, mid or low |
| Self-learning tools | Not there | Used |
| Postgres in a datapack | Not there | Used |
| Limits | None | For the life of the account. The program counts its calls and stops at 80% |

At the end of the third Cloud run the account had used 206 of 1,000 context searches, 146 of 1,000
conversation turns, 29 of 1,000 knowledge searches, 59 of 10,000 memory adds and 5 of 10 datapacks,
by the program's own count.

## What we ran into

These are observations from the runs, written down for whoever builds on Meko next.

- **A promoted memory cannot be deleted.** `memory_delete_by_id` answers `memory_is_promoted`. So a
  revoke removes the lesson's document, which is what the agents search, and the promoted copy stays
  in the pharmacy store. The ledger records that it could not be removed.
- **There is no tool to list the documents in a store.** The program keeps a small registry of name,
  document id and content hash, and uses `knowledgebase_search` to find the id of a new upload.
- **A conversation lives in one store.** So each agent has a home store, and a refusal is written
  into the agent's own conversation, not into the store it was refused.
- **Almost every tool needs a conversation id.** Calls that belong to no agent, such as seeding the
  guidelines, use one "control" conversation.
- **`memory_add` is slow on Meko Cloud, 10 to 30 seconds, and can return no ids.** The program sends
  it from a background queue and treats an empty answer as normal.
- **Meko Cloud answered HTTP 403 to seven agent messages in the first run.** Each quoted a database
  query that contained `UNION SELECT`. When a message is refused, the program now stores it again
  without the query text and keeps the row counts. The text is left out, not disguised. In the
  second run four messages were stored that way and none was lost. In the third, eleven of forty.
- **The database password Meko returns is called `cloud_admin_password`, and the role that logs in
  with it is `admin`.** The first Cloud run used the wrong name, could not connect, and fell back to
  SQLite. The second and third runs used Postgres from the start.
- **A model can miscopy an id.** In the first Cloud run three flags cited the wrong lesson with one
  character of its id missing, and the run's false-alarm check missed them. Ids that long are hard
  for a small model to copy. A short reference in the search result would help. The check now also
  matches a flag by the medicines it names. In the third run two agents copied the id exactly, the
  check caught the alarm, and the lesson was revoked 2 minutes 37 seconds after its approval.
- **The reply shape changed between two runs on the same day.** From the evening of 8 December 2026
  Meko Cloud wraps a reply that is not an object, such as the list from `datapack_list` or
  `amp_cluster_list`, as `{"result": [...]}`. The client now reads both forms.
- **A lesson can be saved twice across runs.** The program checks a new proposal against the current
  run's list, not against the store, so the second run saved a lesson the first had already shared.
  Before the third run we deleted the earlier runs' lessons from the store by hand.

## What is not used

Sharing a datapack between two Meko accounts. It would let a second hospital read the first one's
approved lessons, and it is the natural next step. It needs a second account, and this project has
one.
