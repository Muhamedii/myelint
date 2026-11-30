# Architecture

Ten minutes to know where everything is. For the idea and the algorithms, read
`docs/HOW_IT_WORKS.md`. About 6,000 lines of Python, standard library only,
one SQLite file.

## The loop

    senses ──> signals ──> graph ──────────────┐
                 │        (no model)           │
                 └──> sleep ──> engrams ──> pulse ──> you
                        ▲          │                   │
                        │          ▼                   │
                    taste <── scoring <── deep sleep   │
                        ▲                              │
                        └──────── Correct / Wrong ─────┘

1. **Senses** (`myelint/senses/`) turn a source into **signals**: one row per commit, pull
   request, ticket update or note. `store.add_signal` redacts secrets before anything is saved.
2. **Graph** (`graph.py`) wires signals into nodes and links with no model: who works on what,
   which tickets touch which code, who reviews whom, what changes together. Every
   reinforcement is also written to the `activity` table with its day.
3. **Sleep** (`sleep.py`) sends new signals and the open items to the engine and gets back
   engrams, links and closures. `merge()` drops anything that does not cite real ids.
   The last 90 days are read first, in order. Older history follows, newest first, a capped
   number of batches per run, and only facts and decisions are kept from it: an old question
   cannot be followed up, so it is not opened.
4. **Pulse** (`sleep.make_pulse`) writes the daily readout from engrams plus the radar.
5. **Investigate** (`investigate.py`) lets the engine read the repo to settle open items.
   Each finding must quote a file; `verify()` opens the file and checks the quote.
6. **Scoring** closes predictions as right or wrong and moves the confidence of the instinct
   they rested on. **Deep sleep** finds instincts and marks replaced knowledge.

## What needs a model and what does not

| No model, always works | Needs Claude Code |
| --- | --- |
| Graph, time travel, radar, heat, check, standup, ADR export, MCP tools, the Cortex | Engrams beyond `Decision:` lines, pulse text, predictions, instincts, investigation, recall answers |

`engine.py` is the only file that starts a model process. It runs
`claude -p --tools ""` with the prompt on stdin, and keeps a copy of every prompt in the
outbox. `MYELINT_ENGINE=offline` switches it off.

## The data

One file, `~/.myelint/brain.db` (set `MYELINT_HOME` to move it):

| Table | Holds |
| --- | --- |
| `signals` | Raw events, redacted. `slept=0` means not consolidated yet |
| `nodes`, `edges`, `aliases` | The live graph |
| `activity` | (day, a, b, rel, n): every reinforcement, for time travel |
| `engrams` | Knowledge with `evidence` (signal ids), `nodes`, status, due date, outcome |
| `instincts` | Learned rules with confidence |
| `pulses`, `meta` | Daily readouts; counters and timestamps |
| `signals_fts`, `engrams_fts` | Full-text search |

## Two rules worth knowing

**Strength.** A link's strength on day D is the sum of its reinforcements, each halved for
every 30 days of age: `Σ n · 0.5^(age/30)`. Computed from `activity`, so it can be evaluated
for any past day. That is all "time travel" is.

**Heat.** `radar.heat()`: `35% fix share + 25% change rate + 20% single-owner + 20% open
risks`, each term 0 to 1. The weights are a first guess. If you have data that says
otherwise, that is a very welcome pull request.

## Files

| File | Job |
| --- | --- |
| `cli.py` | Commands. Thin: each one calls a module below |
| `config.py` | Config, secrets, the run lock |
| `store.py` | SQLite schema and helpers |
| `redact.py` | Secret patterns |
| `discover.py` | Finds repos, remotes, ticket keys, your identity |
| `senses/` | One module per source, plus the plugin loader |
| `graph.py` | Wiring, activity log, `snapshot(at=...)` |
| `engine.py` | The only door to the model |
| `sleep.py` | Consolidation, pulse, deep sleep, scoring, search |
| `investigate.py` | Read-only code checks with verified quotes |
| `radar.py` | Deterministic observations and heat |
| `check.py`, `adr.py`, `standup.py` | Outputs that need no model |
| `forecast.py` | Forecasts from history: delivery, topics, fixes, knowledge at risk, and their grading |
| `outcomes.py` | What followed each decision: fixes before and after, an exact test, and a placebo check |
| `team.py` | Who knows what, the weekly digest, the first-day brief |
| `share.py` | The team's common knowledge as a file in the repo |
| `mcp.py` | MCP stdio server for coding agents |
| `server.py`, `web/index.html` | The Cortex: a local HTTP API and one HTML file |
| `auto.py` | Scheduler, MCP registration, notifications |
| `sample.py` | The made-up project behind `myelint demo` and the tests |

## Testing without an account

`tests/fake_claude.py` speaks the engine protocol (prompt on stdin, JSON envelope out) with
canned answers, including ones that should be rejected. Remote services are a local stub
server. `python -m unittest discover -s tests` needs no network and takes about five seconds.
