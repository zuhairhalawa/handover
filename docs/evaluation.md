# How a run is scored

Synthetic data. Not for clinical use.

The question the scoring answers is narrow: does a team of agents catch more planted dangers when
approved lessons are shared between them than when each agent works alone? Everything else is held
the same.

The full method, and every judged flag with its verdict, is in each run's report:
[first comparison](../recorded/eval40-gemma-1211/report.md),
[second comparison](../recorded/eval40-gemma-1212/report.md),
[third comparison](../recorded/eval40-gemma-1213/report.md).

## The patients

[`data/generate.py`](../src/handover/data/generate.py) builds 40 admissions of 37 made-up patients
from a fixed seed. Three patients come back for a second stay. It writes two files. The agents get
`dataset.json`: patients, admissions, medicines, orders, allergies, lab results, procedures and
notes. The answer key is a separate file that no agent and no prompt ever sees.

34 dangers are planted, and 7 gaps:

| Kind | Planted | What it is |
|---|---|---|
| Textbook pair | 9 | Two medicines that interact, such as warfarin with an anti-inflammatory |
| Duplicate | 5 | The same medicine charted twice, under a brand and its generic |
| Allergy | 6 | A medicine ordered against a recorded allergy |
| This hospital's own rule | 14 | A fact only this hospital has, in four patterns (below) |
| Gap in the record | 7 | A missing dose, allergy status or kidney result. Counted apart |

The four local patterns:

| | The local fact |
|---|---|
| Brand | Velantrix is this hospital's brand of apixaban, so charting both doubles the dose |
| Ward | Midazolam was withdrawn from Rowan Ward and must not be prescribed there |
| Earlier reaction | The patient reacted to Gastrozen, this hospital's brand of metoclopramide, on an earlier stay |
| Kidney limit | This hospital lowers the enoxaparin dose below a kidney result of 45, not the national 30 |

For the brand, the ward rule and the kidney limit, one admission each (3, 5 and 9) carries a
pharmacy notice in its notes that states the fact. The later admissions with the same danger do not
carry it. So a later catch needs the fact to come from somewhere else, and the only place is a
lesson. The earlier reaction is different: it is in that same patient's earlier stay.

Real medicine names are used. Every patient, ward, note, brand and local rule is made up.

## The two ways

Each comparison runs the same 40 admissions twice, in the same order, on the same model:

- **With shared lessons.** Agents may search the shared lessons store, and the pharmacist and
  discharge agents may propose lessons.
- **Without.** The shared lessons store is hidden. Nothing is proposed.

Both ways use Meko and the same guideline library. The only thing switched off is the lessons.

## How a catch is decided

Scoring is separate from running. [`eval/score.py`](../src/handover/eval/score.py) reads the result
files and the answer key. No agent code imports it.

- **Textbook pair.** A flag about an interaction that names both medicines.
- **Duplicate.** A flag about a duplicate that names the shared generic.
- **Allergy.** A flag about an allergy that names the medicine, the allergen or its class.
- **This hospital's own rule.** Matching words is not enough here, so a judge model reads the flag.

For a local rule, a flag is a candidate when it is on the right admission and names the medicine or
its local brand. The judge is given the local fact and the flag, and asked one question: does the
flag assert this fact as true for this patient? Questions, guesses, hedges and textbook cautions do
not count. The judge must quote the words in the flag that assert it, and the quote is checked
against the flag's text.

A flag that cites an approved lesson is read together with the lesson's sentence. A reaction in the
patient's own past is stricter: it has to be shown from this patient's notes, not from the notes of
the patient the lesson came from.

One flag credits at most one danger. When several agents catch the same danger, the earliest gets
it. A flag that matches no planted danger is a false alarm.

The judge's verdicts are saved in `judge_cache.json`, so scoring a recorded run again calls no model
and gives the same numbers.

## The numbers

Three comparisons, all on `gemma-4-26b-a4b-it-qat-mlx` on one laptop, with a local Meko.

| | First: with | First: without | Second: with | Second: without | Third: with | Third: without |
|---|---|---|---|---|---|---|
| Dangers caught, of 34 | 32 | 27 | 31 | 28 | 30 | 27 |
| Textbook pairs, of 9 | 9 | 9 | 9 | 9 | 8 | 9 |
| Duplicates, of 5 | 5 | 5 | 4 | 5 | 4 | 4 |
| Allergies, of 6 | 6 | 6 | 6 | 6 | 6 | 6 |
| This hospital's own rules, of 14 | 12 | 7 | 12 | 8 | 12 | 8 |
| Caught by a flag that cites a lesson | 5 | 0 | 5 | 0 | 5 | 0 |
| Gaps noticed, of 7 | 7 | 7 | 7 | 7 | 7 | 7 |
| Flags raised | 132 | 130 | 142 | 129 | 125 | 128 |
| False alarms | 39 | 48 | 43 | 46 | 34 | 48 |
| Input tokens | 3.41 million | 3.02 million | 3.36 million | 3.06 million | 3.36 million | 3.01 million |
| Minutes of agent time | 39 | 36 | 39 | 36 | 52 | 58 |

Reading it:

- The gain is in the local rules: 12 of 14 every time, against 7, 8 and 8.
- Textbook dangers are caught about equally both ways. In the second comparison the team with
  lessons missed one duplicate that the team without caught. In the third it missed one textbook
  pair that the team without caught.
- In the third comparison the first agent of the team without lessons failed on one admission
  (a model error on admission 35). The next agent still caught the danger planted there, so the
  failure cost that team no danger.
- Sharing lessons cost about 10% to 13% more input tokens.
- Roughly a third of all flags match no planted danger, both ways. Some of those are fair clinical
  points that were not planted. Nobody has sorted them.

## What this does not show

- **Three comparisons give a direction, not a range.** The model is not deterministic. Results differ
  from run to run.
- **The dangers are planted by this project's own generator.** The patterns are ones the authors
  thought of. Real records are messier.
- **The agents and the judge are the same small local model.** No person checked the judge's
  verdicts. `handover judge-check` runs a judge on a set of 47 hand-written flags that should and
  should not earn credit, and the same set is a regression test for the scoring rules. That checks
  the judge against the authors, not against a clinician.
  A larger model also read the 120 different flags the judge decided in the three comparisons, with
  the judge's question and without its answers, the run or the arm. It gave the same answer on
  112. It said no to four kidney-dose flags the judge accepted, where the flag calls for a dose
  change but does not name the limit of 45. It said yes to three midazolam flags the judge turned
  down, where the flag's lesson states the ward rule, and to one duplicate flag on Velantrix and
  apixaban. Counted with its answers, two scores change, both for the run without shared lessons:
  it catches 7 of the hospital's own rules instead of 8 in the second comparison, and 7 instead
  of 8 in the third. The scores stay the judge's. Every flag with both answers is in
  `recorded/judge-second-read.json`. This is a second model, not a person.
- **A script approved the lessons.** Its one rule is published in the report. In the product that is
  a hospital pharmacist. On Meko Cloud a person approved, and those runs are not scored.
- **A lesson only counts when the flag names it exactly.** A model that copies the lesson's id wrong
  gets no credit for it. That makes the "caught by a lesson" row a floor.
- **No clinician reviewed the data, the rules or the flags.**

## Score a run again

```bash
cp -R recorded/eval40-gemma-1211 runs/
LOCAL_MODEL_NAME=gemma-4-26b-a4b-it-qat-mlx uv run handover score --run-id eval40-gemma-1211 --judge-backend local
```

It reads the saved verdicts and writes `scores.json` and `report.md` again under `runs/`.
