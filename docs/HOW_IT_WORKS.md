# How Myelint works

The idea, what it is built from, and every algorithm in it. No algorithm here is secret or
clever for its own sake: each is a few lines you can read in the file named next to it.

## 1. The idea

A project's real knowledge is not in its documents. It is in the trail the work leaves:
commits, reviews, tickets. *Why did we move the cache? Who has to approve this? What is still
unanswered?* The answers exist, scattered, and nobody has time to write them down.

Myelint reads that trail and keeps what matters. The design copies four things a brain does,
and each one is a concrete mechanism, not a metaphor:

| In a brain | In Myelint | Mechanism |
| --- | --- | --- |
| Paths that are used get insulated with myelin and become fast | Links between people, code and tickets get stronger each time they are used | Reinforcement, section 3.3 |
| Paths that are not used fade | Old links lose half their strength every 30 days | Exponential decay, section 3.3 |
| Sleep turns the day's experience into lasting memory | A nightly pass turns the day's signals into facts, decisions, risks and questions | Consolidation, section 3.5 |
| A brain predicts, and learns from being wrong | It makes dated predictions, scores them, and adjusts the rule each one rested on | Scoring, section 3.9 |

Two rules shape everything else:

1. **Evidence or it is dropped.** A model proposes; code checks. Nothing a model says is
   stored unless it points at real commits, pull requests or tickets, or quotes a real line.
2. **No model where arithmetic will do.** The map, time travel, radar, heat and the
   pre-commit check are plain computation. They are instant, free and work offline.

What it is not: there are no embeddings, no vector database and no training. The forecasts are
textbook statistics, not a trained model. "Learning" here means bookkeeping you can audit: counters, confidences and links in one SQLite file.

## 2. What it is built from

| Part | Technology | Why this one |
| --- | --- | --- |
| Language | Python 3.9+, standard library only | Nothing to install, nothing to audit but this repo |
| Storage | One SQLite file, WAL mode | Local, transactional, readable while a run is writing |
| Text search | SQLite FTS5 with BM25 ranking | Good keyword search with no extra service |
| Reasoning | Claude Code in headless mode (`claude -p`), tools off | Uses the login you already have; the model can read the prompt and nothing else |
| Code checks | Claude Code restricted to Read, Grep, Glob in one repo | It can look, it cannot change or send anything |
| Sources | `git log` and `git show`; REST APIs of GitHub, Jira, Azure DevOps | Read-only, incremental |
| Jira without a token | Claude Code with the Claude in Chrome extension, limited to open-tab and read-page tools | Optional. Reads tickets in your logged-in browser; cannot click or type |
| Team knowledge | A JSON-lines file in the repo, synced by git with a union merge | No server, reviewable in a pull request |
| Agent access | MCP server over stdio (JSON-RPC) | Your coding agent can ask the brain before it edits |
| View | `http.server` on 127.0.0.1, one HTML file, 3d-force-graph (three.js) | No build step, no framework, no cloud |
| Scheduling | cron, launchd or Task Scheduler | The operating system already has a scheduler |

About 6,000 lines in total. The only bundled third-party code is the 3D graph library.

## 3. The algorithms

### 3.1 Signals and redaction (`senses/`, `redact.py`)

Every source is reduced to one record shape, the **signal**: who, when, what kind (commit,
merge, pull request, ticket, note), a title, a body, and references (files, code areas, ticket
keys, reviewers). For a commit the body carries a hard-trimmed diff: at most 12 changed lines
per file, lock files and generated files skipped, 700 characters in all.

Before a signal is stored, its text passes through pattern-based redaction: private key
blocks, AWS key ids, GitHub and Slack tokens, `sk-` style API keys, JWTs, `Bearer` and `Basic`
headers, passwords inside URLs, and `secret = value` style assignments. It catches the usual
shapes of secrets, not every possible one.

A **code area** is the first folder of a path, or the first two when the first is a wrapper
such as `src` or `tests` (`src/Loans/Kiosk.ts` → `src/Loans`).

### 3.2 Wiring the graph (`graph.py`, `wire()`)

Fixed rules turn each signal into nodes and typed links. No model is involved.

| Signal | Links it creates |
| --- | --- |
| Commit | author *works_on* each code area and ticket; ticket *touches* code area; code area *part_of* repo |
| Commit touching 2 to 4 code areas | each pair *changes_with* each other (co-change) |
| Pull request | author *opened* it; reviewer *reviewed* it and *reviews* the author; PR *resolves* ticket |
| Ticket | assignee *owns*; reporter *reported*; commenters *discussed*; child *child_of* parent |
| Note | you *noted* the tickets it mentions |

People are merged by email and name through an alias table; bot accounts are skipped. The
co-change rule ignores commits that touch one area (nothing to pair) or more than four (a
sweeping change says little about coupling).

### 3.3 Strength: reinforce on use, fade with time (`graph.py`, `_bump()`)

Every node and link has a weight. When it is used again after a gap of Δt, the old weight is
decayed and the new use is added:

    w ← w · 0.5^(Δt / h) + a          h = 30 days (the half-life)

`a` is the amount of the reinforcement: 1 for normal use, 0.5 for weak signals (a comment),
1.5 for a link the model proposed with evidence, 2 for a decision or risk when it is created.
A link used once and never again is at half strength after a month and at about 6% after
four. A link used every week settles near 6.7. This is Hebbian strengthening with exponential
forgetting, and it is why the map shows what the project is about *now*.

### 3.4 Time travel (`graph.py`, `snapshot(at=...)`)

Each reinforcement is also written to an activity log as (day, node or link, amount). The
strength of anything at the end of any day D is then a closed form over that log:

    S(D) = Σ over days d ≤ D of  n_d · 0.5^((D − d) / h)

which gives the same number the incremental rule in 3.3 reaches. So the map for any past day
is computed, not stored: the view asks for a date, the sum runs over the log up to that date,
and items (decisions, risks, questions) are shown from the day they were learned until the
day they were settled. Replay is that query repeated along the timeline.

### 3.5 Consolidation, the nightly sleep (`sleep.py`, `consolidate()` and `merge()`)

Unread signals are grouped by project and split into batches of at most 60,000 characters.
Each batch goes to the model with the list of known nodes, the currently open items and
examples of what you confirmed or rejected before. The model returns JSON: engrams (fact,
decision, risk, question, promise), links, and closures of open items.

**Reading order.** The last 90 days are read first, oldest to newest, so questions get asked
before the commits that answer them. Older history is read after that, newest batch first,
with a cap of 40 batches per run, so the brain works back to the first commit over several
nights. From history only facts and decisions are kept: an old question cannot be followed up.

**Evidence gating.** The answer is treated as untrusted input. In `merge()`:

- an engram is kept only if it cites at least one signal id that is in *this* batch, and its
  text is not already known;
- a link is kept only if it cites such a signal, and its ends resolve to known nodes or to
  concepts the same answer defined;
- a closure is kept only if it names an item that is really open and cites a signal;
- anything else is dropped without comment. Counts are capped (40 engrams, 60 links, 20
  closures per batch) so one bad answer cannot flood the brain.

Without Claude Code the same step runs offline: lines starting with `Decision:`, `Risk:`,
`Question:`, `Promise:` or `Note:` in commit messages become engrams.

### 3.6 Radar (`radar.py`, `compute()`)

Four deterministic observations over the last 90 days of commits:

| Observation | Rule |
| --- | --- |
| Changed under you | someone else changed a file in the last 3 days that you last touched within 60 days |
| Hotspot | at least 3 fixes in a code area in 30 days, and fixes are at least 40% of its changes |
| Single owner | a code area with 8 or more changes where one person made 80% or more |
| Stale pull request | open for 5 days or more |

A commit counts as a fix when its subject matches words such as fix, bug, hotfix or revert.

### 3.7 Heat (`radar.py`, `heat()`)

A 0 to 100 risk score per code area:

    heat = 100 · ( 0.35·F + 0.25·C + 0.20·O + 0.20·R )

    F  fix share      fixes ÷ changes in the last 30 days (0 if fewer than 3 changes)
    C  change rate    changes in 30 days ÷ changes in the busiest area
    O  ownership      max(0, (top author's share − 0.5) · 2), with 5 or more changes in 90 days
    R  open risk      min(1, open risks and questions about the area ÷ 3)

The weights are a reasoned first guess, not a fitted model. Each term is printed next to the
score so you can disagree with it.

### 3.8 The pre-commit check (`check.py`)

For the files in your uncommitted change: map them to code areas, then print each area's
heat, the chance of a fix there in the next 14 days (3.14), its open risks and questions, the
decisions in force, and a reminder of what usually changes with these files and is missing.

The reminder is an association rule over commits, as in Zimmermann et al., "Mining version
histories to guide software changes" (2004). For a changed file *f* and another file *g*:

    support     = commits that touched both f and g
    confidence  = support ÷ commits that touched f

A rule is shown when support is 2 or more and confidence is 50% or more: "Ledger.ts changed in
2 of the 4 commits that changed Fees.ts (50%) and is not in this change". Commits touching
more than 25 files are ignored. No model runs; it is a few indexed lookups.

### 3.9 Predictions and instincts (`sleep.py`)

The daily pulse may contain up to two predictions, each with a due date and, optionally, the
instinct it rests on. Scoring is mechanical:

- a later sleep finds evidence for it → **right**;
- the due date passes with no evidence → **wrong** (no model needed);
- the instinct behind it moves **+0.05** when right and **−0.10** when wrong, and is retired
  below 0.20.

Being wrong costs twice what being right earns, so a rule has to keep earning its place. Your
own verdicts count too: Correct adds 0.10 to an instinct, Wrong removes it; a rejected engram
leaves the map and is never used as evidence again. An instinct learned twice in different
words is recognised by word overlap (Jaccard similarity of 0.8 or more) and counted once.

### 3.10 Checking its own questions against the code (`investigate.py`)

Each night up to 2 open risks or questions (5 at setup) that were not checked in the last 6
days are handed to Claude Code running in the repo with read-only tools. Every finding must
quote a file. Then `verify()` does what a reviewer would:

1. resolve the path and refuse anything outside the repo;
2. open the file and look for the quote, ignoring differences in whitespace;
3. keep the finding only if the quote is really there, and record the true line number.

A finding with no verified quote changes nothing.

### 3.11 Replaced knowledge (`sleep.py`, `deep()`)

Once a week a deeper pass reads the recent engrams of a project and returns: a project
profile, instincts, and pairs of (old decision, the decision that replaced it). Both ids must
exist. The old one is marked *superseded* with a pointer to the new one, stays searchable,
and is shown last. Decision records exported by `myelint adr` carry the same link.

### 3.12 Recall (`sleep.py`, `search()`)

A question is answered in three steps, the first two without a model:

1. **Keyword search.** Stop words are removed; the rest is an OR query against two FTS5
   indexes (engrams and signals), ranked by BM25.
2. **A second ranking from the graph.** Seeds are the nodes the question names (a ticket key,
   a person, a concept) plus the nodes of the three best keyword hits. Personalised PageRank
   (damping 0.85, 20 rounds, links read both ways and weighted by strength) spreads from the
   seeds, and each engram scores the sum of the rank of the nodes it is about. The keyword
   ranking and the graph ranking are merged with reciprocal rank fusion: an item's score is
   the sum of 1 ÷ (60 + its position) over both lists. Replaced knowledge sorts last.
3. **Answer.** The model writes an answer from those items only and cites their ids. Offline,
   you get the ranked items themselves.

### 3.13 The shared brain (`share.py`)

A team's common knowledge is one file in the repo, `.myelint/shared.jsonl`, one JSON line per
engram, synced by git. There is no server.

- **Identity.** A line's id is a hash of its kind and its words, so the same sentence gets the
  same id on every machine. Evidence is written in a form every clone can resolve: `c:<sha>`
  for a commit, `pr:<number>`, `t:<ticket key>`. Code areas are written relative to the repo.
- **What may leave.** An engram is exported only if *every* piece of its evidence comes from
  git, GitHub, Jira or Azure DevOps. One note or screen signal among its evidence keeps it
  private. Promises, predictions and the pulse are never exported.
- **What may come in.** A line is taken in only if at least one of its evidence references
  resolves to a signal in the local brain. If none does, it waits; it is not trusted.
- **Same thing, other words.** Two engrams of the same kind are one if their word overlap
  (Jaccard) is 0.8 or more, or 0.35 or more when they cite the same commit, pull request or
  ticket. This is what stops two brains from doubling each other's knowledge.
- **Merging.** Lines are sorted by id and the file is marked `merge=union` for git, so two
  people adding lines do not conflict. Doubled lines are folded on the next run: lists are
  joined, the newest status wins. Settled and replaced states spread to everyone and are never
  reopened by a brain that still thinks the item is open.
- **Brains that cannot reason** (no Claude Code) take in everything and export facts and
  decisions, but open no risks or questions for the team, because they could never close them.

### 3.14 Forecasts (`forecast.py`)

All of this is arithmetic on the project's history. No model is involved, and nothing here is
new: each method is a standard one, named so you can look it up.

**Where a fix lands next.** Fix commits in a code area are treated as a Poisson process whose
rate forgets the past exponentially (half-life 45 days) and is pulled toward the project-wide
rate when the area has little history (a gamma prior worth 30 days):

    w     = Σ 0.5^(age of each fix ÷ 45)             weighted fixes
    E     = (45 ÷ ln 2) · (1 − 0.5^(days observed ÷ 45))   weighted days observed
    rate  = (w + base · 30) ÷ (E + 30)
    P(at least one fix in 14 days) = 1 − e^(−rate · 14)

**Rules and topics that keep moving.** The same model, applied to business topics (the
concepts the nightly reasoning has learned) instead of folders. An event is a new decision,
question or risk about the topic, or a decision about it being replaced. The event that first
made the topic known does not count; only what happened afterwards does. The chance that the
topic's code needs a fix is a noisy-OR over the code areas behind it:
`1 − Π (1 − P(fix in area))`.

**Delivery.** A ticket is in progress from its first commit until the tracker says it is
done or, from git alone, until 14 days pass without a commit (a guess, and labelled as one).
The date is a Monte Carlo simulation of throughput: 2,000 runs, each week drawing a random
past week's count of finished tickets, until the tickets in progress are used up. The answer
is the week reached in half of the runs and in 85% of them. It assumes nothing new is added.

**Slow tickets and overdue questions.** A Kaplan-Meier estimate of how long tickets (or open
questions and risks) take, which handles the ones still open correctly as censored
observations. A ticket still being worked on is "slow" when it has run longer than 85% ever
did; a question is "overdue" past the 75% mark.

**Change trend and unusual weeks.** Holt's linear trend method (level and trend smoothing,
α = 0.5, β = 0.3) on twelve weekly change counts gives the changes expected in the next two
weeks. An EWMA control chart (λ = 0.3) flags a week that is more than three standard
deviations above the smoothed mean and at least double it.

**Promises.** The chance a promise is kept is Laplace's rule of succession on the record so
far: `(kept + 1) ÷ (made + 2)`. With no record, no number is shown.

**Knowledge at risk.** Degree of authorship per file (Fritz et al.):
`DOA = 3.293 + 1.098·created_it + 0.164·own_changes − 0.321·ln(1 + changes_by_others)`. A
person is an author of a file when their DOA is at least 3.293 and above 75% of the best. The
truck factor (Avelino et al., 2016) is how many people must leave, most-authoring first,
before more than half the files have no author left.

**Grading.** The fix forecast is replayed over the past: at each past week it forecasts with
only what was known then, and the result is compared with the next 14 days. The Brier score
(mean squared error of the probabilities; 0 is perfect, 0.25 is a coin flip) is reported next
to the score of always guessing the base rate. Live forecasts are stored weekly and scored
when their 14 days are up. If the method is no better than the base rate, the output says so.
The delivery, topic and promise forecasts are not graded yet.

### 3.15 For the team (`team.py`)

Three pages built from what the brain holds, with no model:

- **Who knows this.** People are ranked for a code area by the files they are a main author
  of (degree of authorship, 3.14), counted double, plus the strength of their links to it.
  For a ticket or topic they are ranked by the work they did behind what is known about it.
  When one person holds 75% or more of the total, the answer says nobody else knows it well.
- **The digest.** Decisions made, decisions replaced, questions and risks settled or opened
  within the week, the oldest open items, and the forecast headlines. Each line carries the
  commit, pull request or ticket it rests on.
- **The first-day brief.** Decisions in force, facts, learned rules, open items, the three
  riskiest areas, who to ask for each area, and the project's vocabulary.

All three leave out any knowledge whose evidence includes a private note or screen signal,
by the same rule as the shared brain (3.13).

### 3.16 Did it work? (`outcomes.py`)

For every decision, what happened in the code afterwards. No model.

- **Scope.** The files changed by the commits the decision rests on (a commit touching more
  than 25 files is ignored as sweeping). If there are none, the code areas the decision is
  linked to.
- **Window.** `W = min(90 days, days since the decision, days the code existed before it)`.
  Under 21 days since the decision: "too early". Code younger than 21 days when it was
  decided: "no before", and only what followed is counted.
- **Counts.** Fixes in `[T - W, T)` and in `(T, T + W]`, leaving out the decision's own
  commits. A fix is a commit whose title says fix, bug, hotfix, revert, regression or broken.
- **Test.** With `n` fixes in total and `a` of them after, "nothing changed" means
  `a ~ Binomial(n, p0)`: the conditional test for two Poisson rates (Przyborowski and
  Wilenski, 1940). It is run twice, with `p0 = 1/2` (equal time on both sides) and with
  `p0 = (q_after + 1) / (q_after + q_before + 2)`, where `q` counts the ordinary, non-fix
  changes on each side. The second run stops a quiet stretch from passing as an improvement.
  A clear verdict needs the exact two-sided `p <= 0.10` in both, and at least 3 fixes in all.
  Otherwise the verdict is "fewer so far" or "more so far" (a difference of two or more), or
  "no real change".
- **Placebo.** Up to 300 ordinary commits are judged as if each had been a decision, with
  its own files as the scope. The share that gets a clear verdict is the false-alarm rate on
  this project, and it is shown under the list. Above 20% the tool says to read the verdicts
  as hints. With fewer than 20 commits that can be judged it gives no rate.

The result is an observation, not a cause: a decision followed by fewer fixes may have had
nothing to do with them. The wording never says "because".

### 3.17 The view's timeline (`web/index.html`)

Long histories are grouped so the slider never has more than 240 bars; replay takes at most
90 steps whatever the length. The 3D layout is a standard force-directed simulation; node
size follows strength (or heat, in the heat lens).

## 4. Where the model sits

| Step | Model input | What code does with the answer |
| --- | --- | --- |
| Sleep | a batch of signals, known nodes, open items | evidence gating (3.5) |
| Pulse | recent engrams, radar, track record | every item must cite an engram, signal or radar id |
| Deep sleep | a project's engrams and instincts | ids checked, duplicates merged |
| Investigate | open items; read-only access to one repo | quotes verified against the files (3.10) |
| Recall | the retrieved items | shown with the items it cites |

The reasoning steps run with all tools switched off: the model gets a prompt on stdin and
returns JSON. Every prompt is kept in a local outbox (`myelint outbox`), so you can read
exactly what left your machine.

## 5. Limits worth knowing

- It has not yet run with a real Claude Code login or on a real project. The prompts are
  untuned; the quality of real engrams, predictions and findings is unknown.
- Heat weights and radar thresholds are first guesses.
- The forecasts use standard methods with untuned parameters (half-life, prior, horizons).
  Only the fix forecast is scored against the base rate; the others are not validated. On a
  made-up history with random fixes the fix forecast showed no skill, and reported that.
- Reading Jira through the browser is experimental and has not met a real browser. It asks
  only for ticket keys found in your recent commits, accepts only those keys back, and runs
  at most once a day.
- Redaction is pattern-based and will miss secrets with unusual shapes.
- Co-change and ownership are computed per code area (a folder), not per file or function.
- Keyword search finds words, not meaning: a question phrased with none of the stored words
  finds nothing until the graph step helps.
