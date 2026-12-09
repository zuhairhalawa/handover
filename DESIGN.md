---
name: Handover
description: A hospital ward at night. One midnight-blue field, lamp amber for an approved lesson and what it led to.
colors:
  night: "oklch(0.255 0.105 268)"
  night-deep: "oklch(0.215 0.095 268)"
  paper: "oklch(0.965 0.012 262)"
  mist: "oklch(0.83 0.045 266)"
  dusk: "oklch(0.60 0.095 266)"
  dusk-text: "oklch(0.74 0.065 266)"
  lamp: "oklch(0.86 0.135 82)"
  lamp-deep: "oklch(0.30 0.07 70)"
  lamp-lift: "oklch(0.91 0.12 84)"
typography:
  display:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "clamp(2.2rem, min(4.3vw, 7.2vh), 4rem)"
    fontWeight: 600
    lineHeight: 1.03
    letterSpacing: "-0.025em"
  display-read:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "3.25rem"
    fontWeight: 600
    lineHeight: 1.04
    letterSpacing: "-0.022em"
  display-operate:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "2.25rem"
    fontWeight: 600
    lineHeight: 1.04
    letterSpacing: "-0.022em"
  headline:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.012em"
  figure:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "24px"
    fontWeight: 600
  title:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "17px"
    fontWeight: 600
    lineHeight: 1.5
  wordmark:
    fontFamily: "Radio Canada Big, Radio Canada, sans-serif"
    fontSize: "21px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Radio Canada, sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.5
  body-small:
    fontFamily: "Radio Canada, sans-serif"
    fontSize: "15.5px"
    fontWeight: 400
    lineHeight: 1.45
  label:
    fontFamily: "Radio Canada, sans-serif"
    fontSize: "13.5px"
    fontWeight: 400
    lineHeight: 1.45
  code:
    fontFamily: "ui-monospace, SF Mono, SFMono-Regular, Menlo, Consolas, Liberation Mono, monospace"
    fontSize: "13.5px"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0"
rounded:
  pill: "999px"
  focus: "2px"
spacing:
  gutter: "clamp(20px, 3.4vw, 48px)"
  page-max: "1440px"
  rail: "168px"
  rail-phone: "13px"
  column-gap: "clamp(24px, 3.4vw, 60px)"
  knot-gap: "clamp(44px, 7vh, 72px)"
components:
  button-primary:
    backgroundColor: "{colors.lamp}"
    textColor: "{colors.lamp-deep}"
    rounded: "{rounded.pill}"
    padding: "13px 20px 13px 22px"
  button-primary-hover:
    backgroundColor: "{colors.lamp-lift}"
    textColor: "{colors.lamp-deep}"
  nav-link:
    textColor: "{colors.mist}"
    padding: "6px 0"
  nav-link-hover:
    textColor: "{colors.paper}"
  nav-link-current:
    textColor: "{colors.paper}"
  run-switch:
    textColor: "{colors.mist}"
    padding: "6px 0 5px"
  run-switch-selected:
    textColor: "{colors.paper}"
  walk-link:
    textColor: "{colors.mist}"
    padding: "4px 0"
  walk-link-hover:
    textColor: "{colors.paper}"
  text-link:
    textColor: "{colors.paper}"
  code-inline:
    textColor: "{colors.paper}"
    typography: "{typography.code}"
  thread-node:
    size: "24px"
---

# Design System: Handover

## Overview

**Creative North Star: "The Night Ward"**

Every page is one dark blue field, like a ward after the lights go down. Text is cool paper-white. Lamp amber is the only warm colour. It marks an approved lesson and what that lesson led to. Everything else is unlit: thin lines and hollow rings in paler blue.

Each page is one drawing or one line, not a set of panels. The landing page is forty admissions on a baseline, one dot per planted danger in two rows under it, and an arc for each lesson that turned a miss into a catch. The trace page is one amber thread down the left edge with every record hanging off it in time order. The ward board is the same baseline with five rows under it, one mark per danger on the row of the first agent to flag it. The review queue is the baseline with one mark per proposed lesson, then the proposal in full and a table of what was decided. The results page is every planted danger as a column, with one row of marks for each run. The access page opens on two database queries, one refused and one answered, then draws four agents on the left and five stores on the right, with one line for each permission. The Meko Cloud page opens on one search made twice, found before a revoke and not found after it, then draws one line for each lesson a person approved, from its approval to the end of the run. Records sit directly on the ground. There are no cards, no boxed panels and no stat tiles.

Seven pages are recorded here: the landing page, the trace page, the ward board, the review queue, the results page, the access page and the Meko Cloud page. Each is one self-contained HTML file in `src/handover/site/pages/`, with its CSS and script inline. They share `common.js` for the agent names and the footer sentence, and read the run from `data.js` and `traces.js`, which the build writes beside them.

The pages are dark only. There is no light theme.

**Key Characteristics:**
- One midnight-blue ground for the whole page, slightly deeper at the top.
- One warm colour, lamp amber, with one meaning.
- Hairline strokes and hollow rings for everything unlit.
- Selection is a paper-white underline, never amber.
- No cards, no boxes, no shadows. Space and thin rules separate things.
- Radio Canada Big for headings and key numbers, Radio Canada for text, tabular numerals everywhere.
- System monospace only for SQL, search queries, tool names, file paths and record ids.
- Every drawing is inline SVG built from the run's data. Headlines, section headings and counts that state a result are built from it too.

## Colors

A single blue hue (266 to 268) in six lightness steps, plus one amber.

### Primary
- **Lamp** (`lamp`): an approved lesson and what it led to. Lit arcs, the thread, source dots, catch rings, the rule text inside a quote, the step where the lesson was found, the database rows the flag turned on, the flag's kind. On the review queue: a proposal's mark on the line, and the number of a ledger row whose lesson was cited in a catch. On the results page: the short line that joins a miss to a catch, the count of a group where the two runs differ, and the table cells that hold the gain. On the access page: the lines that read the shared lessons. Also the one solid button, the focus outline, text selection and the underline of a hovered link.
- **Lamp Deep** (`lamp-deep`): text on a lamp fill only. The button label and selected text.
- **Lamp Lift** (`lamp-lift`): the solid button's fill on hover. Nothing else.

### Neutral
- **Night** (`night`): the page ground.
- **Night Deep** (`night-deep`): the top of the page and the `html` background. The body is a vertical gradient from Night Deep down into Night. It reaches Night at 46% of the height on the landing page and at 620px on the other five.
- **Paper** (`paper`): main text, headings, key numbers, and the solid dot for a danger caught without a lesson. Also selection: the underline under the current bar link, the chosen run and the chosen admission's number, and the chosen column's line at 42% opacity. On the access page: the permission lines (full strength for read and write, 50% for read), their end dots, the refused request with its bar and label, the dotted line that goes on from the bar at 30%, and the two queries in the block at the top.
- **Mist** (`mist`): secondary text. Lead paragraphs, nav links, captions, row labels, term names in fact lists, group names under the outcome drawing, store names on the wiring drawing, the reply under a query on the access page. On the ward board, the small dot for a repeated flag.
- **Dusk Text** (`dusk-text`): the quietest text that must still be read. Admission numbers, times, table headers, asides, and the hollow ring for a missed danger. Also the dash for a flag that was not counted, the dashed ring for a lesson not yet proposed, and a rejected or revoked lesson with its strike. Also the terms line and hints under a drawing, the evidence line in the ledger, table captions, the two column heads over the wiring drawing, the captions around the query block, and a "No" cell in the permissions table.
- **Dusk** (`dusk`): strokes only, never text. Baseline, ticks, axis, group braces, link underlines, the scrollbar. Row dividers use Dusk at 46% (`color-mix(in oklch, var(--dusk) 46%, transparent)`, the `--rule` variable on four pages). Row guides on the ward board and the results page use Dusk at 30%.

### Named Rules
**The One Lamp Rule.** Amber means an approved lesson, its source, or something it led to. If a mark, word or row is not on that path, it is not amber. The only other amber is interaction: the primary button, the focus outline, selection and a hovered link's underline.

One step before approval is also on that path. On the review queue a proposal that is waiting for a decision is a hollow Lamp ring. It turns solid only when it is approved. A lesson that is rejected or revoked loses its amber. So does a flag that cites a lesson but is not counted: its mark is the Dusk Text dash and the lesson id in its source line stays unlit.

**The Unlit Rule.** A missed danger is a hollow ring in Dusk Text. A proposal that was turned down is a struck ring in Dusk Text. A flag that was not counted is a Dusk Text dash. None of them is ever amber. A refused request is not amber either. On the access page it is a dotted Paper line that ends at a Paper bar. On the landing page a catch that cited a lesson but was also made without it is a plain Paper dot: only the catches the lessons added are lit there.

**The Shape And Colour Rule.** No state is told by colour alone. A catch that cited a lesson is a dot with a ring. A catch without one is a plain solid dot. A miss is a hollow ring. On the review queue a shared lesson is a solid dot, a waiting one is a hollow ring, one not yet proposed is a dashed ring, and one rejected or revoked is a ring with a stroke through it. On the access page a permission is told by its line: heavy for read and write, hairline for read, long dashes for approved lessons, dots that end at a bar for a refusal, and fainter, wider dots for the way the refused request was heading.

**The Paper Underline Rule.** The chosen thing is marked with a 2px Paper underline and Paper text. This holds for the current page's link in the bar, the chosen run, the chosen admission's number in a drawing, and "End of the run" on the review queue. Selection is never amber and never a filled shape. The one exception is the landing page, where the chosen thing is a lesson: the two admission numbers at the ends of its arc turn Lamp at weight 700.

## Typography

**Display Font:** Radio Canada Big (with Radio Canada, sans-serif)
**Body Font:** Radio Canada (with sans-serif)
**Label/Mono Font:** system monospace (`ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace`)

**Character:** One family in two cuts. The Big cut carries headings and the numbers that are the point. The text cut carries everything else. Both are self-hosted variable files, weights 400 to 700, in `src/handover/site/pages/fonts/`.

### Hierarchy
- **Display** (600, `clamp(2.2rem, min(4.3vw, 7.2vh), 4rem)`, 1.03, -0.025em): the landing headline. Balanced wrap, at most 18ch.
- **Display, reading page** (600, 3.25rem, 1.04, -0.022em): the headline of a page that scrolls. At most 15ch on the trace and results pages, 18ch on the access page. 2.25rem at 860px and below. On the results page the headline is built from the run: "Shared memory caught two more dangers.", or "fewer" when the run went the other way.
- **Display, operate page** (600, 2.25rem, 1.04, -0.022em): the headline of the ward board and the review queue. Balanced wrap. At most 26ch on the review queue. At 860px and below the ward board's drops to 1.875rem and the review queue's stays at 2.25rem.
- **Headline** (600, 1.5rem, 1.2, -0.012em): section headings. Each is a full sentence that states what happened. On the results page the first two are chosen by the data, so a run with no gain or a loss gets a heading that says so. The access page has one over its drawing, with one Body sentence in Mist under it, at most 64ch. The ward board has none: its second-level heading is the admission line, set in Body.
- **Figure** (600, 24px, Radio Canada Big): the values on a drawn scale. Row totals on the arc drawing, the stage chart, the proposal line and the outcome drawing use 18px, and 15px on the landing page and the ward board at phone width. When a trace has no measurement to draw, the fact itself stands in the figure's place as one sentence in Radio Canada Big at weight 500, 1.45rem, line height 1.3, at most 30ch.
- **Title** (600, 17px, Radio Canada Big): the bold first line of a thread time label, table column heads (16px), step numbers (15px). Also the agent names on the ward board (17px), the bold opening of the admission line (17px) and lesson ids in the ledger (16px). On the access page: the agent names on the wiring drawing (17px, 15px on phones) and the band rows of the permissions table (16px).
- **Wordmark** (700, 21px, -0.01em, Radio Canada Big): "Handover" in the bar. Text only, no logo.
- **Body** (400, 17px, 1.5): paragraphs and quotes. Also the standing sentence under an Operate headline, the ward board's admission line and the lesson sentence in a proposal. Paragraphs are capped at 44 to 50ch beside a drawing or a headline and 60 to 64ch for notes and captions. `text-wrap: pretty`.
- **Body small** (400, 15.5px, 1.45): fact lists, step lines, the comparison table, flag lines, planted-danger lines, decision notes and the ledger. Also the permissions table, the asked and answer list, the reply under a query in the access page's query block, and the limits list (line height 1.5). Store names on the wiring drawing are 15.5px (14px on phones). The run switch is 15.5px at weight 500. Nav links and walk links are 15px. So are a step's notes and search hits on the trace page. The two reading lines under the arc drawing are 16px.
- **Label** (400, 13.5px, 1.45): captions, times, labels inside drawings. On the Operate pages: an agent's run line, the source and verdict lines of a flag, and the replay note. On the results and access pages: group names under the outcome drawing, table captions, the two column heads over the wiring drawing, the captions above and below the query block, and the refusal label on the wiring drawing (weight 500). A flag's medicine and record lines, the notes on missing information, the evidence line in the ledger and the row labels in a drawing are 14px. Row labels are 13px on phones. The caption under a drawn scale is 14.5px in Mist. The key, hint, readout and terms line under a drawing are 13px (13.5px on the ward board's phone layout, 14px on the other pages' phone layouts). So are the group counts under the outcome drawing, the landing page's side note and key, and the note under the wiring drawing. The bar's safety note and the footer are 13px. Admission numbers on the baseline are 11.5px (12.5px on phones).
- **Code** (400, 13.5px, 1.5, no letter-spacing): system monospace. 12px for result rows on phones. The two queries that open the access page are 16px in Paper.

Bold inside a paragraph is weight 500 in Paper against Mist text. It marks the one sentence to read first. Bold inside drawing notes and the key text is 600. So are "Refused." in the query block and the count of hits under a search step.

### Named Rules
**The Monospace Rule.** Monospace is for things a reader could paste and run or look up: SQL, search queries, tool names, file paths, run names, record ids, the rows a query returned, and the error a refused query got back. Prose, numbers in sentences, dates and labels are never monospace.

**The Tabular Rule.** `font-variant-numeric: tabular-nums` is set on the body and on all SVG text. Numbers line up everywhere.

**The Sentence Rule.** Headings and labels are sentence case. No uppercase labels, no letter-spaced small caps, no small heading above a heading.

## Layout

- **Page:** max width 1440px, centred, side padding `gutter`. Top padding `clamp(16px, 3vh, 26px)`.
- **Bar:** wordmark and the note "Synthetic data. Not for clinical use." on the left, five nav links on the right, on one baseline. It wraps when narrow. It is not sticky and has no rule under it. On the ward board, the review queue, the results page, the access page and the Meko Cloud page the link to the current page carries the paper underline. The landing page and the trace page are not in the bar, so no link is underlined there. The wordmark links to the landing page.
- **Footer:** one right-aligned line in Mist at 13px that names the test run and says who reviewed the lessons. Left-aligned at 860px and below.
- **Persuade page (landing):** fits one screen. The page is a column of at least 100vh with the footer pushed to the bottom. Top row is a two-column grid, headline `1.55fr` and text plus action `1fr` (never narrower than 484px), aligned to the bottom, gap `clamp(28px, 5vw, 88px)`. The drawing spans the full width under it. Two reading paragraphs sit under the drawing in two equal columns. On a short window the arcs flatten (height ratio from 0.56 down to 0.42) so the reading lines stay on screen.
- **Read pages (trace, results, access):** they scroll. Top row is a two-column grid, `1fr` and `1.12fr`. On the trace page the headline and lead are on the left and a drawn figure is on the right, aligned to the top. On the results page the headline is on the left and the lead is on the right, aligned to the bottom. On the access page the headline and lead are on the left and the query block is on the right, aligned to the top, with 18px of padding over the headline so its first line sits level with the first query. The results drawing spans the full width `clamp(22px, 4.4vh, 44px)` under the top row, with its key under it. The access drawing sits `clamp(30px, 6vh, 60px)` under the top row, under its own Headline and one sentence.
- **Reading grid (trace, results, access):** three columns: `rail`, a text column up to 29rem, and the evidence in the rest. Column gap `column-gap`. Sections are `knot-gap` apart. On the trace page each step of the thread sits on this grid, with its time label in the rail. From 1081px the time label and the text column stick at 28px from the top while the evidence scrolls. On the results and access pages the rail is left empty: no thread, no nodes, no time labels, nothing sticks. A section with no evidence spans the text and evidence columns, and its paragraphs are capped at 60ch.
- **Operate page (ward board, review queue):** scrolls. The page is a column of at least 100vh with the footer pushed to the bottom. Top row: the headline and one standing sentence on the left, the controls on the right, aligned to the bottom, wrapping when narrow. The standing sentence states the count on show. It opens with a weight 500 Paper sentence, continues in Mist, is at most 47 to 50rem wide and keeps two lines of height so the drawing does not jump when it changes. The drawing or line spans the full width under the top row, `clamp(6px, 1.4vh, 14px)` below it, with its key and hint under it. Then the working area. On the ward board that is the chosen admission: one line of who and when with the walk links at its right, one line per planted danger, then four equal columns, one per agent, with `column-gap` between them. On the review queue it is the proposal, then the ledger.
- **After the thread:** closing sections keep the same grid with the rail column left empty, so text lines up with the thread's text column.
- **Vertical rhythm:** vertical gaps use `clamp()` with `vh`, for example `clamp(18px, 4.4vh, 44px)` under the bar and `clamp(44px, 8vh, 80px)` above the thread.

### Breakpoints
- **1080px and below (Read pages):** the evidence column drops under the text column. Both sit to the right of the rail. Paragraphs widen to 60ch.
- **1080px and below (Operate pages):** the ward board's four agent columns become two. The review queue's fact list and quote stack.
- **860px and below (all pages):** everything becomes one column. Details below.

### Phone behaviour (860px and below)
- **Headline:** no max width. The reading-page headline is 2.25rem. On the results page the lead drops under the headline. On the access page the query block drops under the lead. The ward board's headline is 1.875rem.
- **Forty admissions fit the width.** The arc drawing, the stage chart and the proposal line are drawn again for the width of the phone, with all forty admissions on screen. There is no horizontal scroll, nothing is pinned and no edge fades. The side margins shrink to 7px and the step is whatever the width gives, about 9px on a 390px phone.
- **Row labels:** they stay in the SVG and move above their rows, left-aligned, in Mist 13px. Each row's total sits above the row at the right edge in Radio Canada Big 15px. Both carry a 6px Night outline so a mark never runs into them. Rows open up to make room: 40px apart on the landing page, 42px on the ward board.
- **Numbers:** only 1, 10, 20, 30 and 40 are shown, at 12.5px, with the chosen admission's number added in Paper at weight 700 (Lamp on the landing page). A tenth number within two places of the chosen one is hidden so they do not collide. No number is bold for carrying a danger.
- **Marks:** smaller. Dots are radius 3.2 and rings radius 6 on the landing page and the ward board. Proposal marks are drawn at 76%. Two dangers on one admission sit one above the other, not side by side.
- **Arc drawing (landing):** arcs are taller for their reach (height 0.8 of the half-width, at least 96px for the tallest). An arc's tap area is an 18px stroke. The side note, the key and the hint leave the SVG and stack under the drawing at 14px, left-aligned, in that order. The hint says "Tap" in place of "Choose".
- **Stage chart (ward board):** arcs may rise to 0.5 of the half-width, inside 56px above the baseline. Only the arcs of the chosen admission are drawn. The other arcs are hidden, and their source dots stay. A column is too narrow to tap, so dragging a finger across the chart chooses the nearest admission, and the page still scrolls up and down (`touch-action: pan-y`). Under the chart the hint comes first, on its own row in Mist: "Drag across the chart to move between admissions. What each agent wrote is below." Then the key as a two-column grid at 13.5px whose labels may wrap, then the terms line without its sentence about bold numbers.
- **Proposal line (review queue):** the row label and total are not drawn. Dragging along the line chooses the nearest admission that proposed a lesson. The hint says "Drag across the line, or use the buttons above," in place of "Choose one".
- **Outcome drawing (results):** the one drawing that still scrolls sideways. A fixed step of 24px per column inside a horizontal scroller, about 950px wide. Both edges fade with a mask: 12px on the left, 26px on the right. The row labels and totals leave the SVG and become a pinned strip 98px wide to the left of the scroller, with no background: "With" and "Without" in Mist 12.5px, each with its count under it in Radio Canada Big 14px Paper. A group's name and count start at the left end of its brace. The last group is wider than the screen, so its name and count end at the right end of its brace, and the drawing opens scrolled to the right end, where the two runs differ. Numbers grow to 12.5px. The readout says "Tap" in place of "Choose".
- **Wiring drawing (access):** it is drawn again for the narrow width. The side margins shrink to 92px and 132px and the rows sit 46px apart. Agent names lose the word "agent" and drop to 15px. Store names drop to 14px. The refused line stops a little later, at 30% of the way, and its label reads "Refused".
- **Permissions table (access):** it stays a table. Fixed layout, 13px, column heads 12px. The first column is 24% wide and each agent's column 19%.
- **Operate controls:** the top row aligns to the top. Walk links take the full width with one at each end and 10px vertical padding.
- **Agent columns (ward board):** one column. Each agent starts with a 1px Dusk 46% rule and 16px of padding.
- **Ledger (review queue):** each row becomes a block with 14px above and 12px below. The column heads are hidden from view and kept for screen readers. The action sits last, left-aligned.
- **Proposal fact list (review queue):** one column, term above value, from 860px. The fact list and the quote already stack from 1080px.
- **Thread:** the rail shrinks to 13px. The line sits 12px from the left edge and each step is padded 34px. Order inside a step: heading, time label (inline, 14px), paragraphs, evidence.
- **Steps list:** number, text and time share one row. Queries and result rows span the full width under it. Result tables stay in a horizontal scroller.
- **Fact list:** one column, term above value. The asked and answer list does the same.
- **Comparison table:** each row becomes a block. The question spans the width. The two answers sit side by side, each with its arm name above it at 13px. The arm name is Dusk Text. On the trace page the first arm name is Lamp.

## Elevation & Depth

Flat. There are no shadows, no raised surfaces and no borders around content. Depth comes from light: amber against blue.

Two soft glows exist, both tied to a lit lesson. The selected arc has a halo: the same path at 14px stroke, 16% opacity, blurred 5px. It is the same on the landing page and the ward board. On first load of the landing page a soft amber beam sweeps the baseline once, clipped above it.

One outline exists that is not a glow. A label that lies over drawn lines has a Night stroke painted behind its letters, so a mark or line that passes under it is cut cleanly: 6px on a row label or total at phone width, 7px on the refusal label of the wiring drawing.

One fade exists. On the trace page a result table wider than its column fades out over its last 44px on the right while there is more to scroll to. On phones the outcome drawing's scroller fades at both edges.

### Named Rules
**The No Card Rule.** Nothing sits in a box. No background panels, no bordered containers, no shadows. Group with space, the thread, or a 1px row divider.

## Shapes

- **Lines:** 1px Dusk for structure (baseline, axis, ticks, dividers, braces). 1.7px amber with round caps for a lit lesson on the landing page, 1px on the ward board. 2px amber for the thread. 1.5px amber with round caps for the gain line on the results page and for the drop from an arc to its catch. 2px Paper with round caps for the underline of a chosen admission number. On the access page a permission to read is 1px Paper at 50%, and one to read and write is 2.2px Paper.
- **Dots and rings:** circles only. Solid for a thing that happened, hollow for a thing that did not or for a step on the way. A dashed ring (dash 2, gap 2.4) is a thing that has not happened yet. A ring with a diagonal stroke is a thing taken back.
- **Dash:** a short 8px line, 1.5px, round caps, Dusk Text. It stands where a mark would be when nothing was counted.
- **Dashed and dotted lines:** on the access page long Lamp dashes (9 on, 4 off) are approved lessons being read. Paper dots (2px, dash 1, gap 6, round caps) are a request that was refused. The dotted line ends at a 3px Paper bar with round caps, set at a slant. From the bar a fainter line of dots (1px Paper at 30%, dash 1, gap 7) goes on to the store the request was heading for. The same slanted bar, 9 by 15 with a 2.6px stroke, stands before "Refused." in the query block.
- **Braces:** a 1px Dusk bracket with 4px ends under a run of columns. It groups columns of one kind on the results page.
- **Lesson lines (Meko Cloud):** each approved lesson is one level line from a solid dot at its approval to the right edge. A lesson still shared is 1.7px Lamp. A revoked one is 1px Dusk Text and ends in a ring with a stroke through it. A hollow ring on the line is a search that found the lesson. Small solid Paper dots beside it are the false flags raised from it, with their count under them in Paper at weight 500. On phones the lesson's id and medicines sit above its line on the left and "still shared" or the revoke time on the right.
- **Straight lines (access):** each permission is one straight line from the agent's level to the store's level. Straight lines are easier to follow than bundled curves.
- **Arcs:** half ellipses standing on the baseline. On the landing page the height is 0.56 of the half-width, so a longer reach makes a taller arc. On the locator it is the same, capped at 30px. On the ward board the arcs are flatter: the height is at most 0.2 of the half-width, and less when needed so the longest arc fits in the 78px above the baseline. Phone values are under Phone behaviour.
- **Corners:** square, except the pill button (`rounded.pill`), the focus outline (`rounded.focus`), the 2px corners of a drawn column's hit area and the thread's 1px end radius.
- **Icons:** inline SVG, 14 to 16px, stroke 1.8, round caps and joins, `currentColor`. Only arrows are used: right on the primary button, left on the back link, left and right on the walk links.

## Components

### Buttons
One solid button per page at most. The landing page has one. The trace, results and access pages have none. The ward board has one, the replay. The review queue shows one at a time: "Approve lesson L006" while a proposal waits, then "Go to the next proposal, at admission 6" or "Go to the end of the run", and none at the end of the run.
- **Shape:** pill (`rounded.pill`), padding 13px 20px 13px 22px, 16px text at weight 600, a 16px arrow 10px after the label.
- **Primary:** Lamp fill, Lamp Deep text.
- **Hover / Active:** fill lightens to Lamp Lift. Active moves down 1px. Both ease over 0.18s with `cubic-bezier(.16, 1, .3, 1)`.
- **Secondary:** there is no second button style. The second action is a text link beside it. On the review queue "Reject it", "Undo", "Revoke" and "Approve" in the ledger are buttons drawn as text links at 15.5px.
- **Toggle (ward board):** the label is "Replay the run". While the replay runs it reads "Stop the replay", the arrow is hidden and the right padding becomes 22px.
- **Landing page:** "Open the trace behind a catch" opens the featured trace. In a run with no lesson to trace it reads "Open the ward board". The text link beside it is "How it was measured".
- **Replay note (review queue):** "A replay. Your decision is not saved." sits after the two actions in Dusk Text at 13.5px. It goes on to say what the recorded run decided: "In the recorded run a script approved it at 19:26 UTC on 7 Dec 2026." or "rejected it." with the reason.

### Links
- **Text link:** inherits the text colour, 1px underline in Dusk, offset 0.28em. On hover the underline turns Lamp.
- **Nav link:** Mist, 15px, no underline, 6px vertical padding. Paper on hover.
- **Back link:** Mist, 15px, a 14px left arrow 8px before the label. On hover the text turns Paper and the arrow moves 3px left. The trace page's reads "All 40 admissions".
- **Current nav link (ward board, review queue, results, access):** Paper, with a 2px Paper underline 7px below the text.
- **Walk link:** a text button that steps to the neighbour. Mist, 15px, a 14px arrow 8px from the label, 4px vertical padding. The arrow leads on the backward link and trails on the forward one. On hover the text turns Paper and the arrow moves 3px in its direction. A link with nowhere to go is not shown. The ward board has "Admission 16" and "Admission 18". The review queue has "Earlier proposal", "Later proposal" and "End of the run". "End of the run" has no arrow and carries the paper underline when chosen.
- **Focus (all):** 2px Lamp outline, 4px offset.
- **Focus (drawn columns):** a column in a drawing has no outline. It takes a 2px Lamp stroke around its rectangle, with 2px corners and a Paper fill at 5%. This holds on the ward board, the review queue and the results page.
- **Focus (landing arcs):** a focused arc has no outline either. Its hit stroke shows as Paper at 12%, and the arc is drawn selected.

### Lesson arcs (signature)
The landing page's drawing. Forty admissions on a baseline, the lessons that added a catch as arcs over it, and every planted danger as a dot in two rows under it.
- **Baseline:** 1px Dusk line with a 4px tick per admission. Admission numbers sit below the rows in Dusk Text at 11.5px. An axis label, "40 admissions, 37 patients", sits at the left of the numbers in Dusk Text at 13px.
- **Arcs:** one per lesson that turned a miss into a catch: the danger was missed without shared lessons and caught with them, citing the lesson. Lamp, 1.7px, 92% opacity, round caps. Lessons that were cited where the danger was caught anyway are not drawn. If a run has no such gain, the arcs are the lessons that were cited in a catch, drawn the same way.
- **Selected arc:** 3.6px at full opacity with the halo. While one arc is hovered or focused, the other arcs fall to 30%. The two admission numbers at its ends turn Lamp at weight 700.
- **Source dot:** solid Lamp, radius 4.5, on the baseline where a lesson starts.
- **Drop:** a 1.5px Lamp line from the baseline down to the catch it led to. It stops 4px above the mark.
- **Result rows:** two rows under the baseline, the first 30px under it and the second 28px further: "With shared lessons" and "Without them". Row labels in Mist 14px on the left. Totals ("29 of 34") in Radio Canada Big 18px on the right.
- **Dots:** one per planted danger in each row, at its admission. Caught only with the lesson: a Lamp dot of radius 5.5 with a Lamp ring 3.6 wider, stroke 1.2, at 75% opacity, in the upper row. Caught any other way: a Paper dot of radius 5.5. Missed: a hollow Dusk Text ring of radius 5, stroke 1.5. Two dangers on one admission sit side by side at radius 4.3. An admission with nothing planted has no dot.
- **Interaction:** each arc has an invisible 16px hit stroke with `role="button"`, a label and `tabindex="0"`. Hover or focus previews it. Click, Enter or Space pins it. Leaving returns to the pinned arc. One arc is always pinned. The dots are not interactive.
- **Reading lines:** two paragraphs under the drawing describe the pinned arc: the source admission, then the later one. Each opens with the admission and date in Lamp at weight 600: "Admission 5, 6 Oct." The second says what happened without the lesson and ends with the link "Open this trace". In a run with no arc to show, the first gives the two totals and the second ends with "See the results".
- **Key:** at the top right of the drawing, 214px wide. Three rows, each a 34 by 14 glyph and a plain label at 13px: a Lamp arc with its source dot, "A lesson, carried forward". A ringed Lamp dot, "Caught only with the lesson". The last row holds two marks: a Paper dot, "Caught", then a 14px hollow ring set inside the line, "Missed".
- **Side note:** a text block in the left margin of the drawing, above the baseline, right-aligned, 13px with line height 1.42. First the hint in Dusk Text: "Each arc carries an approved lesson from the admission it was learned on to a danger caught only with it. Choose one to follow it." In a run with no gain it ends "to a catch that cited it". Then a note in Mist with balanced wrap. It opens with a weight 600 Paper clause that gives the whole count, "34 dangers were planted in these 40 admissions," then says that each dot is one of them and that only the shared lessons are switched off in the second run.
- **Headline:** it claims a gain only when the run shows one. "A danger caught on one patient is caught on the next." when more dangers were caught with shared lessons. Otherwise "A catch on one patient becomes a lesson for the next."

On the ward board the arcs differ. Every lesson cited in a catch is drawn, whether or not the danger was caught without it too.
- **Unselected arc:** Lamp, 1px, 60% opacity.
- **Selected arc:** 3.2px at full opacity with the halo. Every arc that starts or ends at the chosen admission is selected. The other arcs do not fade further. On phones only the selected arcs are drawn.
- **Source dot:** radius 2.6. It grows to 4.5 when the chosen admission is the source or was caught by its lesson.
- **Drop:** the same 1.5px Lamp line, shown only for a selected arc. It stops 10px above the mark (8px on phones).
- **Admission numbers:** they do not turn Lamp. The chosen admission has the paper underline.
- **Interaction:** arcs are not interactive. The admission columns are.

### Stage chart (signature, ward board)
The baseline of forty admissions with the agents as rows under it. A danger caught sooner sits higher.
- **Rows:** five, 27px apart, the first 27px under the baseline: Intake agent, Pharmacist agent, Discharge agent, Billing agent, Missed. The Missed row sits 9px further down. Each row has a 1px Dusk guide at 30% opacity. Row labels are Mist 14px, right-aligned in a 134px left margin. The Missed label is Dusk Text. Row totals are Radio Canada Big 18px at the right edge and are plain counts.
- **Marks:** one per planted danger, on the row of the first agent to flag it. Caught citing a lesson: a Lamp dot of radius 4.3 with a Lamp ring of radius 7.8, stroke 1.2, at 85% opacity. Caught without a lesson: a Paper dot of radius 4.3. Missed: a hollow Dusk Text ring of radius 4, stroke 1.5, on the Missed row. Two dangers on one admission sit side by side, 11px apart. Gaps in the record are not drawn. They stay in the text.
- **Chosen column:** a 1px Paper line at 42% opacity from the baseline down to the numbers, and a 14px wide, 2px Paper underline 6px under the admission's number.
- **Numbers:** Dusk Text at 11.5px. Bold Paper for an admission that carries at least one planted danger.
- **Columns:** each admission is one full-height rectangle with `role="button"` and a label that states its dangers and outcomes. Hover fills it with Paper at 5%. Only the chosen column is in the tab order. Left and right arrows move one admission, Home and End go to the first and last, Enter or Space chooses. On phones a drag across the chart chooses too.
- **Key and hint:** one wrapping row under the chart at 13px. Glyphs are 34 by 14 with the label beside them: "Lesson cited in a catch", "Caught, citing a lesson", "Caught without a lesson", "Missed". The hint is at the right in Dusk Text: "Choose an admission to read what each agent wrote."
- **Terms line:** a full row under the key, 13px Dusk Text, at most 120ch. It defines the three words the page counts with and says how to read the numbers: "A planted danger is an error written into a record on purpose, as the answer key. A flag is a warning an agent writes. A catch is a flag that matches a planted danger, credited to the first agent to raise it. Numbers are admissions, in order of arrival. Bold ones carry at least one planted danger."
- **Switching the run:** each mark slides to its row in the other run. Without shared lessons the arcs, source dots and the two lesson entries in the key are hidden.

### Run switch (ward board)
Two radio buttons drawn as text: "With shared lessons" and "Without them".
- **Style:** 15.5px, weight 500, Mist, 22px apart, no box. Paper on hover.
- **Chosen:** Paper with a 2px Paper underline.
- **Keys:** a `radiogroup`. Arrow keys move the choice and the focus together.

### Replay (ward board)
The one solid button, "Replay the run". Its tooltip says that the admissions arrive one at a time, in order.
- The chart empties, then the admissions arrive in order, one every 380ms. Marks, arcs and source dots fade in as their admission arrives and the totals count up.
- While it runs the standing sentence reads "Admission 12 of 40." with the counts so far, and is not announced.
- It stops at admission 40, on a second press, or when the reader chooses an admission.
- Under reduced motion the button is not shown.

### Admission handover (ward board)
The working area under the stage chart.
- **Admission line:** Body in Mist, at most 80ch. It opens with "Admission 17, 21 Oct, 3 am." in Radio Canada Big 600 Paper, then who the patient is, why they came and the ward. When the same patient has another admission it ends "The same patient as admission 2." The walk links sit at its right.
- **Planted-danger lines:** one line per planted danger, 15.5px Mist, at most 84ch, with an 18px mark in a 26px left margin. The line opens "Planted danger:", names what was planted and ends with the outcome at weight 500 in Paper: "Caught by the pharmacist agent, citing lesson L006 from admission 5." or "Missed. No flag counted as a catch." The outcome is Lamp when a lesson was cited. A catch that has a trace ends with the link "Open this trace". A gap in the record opens "Planted gap in the record, counted apart from the 34 dangers:" and ends "Noticed" or "Not noticed." An admission with nothing planted has one line with no mark.
- **Agent column:** the agent's full name in Title ("Intake agent"), then a run line in Label, Dusk Text: "8 steps, 12.6 s, 18,234 tokens." An agent that ran out of steps reads "Stopped at the step limit after 12 steps." The billing agent has a second run line: "It codes the stay for billing and cannot read clinical notes." Then the flag list, then any notes. An agent with nothing to show reads "No flags." in Dusk Text 14px.

### Flag list (ward board)
What one agent wrote about one admission. Flags are divided by 1px Dusk at 46%. Each has an 18px mark in a 26px left margin.
- **Marks:** ringed Lamp dot for the first catch of a planted danger citing a lesson. Paper dot for a first catch without one. Small Mist dot (radius 2.4) for a repeat of a danger already caught. Dusk Text dash for a flag that was not counted: one that matched nothing, one judged not to state the hospital's rule, and a borrowed one. Solid Lamp dot for a lesson proposed at this stage.
- **Kind line:** 15.5px. Paper at weight 500 for a first catch, Lamp when it cited a lesson, Mist otherwise.
- **Detail lines:** Mist 14px. The medicines and severity, then "In the record:" with the evidence as the agent wrote it. A flag repeated from an earlier agent reads "Same flag as intake." in their place.
- **Source line:** Dusk Text 13.5px. "From lesson L006, taught by admission 5.", "From guideline" with the document name in Code, or "From the agent's own knowledge." The lesson id is Lamp only on a first catch or a repeat.
- **Verdict line:** Dusk Text 13.5px. One fixed sentence: "First to catch the planted danger.", "The same danger again.", "Matches no planted danger.", "First to notice the planted gap.", "The same gap again.", or that the flag was not counted and why.
- **Borrowed flag:** a flag that cites a lesson and quotes the notes of the patient the lesson came from, with nothing from this patient's own record. It has the dash, a Mist kind line, an unlit lesson id and the verdict "Quotes another patient's notes, carried over by the lesson, and nothing from this patient's own record. Not counted."
- **Proposed line:** when a flag became a lesson, a last line in Dusk Text 13.5px: "Proposed as lesson L006. Approved by scripted reviewer v2." The name is printed as the run stores it. The lesson id is Lamp.
- **Notes on missing information:** Dusk Text 14px in the same 26px margin, under a 1px rule when they follow flags. No mark.

### Headline and standing sentence (Operate pages)
What the page claims, then the count on show.
- **Ward board:** the headline is "Where each danger was caught." The standing sentence opens in weight 500 Paper with the whole count and the first stage: "34 dangers were planted across 40 admissions of 37 patients. With shared lessons, 27 were caught at intake, the first of four stages." It goes on in Mist with the later stages and the misses. The other run reads "Without shared lessons".
- **Review queue:** the headline is "Nothing is shared until it is approved." The standing sentence opens in weight 500 Paper with the point in the run and what is waiting: "Replay, after admission 5: one proposal is waiting." It goes on in Mist: "The reviewer is a hospital pharmacist in the product. In this test run a script decides." Then how many lessons it approved, how many proposals it rejected, and how many lessons have been cited in a catch, or "None has been credited with a catch yet." At the end of the run it opens with the result instead: "1 lesson accounts for all 2 extra catches.", or "No lesson led to an extra catch."

### Proposal line (signature, review queue)
The baseline of forty admissions with one mark per proposed lesson. The page stands at one point in the run.
- **Baseline:** as on the other pages, 30px from the top. Row label "Proposals" in Mist 14px on the left. The total ("6 of 47 proposed") in Radio Canada Big 18px on the right, in a 182px margin.
- **Marks:** on the baseline at the admission whose handover proposed the lesson. A second proposal from the same admission sits 13px above the first.
- **Shared:** solid Lamp dot, radius 4.2.
- **Waiting for a decision:** hollow Lamp ring, radius 4.6, stroke 1.6.
- **Not proposed yet:** hollow Dusk Text ring, stroke 1.5, dashed 2 on, 2.4 off.
- **Rejected or revoked:** hollow Dusk Text ring with a 1.5px Dusk Text stroke through it from lower left to upper right. A proposal the reviewer turned down in the recorded run is drawn this way from the start. So is one the reader rejects or revokes.
- **Numbers:** Paper at regular weight for an admission that proposed a lesson. They are not bold here. The chosen admission has the paper underline. At the end of the run no number is underlined.
- **Columns:** only admissions that proposed a lesson can be chosen. Hover, focus and keys are the same as on the stage chart. On phones a drag along the line chooses the nearest one.
- **Key and hint:** the key is one row under the line at 13px, 18 by 14 glyphs: "Shared", "Waiting for a decision", "Not proposed yet". The entry "Rejected or revoked" appears whenever a proposal on show is in that state. The hint takes a full row under the key in Dusk Text: "Numbers are admissions. One with a mark proposed a lesson. Lessons are numbered in the order they were proposed. Choose one to see the queue as it stood then."

### Proposal block (review queue)
The proposal at the head of the queue, under a Headline that states how many are waiting.
- **Layout:** two equal columns, `column-gap` apart. The fact list on the left, the quoted record on the right, the actions across both under them.
- **Fact list:** as above. The terms are "The lesson", "What is shared", "Medicine", "Danger", "Proposed by" and "Based on", and "Related" when a shared lesson names the same medicine. The lesson sentence is the first value and is 17px in Paper. "What is shared" says whether other admissions get the sentence alone or the sentence with the line of the record quoted beside it.
- **Quote:** the record in quotation marks at Body size, at most 60ch. Its attribution sits above it, not below, in Dusk Text 13.5px: "The evidence: the record for admission 9, as quoted by the pharmacist agent."
- **Actions:** the one solid button, then "Reject it" as a text link, then the replay note with what the recorded run decided.
- **Next in the queue:** when more than one proposal waits, one line under the actions at 15.5px in Mist names the others: "Next in the queue: lesson L008, from the discharge agent."
- **Decision notes:** after a decision, one line per lesson with an 18px mark, 15.5px Mist, at most 84ch. The first sentence is weight 500 Paper: "Lesson L006 approved, by you in this replay." It is Lamp with a solid Lamp dot when approved, Paper with the struck ring when rejected or revoked. The line then says what the recorded run decided and ends with "Undo".
- **Empty queue:** the Headline reads "Nothing is waiting." and the solid button leads to the next proposal.
- **End of the run:** the Headline reads "Nothing is waiting." One Body paragraph in Mist, at most 72ch, says how many proposals the reviewer approved and rejected, states the reviewer's rule in plain words, and says the reader can still revoke a lesson or approve one that was rejected. There is no button.

### Ledger table (review queue)
Everything decided so far, approved or rejected, under a Headline that counts both: "8 lessons are in the shared memory. 39 proposals were turned down." Before the end of the run it says "so far".
- **Table:** fixed layout, no outer border, rows divided by 1px Dusk at 46%, 15.5px. Column heads in Radio Canada Big 16px.
- **Columns:** lesson id 76px, the lesson and its record line take the rest, from 17%, decided by 13%, since then 26%, action 72px. The heads read "Lesson", "The lesson, and the record line behind it", "From", "Decided by" and "Since then". At the end of the run the last one reads "What came of it". The action is right-aligned and does not wrap.
- **Cells:** the id in Radio Canada Big 16px. The lesson sentence in Mist. From ("Admission 5, pharmacist agent") and decided by in Mist. "Decided by" is the reviewer as the pages name it ("The review script, version 2"), or "You, in this replay" after the reader decides.
- **Action:** one text link per row. "Revoke" on a shared lesson, "Approve" on a rejected one, "Undo" on a row the reader has decided.
- **Evidence line:** under each lesson sentence, 3px below it: the quoted line of the record in quotation marks, 14px Dusk Text. It is cut at a word end within 150 characters and ends with an ellipsis when cut.
- **Since then:** one short sentence per outcome, each on its own line, with one 18px mark for the row in a 26px left margin when there is one. "Cited in the catch on admissions 17 and 27. Without shared lessons both were missed." "Cited on admissions 21 and 34, where the flag quoted the notes of the patient this lesson came from. Not counted." "Raised a flag on admissions 11 and 26 that matched no planted danger." A lesson with nothing to report reads "Not cited in a flag yet." in Dusk Text with no mark. At the end of the run it reads "Never cited in a flag."
- **Lit row:** a shared lesson that was cited in a catch. The id is Lamp, the lesson sentence is Paper, the mark is the ringed Lamp dot and the first sentence of "since then" is Lamp at weight 500.
- **Cited without a catch:** the Dusk Text dash as the mark, text in Mist.
- **Struck row:** a lesson rejected or revoked. Every cell but the action is Dusk Text, the lesson sentence and its evidence line are struck through, and the mark is the struck ring. The last cell gives the reason: "Rejected in the recorded run. It repeats a guideline the library already holds.", or "Rejected, by you in this replay."
- **Approved against the record:** a lesson the reader approves that the recorded run rejected is not struck and has no mark. Its last cell reads in Dusk Text: "Approved by you in this replay. In the recorded run it was rejected, so no agent could cite it."

### Outcome drawing (signature, results)
Every planted danger as one column, with a mark for each run. It shows where the two runs agree and where they part.
- **Rows:** two, 36px apart: "With shared lessons" above, "Without them" below. Each has a 1px Dusk guide at 30% opacity. Row labels are Mist 14px, right-aligned in the left margin. The plot starts where the reading text column starts. Row totals ("29 of 34") are Radio Canada Big 18px at the right edge.
- **Columns:** 34, one per planted danger, grouped by kind, then in order of arrival. A gap of 1.3 columns separates the groups. The admission number sits 27px under the lower row in Dusk Text 11.5px. No number is bold here.
- **Braces and group labels:** a 1px Dusk bracket with 4px ends under each group, 13px below the numbers. Under it, centred, the group name in Mist 13.5px, then its count in Dusk Text 13px: "9 of 9 both ways". Where the two runs differ the count is Lamp: "9 of 14 with, 7 of 14 without".
- **Marks:** as on the stage chart. Caught citing a lesson: a Lamp dot of radius 4.3 with a ring of radius 7.8. Caught without a lesson: a Paper dot of radius 4.3. Missed: a hollow Dusk Text ring of radius 4.
- **Gain line:** where the lower row is a miss and the upper row is a catch, a short vertical Lamp line, 1.5px with round caps, joins them. It runs from 8px above the lower mark to 10px below the upper one.
- **Columns as links:** each column is a link that opens that admission on the ward board. Its label states the admission, the medicines and both outcomes. Hover fills its rectangle with Paper at 5%. Focus adds the 2px Lamp stroke. Every column is in the tab order, because each is a link. The ward board and the review queue keep only the chosen column in the tab order.
- **Key:** one wrapping row under the drawing at 13px, 34 by 14 glyphs: "Caught, citing a lesson", "Caught without a lesson", "Missed", and a short vertical Lamp line, "Caught only with shared lessons".
- **Readout line:** a full row under the key that keeps two lines of height. At rest it is Dusk Text: "Numbers are admissions. Choose a column to open that admission on the ward board." While a column is hovered or focused it turns Paper and states that column: "Admission 17, midazolam. With shared lessons: caught by the pharmacist agent, citing a lesson. Without: missed."

### Query block (access)
The first thing on the access page, to the right of the headline. Two queries on the billing agent's database connection: one refused, one answered.
- **Caption:** one line above in Dusk Text 13.5px: "The billing agent's connection to the patient database, admission 17". One line below, the same size: "Both were run on that connection when this page was built."
- **Entries:** two, each with 12px above and 13px below. A 1px Dusk 46% rule sits above each and under the last. No box.
- **Query:** Code at 16px in Paper.
- **Reply:** 15.5px Mist under the query. The refused one opens with the slanted Paper bar and "Refused." in Paper at weight 600, then the error it got back in Code on its own line. The answered one reads "Answered." at weight 500 and the number of rows.

### Wiring drawing (signature, access)
Who may read what in Meko. Four agents on the left, five stores on the right, one straight line for each permission. It is a picture with a text label. Nothing in it can be chosen.
- **Heading:** the drawing has its own Headline, "A guard in this project checks every request to Meko against this policy.", and one Body sentence in Mist under it.
- **Column heads:** "Agents" and "Meko stores" over the two ends in Dusk Text 13.5px.
- **Agents:** names in Radio Canada Big 17px, weight 600, Paper, right-aligned in a 300px left margin, each with a Paper end dot of radius 3.4. An agent sits near the level of the store it writes to. The billing agent is last, level with the billing records, so its one line runs straight along the bottom.
- **Stores:** five rows 50px apart in a 330px right margin, each with a Paper end dot of radius 3 and its name in Mist 15.5px. The billing records are named in Paper.
- **Reads:** a 1px Paper line at 50% opacity, round caps.
- **Reads and writes:** the same line at 2.2px and full opacity.
- **Reads approved lessons:** a 1px Lamp line at 90% opacity with long dashes, 9 on and 4 off. Every line to the shared lessons is drawn this way.
- **Asked and refused:** the billing agent's request for the clinical records. A 2px Paper line of dots (dash 1, gap 6, round caps) follows the first 26% of the line it would have taken. It ends at a slanted 3px Paper bar. Beside the bar, in Paper 13.5px at weight 500: "Refused here by the guard". The label has a 7px Night outline behind its letters, so the lines that pass under it are cut cleanly.
- **Ghost line:** from the bar to the clinical records, a 1px Paper line of dots at 30% opacity (dash 1, gap 7). It shows where the request was heading.
- **Hover:** pointing at an agent's name drops the other agents' lines to 12% opacity. Nothing is chosen and nothing else changes.
- **Key:** one wrapping row under the drawing at 13px, 34 by 14 glyphs: "Reads and writes", "Reads", "Reads approved lessons", "Asked and refused".
- **Note:** one line under the key in Dusk Text 13px, at most 110ch. It says the drawing is the policy for the Meko stores and that patient data is in a separate database, shown in the table below.

### Marks (the key)
Used the same way in every drawing, the keys, the small locator and the thread.
- **Lesson source:** solid Lamp dot.
- **Caught, citing a lesson:** solid Lamp dot with a Lamp ring around it (ring about 3.6 to 4 wider than the dot, stroke 1.2 to 1.3).
- **Caught without a lesson:** solid Paper dot.
- **Missed:** hollow ring, Dusk Text, stroke 1.5.
- **Step on the way:** hollow Lamp ring, stroke 1.6. On the thread it has a small stroke drawing inside or attached: a tick for approval, a handle for a search. On the review queue it is plain and means a proposal waiting for a decision.
- **Repeat** (flag list only): small solid Mist dot, radius 2.4.
- **Not counted** (flag list, ledger): Dusk Text dash. On the ward board it marks a flag that matched nothing, was judged not to state the rule, or borrowed another patient's notes. In the ledger it marks a lesson that was cited but led to no catch.
- **Not yet proposed** (review queue): dashed hollow ring, Dusk Text.
- **Rejected or revoked** (review queue): hollow Dusk Text ring with a stroke through it.
- **Refused** (access): a slanted Paper bar. It ends the dotted line on the wiring drawing and stands before "Refused." in the query block.
- **Caught only with shared lessons** (results): a short vertical Lamp line between the two rows.
- **Key:** on the landing page a list of three rows, a 34 by 14 glyph then a plain label, 13px. On the Operate pages, the results page and the access page it is one wrapping row. On the ward board at phone width it is a two-column grid.

### Thread (signature)
The spine of a page that follows one lesson.
- **Line:** 2px Lamp, at the right edge of the rail. It starts 30px below a node and stops 8px above the next. No line after the last node.
- **Node:** a 24px mark centred on the line at the top of each step.
- **Time label:** in the rail, right-aligned. First line in Radio Canada Big 17px Paper (who or what), then date and actor in Mist 14px.
- **Text column:** a headline, then paragraphs in Mist. Asides (notes about the test run) are in Dusk Text.
- **Evidence column:** a quote, a fact list or a step list. No box around it.

### Locator
A small copy of the baseline (372 by 52) beside the back link on a trace page. Forty Dusk dots of radius 1.4, the one lit arc at 1.7px, a Lamp dot of radius 3 at each end with a Lamp ring of radius 6 around the catch, and the two numbers in Lamp at weight 600.

### Drawn scale
A number line for one measurement. 1px Dusk axis with 5px ticks. An ordinary limit is a 1px Dusk Text line. The limit a lesson carries is a 1.7px Lamp line. The range between them is a 34px band filled with Lamp from 7% to 34% opacity. Values are in Figure type. Labels are 13.5px. The caption under it explains the measurement in plain words. A trace draws it only when its lesson carries a measured limit. Otherwise the fact sentence described under Figure takes its place, with a caption that says the fact is in this hospital's own records and in no guideline.

### Quote
Body size, Paper, no rule, at most 60ch. A caption in Dusk Text at 13.5px says where the quote comes from. On the trace page the quote has no quotation marks, the words that carry the rule are Lamp at weight 500, and the caption sits under it. On the review queue and the results page the quote is set in quotation marks and the caption sits above it. The results page uses it for the question put to the judge.

### Fact list
A two-column definition list. Term in Mist, value in Paper, 15.5px, 28px column gap, 9px row gap. Ids and tool names are Code. A value that is the catch itself is Lamp at weight 500. The trace, results and access pages end with one under the heading "Check it yourself.": the run, the files and the commands, in Code. A term may hold Code too. The results page also uses one beside "How a catch is decided." for the four local facts the judge is given.

### Step list
A numbered list of what an agent did, in order.
- **Row:** step number (Radio Canada Big 15px, Dusk Text), time since start (13.5px, Dusk Text, right-aligned), then the step in one plain sentence at 15.5px.
- **Divider:** 1px Dusk at 46% between steps.
- **Lit step:** a step that found or used the lesson has a Lamp number and a weight 500 sentence.
- **Query:** on its own line under the sentence, Code, Mist, wraps.
- **Result rows:** a plain table in Code. Header in Dusk Text, no borders. The row the flag turned on is Lamp. An empty result reads "No rows." in Dusk Text.
- **Search hits:** under a search step, one line at 15px in Mist. When the search found the lesson it opens in Lamp at weight 600 with the count and score, "1 hit, rerank score 0.99.", then quotes the lesson. Otherwise it names the nearest document in Code with its score.
- **Access page:** the list has no time column: the number, then the step. A second line under the step is prose in Mist, not Code. The lit step there is the refusal, "It refuses." Its sentence is weight 500 and its number stays Dusk Text, because a refusal is not on the lamp path. A step may hold an asked and answer list.

### Comparison table
Two arms side by side. No outer border. Rows divided by 1px Dusk at 46%. Column heads in Radio Canada Big 16px. Row heads in Mist. Cells 15.5px.
- **Trace page:** row heads 30% wide, cells 35% each. The column heads are "With shared lessons" and "Without". The first is Lamp.
- **Results page:** row heads 40% wide, cells 30% each. The same two column heads, both Paper. A cell that holds the gain is Lamp at weight 500. The page has two of these tables, one beside each of its first two sections.

### Permissions table (access)
What each agent may read, one column per agent. It shares the comparison table's rules: no outer border, 1px Dusk 46% dividers, column heads in Radio Canada Big 16px, 15.5px cells.
- **Columns:** the row head is 32% wide and each of the four agent columns 17%. Column heads are the short agent names.
- **Cells:** "Reads and writes" and "Reads" in Paper. "No" in Dusk Text, so the page reads by where the dim cells fall.
- **Band rows:** two rows that span the table and name what follows: "Meko stores, by policy" over the five stores and "The patient database, one admission at a time" over the eight tables. Radio Canada Big 16px, weight 600, Paper, 22px of space above and no rule above.
- **Caption:** under the table in Dusk Text 13.5px. It says where the table is read from, what the database holds, and lists each agent's tools in Code.
- **Placement:** the table spans the text and evidence columns under the Headline "What each agent may read." It is the only place the database is shown. There is no separate database section.

### Asked and answer list (access)
A definition list that shows a request and its reply as they were recorded. Terms in Mist: "Asked", "Answer", and "Marked" for what was written on the record. Values in Code. The term column is as wide as its longest term, up to 15rem, with a 24px column gap and 9px row gap, 15.5px. It also holds plain counts, with a sentence as the term: the refusals in each run.

### Limits list (results, access)
What the page does not show, under the heading "What this does not show."
- **Items:** no bullets and no marks. 15.5px Mist with line height 1.5, at most 76ch. Items are divided by 1px Dusk at 46%, with 13px below and 12px above. The results page has seven items. The access page has three.
- **Opening:** each item opens with one short sentence at weight 500 in Paper that names the limit: "One run each way."
- **Links:** an item may end with a text link to the page that shows the thing.

### Motion
- **Easing:** `cubic-bezier(.16, 1, .3, 1)` for everything except the draw, which is linear.
- **Arc draw:** on first load of the landing page the arcs draw themselves in admission order over 5.2s, starting at 0.5s. Each drop draws over 0.3s when the sweep reaches its admission. Each dot fades in over 0.5s just after the sweep passes it and the totals count up. The reading lines settle in at 5.7s over 0.7s, from a 4px blur.
- **Scale:** the amber band grows from the ordinary limit over 1.1s, then the lit limit and the admission's mark fade in.
- **States:** 0.18s for buttons and links, 0.22s for arcs.
- **Chosen column:** the column line and the underline slide to the new admission over 0.22s.
- **Run switch:** each mark slides to its new row over 0.55s. Marks, arcs and dots fade over 0.3s.
- **Replay:** one admission every 380ms, each arriving with the 0.3s fade. It runs once and stops.
- **Review marks:** a proposal's mark changes state over 0.3s.
- **Outcome drawing:** on first load each gain line draws upward over 0.5s and the catch above it fades in with it. The first starts at 0.5s and the rest follow 0.12s apart, left to right.
- **Wiring drawing:** on first load the permission lines are already there. The refused line fades in at 0.55s, then its bar, its label and the ghost line at 1s, 0.5s each.
- **Reduced motion:** all entry motion sits inside `prefers-reduced-motion: no-preference`. With reduced motion, or with `?still` in the address, the page shows its final state at once. On the Operate pages the state transitions sit inside the same guard, and the replay button is not shown under reduced motion.
- Motion plays once. Nothing loops.

## Do's and Don'ts

### Do:
- **Do** keep one ground: the Night Deep to Night gradient on the body, nothing layered on top.
- **Do** use Lamp only for an approved lesson, its source, what it led to, and the interaction states listed above.
- **Do** draw unlit things as 1px Dusk lines and hollow rings. The access page's permission lines are the one exception: they are Paper.
- **Do** pair every colour state with a shape or a line style: ring plus dot, solid dot, hollow ring, struck ring, dash, heavy, hairline, dashed or dotted line.
- **Do** set SQL, queries, tool names, paths and ids in the system monospace at 13.5px, and nothing else.
- **Do** write headings as full sentences in sentence case.
- **Do** put the note "Synthetic data. Not for clinical use." beside the wordmark and name the test run in the footer on every page.
- **Do** build drawings as inline SVG from the run's data, with a text label on the SVG that states the result.
- **Do** fit a row of forty admissions to the phone's width: smaller marks, row labels above their rows, numbers at 1, 10, 20, 30, 40 and the chosen one, and a drag to choose. Only the results page's outcome drawing scrolls sideways, with edge fades and its row labels pinned. A drawing that is not a row of columns, like the wiring drawing, is drawn again for the narrow width.
- **Do** keep text at or above 4.5:1 contrast. Dusk is for strokes, Dusk Text is the floor for text.
- **Do** guard entry motion with `prefers-reduced-motion: no-preference`.
- **Do** mark the chosen thing with a 2px Paper underline: bar link, run, admission number.
- **Do** state the count on show in one sentence under an Operate headline, and change it when the view changes.
- **Do** give a drawn column a text label that states what it holds. On the Operate pages keep only the chosen column in the tab order.
- **Do** build a headline, heading or sentence that states a result from the run's data, with wording ready for a gain, no gain and a loss.
- **Do** show what the reviewer turned down, with the reason, beside what was approved.
- **Do** say on the page when an action is a replay and is not saved.
- **Do** say under a drawing what its numbers are and what its words mean, in one line of Dusk Text.
- **Do** use the words in the Words section the same way on every page.

### Don't:
- **Don't** put content in cards, panels, tiles or bordered boxes.
- **Don't** add shadows. The only glows are the selected arc's halo and the one opening sweep.
- **Don't** add a second accent colour, or use red, green or orange for status.
- **Don't** use Lamp for a missed danger, a rejected proposal, a flag that was not counted, a refused request, or decoration.
- **Don't** use Lamp for selection, or fill a selected control.
- **Don't** draw a waiting, rejected or revoked lesson as a solid Lamp dot.
- **Don't** use monospace for prose, dates, labels or numbers in sentences.
- **Don't** add a second solid button. A second action is an underlined text link.
- **Don't** use uppercase labels, letter-spaced labels or a small label above a heading.
- **Don't** put a row of forty admissions in a horizontal scroller on a phone, or pin a strip of labels beside it.
- **Don't** claim a gain in a headline the run does not show.
- **Don't** add a light theme.
- **Don't** loop any animation.
- **Don't** write "patient 18" for an admission. The forty units are admissions.

## Words

The pages use these words the same way. Later pages follow them.

- **Admission:** the forty units are admissions: "40 admissions of 37 patients". Write "admission 18", never "patient 18". Numbers on a baseline are admissions. "Patient" is kept for the person: "The same patient as admission 2."
- **Reviewer:** who decides whether a proposed lesson is shared. "A reviewer approves it as a lesson." In the product the reviewer is a hospital pharmacist.
- **Pharmacist agent:** the AI agent at the second stage. The four are the intake agent, the pharmacist agent, the discharge agent and the billing agent.
- **A script:** what decided the lessons in this test run. The footer says: "A script stood in for the reviewer, who in the product is a hospital pharmacist." When a person reviews a run it says so instead.
- **Citing a lesson:** a flag cites a lesson. "Caught, citing a lesson." "Cited in the catch on admission 18." Not "using a lesson".
- **Caught without a lesson:** a catch whose flag cited none. Not "caught unaided".
- **Planted danger, flag, catch:** as the ward board's terms line defines them. A planted danger is an error written into a record on purpose. A flag is a warning an agent writes. A catch is a flag that matches a planted danger, credited to the first agent to raise it.
- **Not counted:** a flag that does not earn a catch although it is on the right medicine. The words close the sentence that gives the reason.
- **With shared lessons, without them:** the two runs. Row labels and the run switch say "With shared lessons" and "Without them". Column heads say "With shared lessons" and "Without". In a sentence the second run is "without shared lessons".
- **Shared memory:** the thing itself, where approved lessons are kept. "It is now in the shared memory." "Shared memory caught two more dangers." It is not the name of a run.
- **Recorded run, replay:** on the review queue the recorded run is what the reviewer decided when the test ran. A replay is what the reader decides on the page. "By you in this replay."
- **The lesson, the record line:** on the review queue a lesson is one sentence that says when to check. The record line is the quoted line of the record behind it. "What is shared" says which of the two other admissions get.
- **Meko:** described once, where a reader first meets it: "Meko, Yugabyte's context layer for agents" (landing page).

### Where the pages differ
- **Meko:** the landing page and the results page say "Yugabyte's context layer for agents". The trace page says "the store the agents write to and search".
- **The reviewer's name:** the trace page's time label and fact list and the ledger's "Decided by" column say "The review script, version 2". The ward board's proposed line prints the name as the run stores it, "scripted reviewer v2". Sentences say "a script".
- **Approved by, decided by:** the trace page's fact list and the ward board's proposed line say "Approved by". The ledger's column says "Decided by", because it lists rejections too.
- **Footer:** five pages share one footer: the run, "40 synthetic admissions, run once with shared lessons and once without", then the reviewer sentence. The review queue's footer drops the middle part and adds "Decisions made on this page are a replay and are not saved."
- **Key labels:** the landing page shortens "Caught without a lesson" to "Caught", and its Paper dot also covers a catch that cited a lesson where the danger was caught anyway. A lit lesson is "A lesson, carried forward" on the landing page and "Lesson cited in a catch" on the ward board. The gain is "Caught only with the lesson" on the landing page and "Caught only with shared lessons" on the results page.
- **Which lessons are arcs:** the landing page draws only the lessons that added a catch. The ward board draws every lesson cited in a catch.
- **Bold numbers:** on the ward board a bold number is an admission with any planted danger, at desktop width only. The landing page, the review queue and the results page have none, apart from the chosen number.
- **Operate headline on phones:** 1.875rem on the ward board, 2.25rem on the review queue.
- **Phone text under a drawing:** 13.5px on the ward board, 14px on the other pages.
- **Refusal label:** "Refused here by the guard" on the wiring drawing, "Refused." in the query block.
