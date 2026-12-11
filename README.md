# Handover

Synthetic data. Not for clinical use.

When a patient moves from the emergency department to a ward and then home, medicines get lost,
doubled or mixed into dangerous pairs. Each hospital also has rules of its own that no textbook holds:
a brand name for a blood thinner, a medicine one ward stopped stocking, a kidney limit set lower than
the national one.

Handover is a team of four agents that takes made-up patients from admission to discharge on
[Meko](https://github.com/yugabyte/meko), Yugabyte's context layer for agents. When one agent catches
a danger that comes from a local rule, it proposes a one-sentence lesson. Nothing is shared until a
reviewer approves it. After that, a different agent, on a later patient, finds the lesson by search
and catches the same danger.

Built for ContextCon, theme 6, "Patient Context, Governed".

**Watch the demo (under 4 minutes):** [youtu.be/9waDdzkDfJw](https://youtu.be/9waDdzkDfJw)

**See it running:** [zuhairhalawa.github.io/handover](https://zuhairhalawa.github.io/handover/). The pages
replay the recorded runs. Nothing is called when you open them.

## The result

40 synthetic admissions with 34 planted dangers, run three times each way: with shared lessons, and
with every agent on its own.

| | With shared lessons | Without |
|---|---|---|
| First comparison, all dangers | 32 of 34 | 27 of 34 |
| Second comparison, all dangers | 31 of 34 | 28 of 34 |
| Third comparison, all dangers | 30 of 34 | 27 of 34 |
| First comparison, this hospital's own rules | 12 of 14 | 7 of 14 |
| Second comparison, this hospital's own rules | 12 of 14 | 8 of 14 |
| Third comparison, this hospital's own rules | 12 of 14 | 8 of 14 |

Textbook dangers were caught equally often both ways in the first comparison (20 of 20). In the third,
the team with lessons missed one textbook pair that the team without caught. The gain is in the
dangers that depend on a local rule. Three of them, on admissions 17, 27 and 28, were caught only
with shared lessons in all three comparisons, each by a flag that cites the approved lesson.

What this does not show:

- Three comparisons give a direction, not a range.
- The dangers are planted by this project's own generator.
- The agents and the judge run on the same small local model, and no person checked the judge's
  verdicts. A larger model read the 120 judged flags of the three comparisons without seeing the
  judge's answers and agreed on 112. The eight differences change two scores, both for the run
  without shared lessons: 27 of 34 instead of 28 in the second comparison, and 26 instead of 27 in
  the third. The scores shown are the judge's. Both answers for every flag are in
  `recorded/judge-second-read.json`.
- A script approved the lessons in these runs. In the product that is a hospital pharmacist.

The results page says the same, with every count linked to the admission behind it.

## See it in two minutes

You need Python 3.12 or later and [uv](https://docs.astral.sh/uv/). No keys, no Meko, no model.

```bash
git clone https://github.com/zuhairhalawa/handover.git
cd <its folder>
uv sync
uv run handover site --bundle recorded/eval40-gemma-1211/bundle.json --also recorded/eval40-gemma-1212/scores.json --also recorded/eval40-gemma-1213/scores.json --second-read recorded/judge-second-read.json --cloud recorded/showcase-1208c/cloud.json --cloud recorded/showcase-1208/cloud.json --cloud recorded/showcase-1208b/cloud.json --out site
```

Open `site/index.html` in a browser. The seven pages are static and replay the recorded runs:

| Page | What it shows |
|---|---|
| `index.html` | All 40 admissions, and which catches came from a lesson |
| `why.html` | One catch followed back: the search, the lesson, the approval, the patient it came from |
| `ward.html` | Every agent on every admission, with and without shared lessons |
| `review.html` | The approval queue: what was proposed, what was shared, what each lesson led to |
| `results.html` | The numbers, how a catch is decided, and the limits |
| `access.html` | Which agent may read which store, and the billing agent being refused |
| `cloud.html` | Three runs on Meko Cloud: a wrong lesson revoked, the self-learning loop, Postgres inside Meko |

## Check the numbers

```bash
uv run pytest -q
```

The tests use a fake Meko and scripted models, so they need nothing else.

To score a recorded run again:

```bash
cp -R recorded/eval40-gemma-1211 runs/
LOCAL_MODEL_NAME=gemma-4-26b-a4b-it-qat-mlx uv run handover score --run-id eval40-gemma-1211 --judge-backend local
```

Scoring reads the saved judge verdicts in `judge_cache.json`, so no model is called. It writes
`runs/eval40-gemma-1211/scores.json` and `report.md`. The report lists every judged flag with its
verdict.

`recorded/` holds, for each comparison: the replay bundle the pages are built from, the scores and
report, the judge's saved verdicts, and each run's result files. The raw event logs are left out. The
bundle carries the events the pages show. The format is in [docs/bundle-format.md](docs/bundle-format.md).

More detail: [how it is built](docs/architecture.md), [every Meko call](docs/meko.md) and
[how a run is scored](docs/evaluation.md).

## Run it yourself

This runs the agents for real. You need:

- A Meko server. Either a local one (see the [Meko repository](https://github.com/yugabyte/meko)) or a
  Meko Cloud account.
- A model behind an OpenAI-compatible endpoint. The recorded runs used `gemma-4-26b-a4b-it-qat-mlx` in
  LM Studio on one laptop.

Copy `.env.example` to `.env` and fill in:

| Setting | Meaning |
|---|---|
| `MEKO_URL` | The Meko server. Default `http://127.0.0.1:7777/mcp` |
| `MEKO_TOKEN` | Its token |
| `MODEL_BACKEND` | `local` |
| `LOCAL_MODEL_URL` | The model endpoint. Default `http://localhost:1234/v1` |
| `LOCAL_MODEL_NAME` | The model's name on that endpoint |

Then:

```bash
uv run handover probe
uv run handover eval --run-id my-run --patients 1-3
uv run handover site --run-id my-run --out site
```

`probe` lists what the Meko server offers. `eval` runs the admissions both ways and scores them. Three
admissions take a few minutes. All 40 take about 80 minutes on the laptop above. Results differ from
run to run, because the model does.

Against Meko Cloud, add `--cloud`. The free plan's limits are for the life of the account, so the
project counts its calls in `.meko_usage.json` and stops before a limit.

## How it uses Meko

Counts are from the first recorded run with shared lessons (40 admissions).

| Part of Meko | What it holds here | Calls |
|---|---|---|
| Datapacks | Five stores: clinical records, pharmacy records, billing records, shared lessons, guideline library | 5 created |
| Conversations | One per agent per admission, with what the agent concluded | 161 conversations, 163 messages |
| Memory | Facts an agent keeps about its admission | 83 added |
| Promotion | An approved lesson is promoted to shared memory and stored as a document in the shared lessons store | 3 promoted |
| Knowledge | The guideline library and the approved lessons | 13 documents |
| Context search | How an agent finds a guideline or a lesson. The pages show the query, the hit and its score | 326 searches |
| Artifacts | The discharge summary of each admission | 40 saved |
| Token tracking | The model's own token counts for each call | 1,345 reports |

`uv run handover audit --run-id <run> --arm shared --admission A18` rebuilds one admission's story
from Meko alone, from a fresh process, without the run's local files.

### On Meko Cloud

Meko Cloud has three more parts that a local Meko does not: the self-learning loop, a Postgres
database inside a datapack, and sharing between accounts. `uv run handover showcase --cloud` uses the
first two, with a person approving each lesson at the terminal. Three such runs are recorded, of ten,
three and ten admissions. The Meko Cloud page leads with the third and shows what the first two got
wrong:

- **A wrong lesson, revoked.** We planted one wrong lesson and the person approved it. Forty-four
  seconds later the first agent found it by search. Three agents raised a false flag from it on
  admission 4. The run's own check tied the flag to the lesson and revoked it when that admission
  finished, 2 minutes 37 seconds after the approval. The same search now returns nothing.
- **The self-learning loop.** The program asked Meko for searches that found too little, uploaded one
  short document for the search "metoclopramide allergy", and asked Meko to run it again. Meko's
  verdict: improved.
- **Postgres inside Meko.** The patient data was in a Postgres 18 database that Meko created inside
  the clinical store, with one login per agent. Over ten admissions the agents ran 151 queries. One
  failed: the model named a column that does not exist. Asked for the clinical notes on the billing
  agent's login, Postgres answers `permission denied for table notes`.
- **Memory across runs.** The second run's intake agent found a lesson that was approved in the first
  run, three hours earlier.

What went wrong is on the page too. In the first run the program's own false-alarm check missed the
three flags, because the model copied the lesson's id with one character missing, so the revoke came
13 minutes after the approval, at the end of the run. The first run also fell back from Postgres to
SQLite on a wrong role name, and Meko Cloud answered HTTP 403 to seven of its agent messages, each
quoting a query that contained `UNION SELECT`. These three are fixed and tested, and the third run
shows each fix working. The second run saved a lesson the store already held; that is not fixed, and
before the third run we deleted the earlier runs' lessons from the store by hand. Meko cannot yet
delete a memory once it is promoted, so that copy of a revoked lesson stays in the pharmacy store,
where no agent searches. The Cloud runs are not scored.

After a Cloud run, `uv run handover cloud-check --cloud --run-id <run>` searches for the revoked lesson
again and tests the Postgres logins, and `uv run handover record --run-id <run>` writes
`recorded/<run>/cloud.json`: counts, times and sentences, with no Meko ids.

## How it is built

```
admission -> intake agent -> pharmacist agent -> discharge agent -> billing agent
                  |                |                  |                 |
                  +---- every Meko request goes through an access guard -+
                                         |
             clinical | pharmacy | billing | shared lessons | guideline library
```

- **A fixed pipeline, not a chat.** Code decides the order. Each agent is a tool-use loop with its own
  tools and its own list of stores.
- **Access in two places.** A guard checks every request to Meko against a policy table. The patient
  database gives each role its own connection, limited to its tables. The billing agent cannot read
  clinical notes either way.
- **Lessons are sentences, not records.** A lesson is one general sentence. The line quoted from the
  patient's record stays with the reviewer.
- **Approval is a gate in code.** An agent can propose. Only the reviewer can share, and can revoke.
- **Every flag says where it came from.** A flag names a guideline, a lesson, or the patient's own
  record. A catch counts as "from a lesson" only when the flag names that lesson.
- **Scoring is separate from running.** `handover score` reads result files and can be repeated.

Layout:

| Path | What is in it |
|---|---|
| `src/handover/agents/` | The agent loop, the tools and the four prompts |
| `src/handover/meko/` | The Meko client, the call budget, the fake used in tests |
| `src/handover/access.py` | The policy table and the guard |
| `src/handover/learning.py` | Proposals, the reviewer, the ledger of decisions |
| `src/handover/pipeline.py` | One admission through the four agents |
| `src/handover/data/` | The generator for patients and planted dangers |
| `src/handover/eval/` | Scoring, the judge and its calibration set |
| `src/handover/showcase.py` | The Meko Cloud run: the planted lesson, the self-learning loop, Postgres |
| `src/handover/site/` | The seven pages |
| `recorded/` | The two recorded comparisons and the three Meko Cloud runs |
| `tests/` | 569 tests |

## Libraries

httpx, openai, anthropic, psycopg, typer and python-dotenv, each under its own licence. pytest for the
tests. The pages use no framework and no network. They bundle the Radio Canada and Radio Canada Big
typefaces, under the SIL Open Font License.

## Licence

MIT. See [LICENSE](LICENSE).
