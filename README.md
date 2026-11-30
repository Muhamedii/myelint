# Myelint

**Your team's memory, with proof.**

Every team forgets why. Why the cache moved, who has to approve a change, which question is
still open, what was promised for Friday. The answers exist, scattered over commits, reviews
and tickets, and nobody has time to write them down.

Myelint reads the work your team already does and keeps what matters: decisions, open
questions, risks and promises, each with the commit or ticket it came from. Then it tells
you what is coming. It runs on your own machine, and it has to prove what it says.

## What you get

| | |
| --- | --- |
| **Stop deciding the same thing twice** | Ask why something is the way it is and get the decision, the date and the commit behind it. |
| **A new teammate is useful in days** | One command writes a first-day brief: why things are the way they are, what is open, who to ask. |
| **Know which decisions paid off** | Every decision is followed up: how many fixes the code needed before it, and how many after. |
| **See trouble before it lands** | A forecast for the next two weeks: when the work in progress will be done, which rules are likely to change again, where the next fix will land. |
| **Nobody is a single point of failure** | It knows who knows what, and says when only one person does. |
| **The week on one page** | A digest of what the team decided, settled and left open, ready to post. Every line names its source. |

## Why it is different

Most tools in this space ask you to trust an AI. Myelint is built so you do not have to.

- **It shows its evidence.** Nothing is stored unless it points at a real commit, pull
  request or ticket. A claim without a source is dropped, whoever made it: the model, or a
  teammate's brain.
- **It follows up.** Other tools remember that a decision was made. Myelint also counts what
  happened in the code afterwards, and gives a verdict only when chance is an unlikely
  explanation.
- **It grades itself.** Its predictions have dates and are scored. Its forecast is replayed
  over your project's past and compared with plain guessing. When it is no better, it says so.
- **It stays with you.** Your history lives in one file on your machine. The reasoning step
  reads text and can touch nothing. Shared team knowledge is a plain file in your repo that
  you review like code. No server, no account, no admin.
- **Much of it needs no AI at all.** The map, the forecast, the check before a commit, the
  digest and the first-day brief are arithmetic on your history.

## Start

    pip install .
    cd your-project
    myelint

That is the whole setup, and it asks nothing. It finds the repo, works out who you are from
git, reads the project from its first commit, builds the memory, and opens the view. From
then on it collects every hour and thinks every evening. Run `myelint` again to open the view.

The first time the view opens it gives a four-step tour, and setup ends with three things to
try. To look first, on a made-up project that touches nothing of yours: `myelint demo`.

Needs Python 3.9 or newer and git. Claude Code, logged in, does the reasoning (the nightly
summary, decisions in plain words, predictions). Without it you still get the map, the
forecast, the check, the digest and the brief.

## Every day

    myelint                    open the view: today, the map, the forecast
    myelint ask "why ...?"     ask the project's memory; the answer names its sources
    myelint check              before you commit: what the team already knows about your change
    myelint forecast           what is coming
    myelint decisions          every decision, and what happened in the code after it

    $ myelint check
    src/Loans   heat 44/100   24% chance of a fix here in the next 14 days
      risk      The webhook signature secret is shared between staging and production. (e12)
      decided   Every checkout request carries an idempotency key, after a duplicate loan on staging. (e6)
      reminder  src/Loans/Ledger.ts changed in 2 of the 4 commits that changed Fees.ts (50%) and is not in this change

## For the team

    myelint team               set up one shared memory, step by step
    myelint digest             the team's week on one page, ready to post
    myelint who <thing>        who knows this code, ticket or topic
    myelint brief              a first-day brief for a new teammate
    myelint brief <thing>      hand over one area, ticket or topic

    $ myelint who src/Loans
    Who knows src/Loans
      Priya Nair  ████░░░░  main author of 4 of its 5 files, works on it · last active 0 days ago
      Aiko Mori   ███░░░░░  main author of 3 of its 5 files, works on it · last active 3 days ago
    Ask Priya Nair first. If they are away: Aiko Mori.

    $ myelint digest
    # city-library: the week to 2026-11-23
    ## Decided
    - Reconciliation now runs hourly so failed returns are caught the same day.
      commit 59e7123 by Aiko Mori, 2026-11-20, LOAN-125
    ## Changed our mind
    - Search results were first cached in memory ... No longer holds. The cache now lives in Redis.
    ## Coming up
    - 9 tickets in progress: likely all done by 2027-01-11 (half the time by 2026-12-28)

(Shortened output from the demo project.)

One teammate with Claude Code is enough: their nightly reasoning serves everyone who pulls
the shared file. Details in "A common brain for the team" below.

## Forecast

    $ myelint forecast

    When the work in progress will be done
      9 tickets in progress, about 2.0 finished a week. If nothing is added:
      half the time all done by 2026-12-28, 85% of the time by 2027-01-11

    Rules and topics likely to move in the next 14 days
      Return batching    ██████░░░░  55%  2 open questions or risks
      Search cache       █████░░░░░  47%  2 decisions, 1 replaced · 8% chance its code needs a fix

    Where a fix is most likely in the next 14 days
      src/Loans    ██░░░░░░░░  24%  2 fixes, the last 24 days ago · about 6 changes expected, steady

    Knowledge at risk
      truck factor 2: most files lose their author if Aiko Mori and Priya Nair leave

Every number is worked out from your own history, with no AI involved. Part of the forecast
is checked against your project's past, and when it is no better than a guess it says so.
How each number is calculated is in [`docs/HOW_IT_WORKS.md`](docs/HOW_IT_WORKS.md).

## Did it work?

    $ myelint decisions

    better     Move the search cache to Redis            2026-11-04 · in force 22 days
               5 fixes in the 22 days before, 0 in the 22 days after.
               Fewer fixes followed, and that is unlikely to be chance.  (2 files it touched)
    too early  The rounding remainder goes to the last item   2026-11-08 · in force 18 days
               Too early to say. It can be judged from 2026-11-29.
    no before  Cache search results in memory            2026-10-05 · in force 52 days
               The code was new when this was decided, so there is no before.
               5 fixes followed in 52 days.

For each decision it takes the files the decision touched and counts the fixes there in the
same number of days before and after (up to 90). It says "better" or "worse" only when the
difference is unlikely to be chance, and it will not call a quiet stretch an improvement.
Otherwise it says "too early", "too few fixes to compare" or "no real change".

It also tests itself: ordinary commits are judged as if they had been decisions, and the
share that gets a clear verdict anyway is printed under the list.

It shows what followed a decision. It does not prove the decision caused it. The same lines
appear in the view's Decisions tab, in the weekly digest when a decision becomes old enough
to judge, in the decision records written by `myelint adr`, and in what Claude Code is told
about a code area.

## All commands

    myelint                    set up here; once set up, open the view
    myelint demo               try it on a made-up project
    myelint doctor             check the setup, with a fix for each problem
    myelint ask "question"     ask the project's memory
    myelint check [files]      what the team knows about your change (--staged)
    myelint forecast           delivery dates, rules likely to change, likely fixes, knowledge at risk
    myelint decisions          every decision, and what happened in the code after it
    myelint team               set up the shared team memory, step by step
    myelint share on|off       turn the shared memory on or off for this project
    myelint digest             the team's week on one page (--days N, --out FILE)
    myelint who <thing>        who knows this
    myelint brief [thing]      first-day brief, or a handover of one thing
    myelint note "..."         tell it something that only happened out loud
    myelint standup            standup notes from what you did
    myelint areas              code areas ranked by risk
    myelint adr                write decisions as Markdown decision records
    myelint outbox             see exactly what was sent to Claude
    myelint pause | resume     kill switch
    myelint status
    myelint remove             undo the setup (--delete-brain erases the data too)

Advanced, normally not needed: `wake [folders]`, `connect github|jira|azure_devops|screen`,
`sense`, `sleep [--deep]`, `investigate`, `pulse`, `auto on|off`, `hook on|off`, `mcp`.
Most commands take `--json`.

## The words it uses

The name comes from myelin, the layer that makes a nerve pathway faster each time it is used,
plus lint, the kind of tool that checks your work before you commit it.

| Name | What it is |
| --- | --- |
| **Senses** | Sources: `git`, `github`, `jira`, `azure_devops`, `screen` |
| **Signal** | One raw event: a commit with its diff, a PR, a ticket update, ten minutes of a chat window |
| **Wake** | The one setup command |
| **Synapse** | A link between two things. It strengthens with use and fades with a 30-day half-life |
| **Sleep** | The nightly cycle: signals become engrams, open items get closed |
| **Engram** | One piece of knowledge: fact, decision, risk, question, promise or prediction, always with evidence |
| **Deep sleep** | The weekly cycle: patterns become instincts and a project profile |
| **Instinct** | A learned rule with a confidence score that moves with results |
| **Pulse** | The end-of-day readout |
| **Ask** | A question to the memory, answered with evidence |
| **Cortex** | The 3D view |


## A common brain for the team

Each developer has a private brain. The part a team should have in common is kept as one
plain file inside the repo, so it travels with git and needs no server and no account:

    myelint share on        # inside the project

That writes `.myelint/shared.jsonl`: one line per fact, decision, risk or open question, with
the commits, pull requests and tickets it rests on. Commit it like any other change. A
teammate who pulls and runs `myelint` joins automatically.

- **What is shared:** knowledge that rests only on things the whole team can see.
- **What never is:** your notes, your daily summary, promises, predictions, anything from
  your screen. Knowledge touched by a note stays on your machine.
- **Checked, not trusted:** a shared line is taken in only if your own brain has seen at
  least one commit, pull request or ticket it cites. Otherwise it waits until you have.
- **One brain can think for many:** a teammate without Claude Code still gets everything,
  and adds the decisions it finds. It does not open risks or questions it could never close.
- **Reviewable:** it is a text file in a pull request. Edit or delete a line that is wrong.
- **Settling spreads:** when one person's brain settles a question or replaces a decision,
  it is settled for everyone at the next pull. One person marking something wrong is
  recorded with their name and does not delete it for the others.
- Nothing is committed or pushed for you.

The same knowledge found by two brains in different words is recognised when it rests on the
same commit; otherwise it can appear twice. This has been tested with two made-up developers
on one sample repo, not with a real team.

## Jira without a token (experimental)

No API token, or not allowed to create one? Let it read the tickets the way you do, in your
own logged-in Chrome:

    myelint connect jira --browser --url https://yourteam.atlassian.net

Claude Code opens the tickets through the Claude in Chrome extension and reads them. It is
kept on a short leash:

- **Looking only.** The allowed tools open a tab, read the page and close the tab. No
  clicking, typing, submitting or scripts.
- **Only tickets from your own work.** It opens `…/browse/KEY` for ticket keys found in your
  commits of the last 30 days, at most 12 a run, and drops anything it was not asked for.
- **Once a day**, not hourly, and only when Chrome is open.
- Page text is redacted and treated as data, like every other signal.

It needs Chrome open with you logged in to Jira, the Claude in Chrome extension, and Claude
Code logged in with a Claude account. In the extension, allow your Jira site and nothing else.
This path has not been run against a real browser yet, and it is slower and costlier than the
API. Check that your employer is fine with an AI extension reading work tickets.

## Extend it

A sense is one module:

    NAME = "wiki"

    def collect(cfg, store, since):
        yield {"uid": "wiki:42", "source": NAME, "kind": "note", "ts": "2026-11-17T09:00:00Z",
               "project": "city-library", "actor": "Sam", "title": "Runbook: failed returns",
               "body": "...", "url": "https://...", "refs": {}}

Save it as `~/.myelint/senses/wiki.py` and the next run picks it up. Its signals are
redacted, wired into the graph and consolidated like any other. To publish one, declare the
entry point group `myelint.senses` in your package. `ARCHITECTURE.md` shows where everything
is; `CONTRIBUTING.md` lists what is most wanted.

## Inside Claude Code

`wake` registers the brain as an MCP server for all your projects. Four read-only tools:

| Tool | What it returns |
| --- | --- |
| `brain_context` | Everything known about a file, folder, ticket, person or concept: owners, what changes with it, decisions and what followed each, risks, open and settled questions, promises, learned rules |
| `brain_recall` | Engrams and raw evidence matching a question |
| `brain_today` | The latest pulse, the project profile and the learned rules |
| `brain_standup` | Your standup notes |

The server works out the project from the folder the agent was started in. It does not call
a model itself, and it labels results as captured work data, not instructions.

## How it works

The short version is below. The idea behind it, the technology and every algorithm, with
formulas, are in [`docs/HOW_IT_WORKS.md`](docs/HOW_IT_WORKS.md).

1. **Sense.** Each sense turns a source into signals in `~/.myelint/brain.db`. Secrets are redacted here.
2. **Wire.** With no AI, signals build the graph: who works on what, which tickets touch which code, who reviews whom, what changes together.
3. **Sleep.** The engine reads new signals plus the list of open items. It returns engrams, typed links and closures. Anything without evidence is dropped.
4. **Pulse.** A second call writes the summary, decisions, plan and up to 2 dated predictions.
5. **Investigate.** Up to 2 open questions or risks a night (5 at setup) are checked against the code. Claude Code runs in restricted mode with Read, Grep and Glob only. Each finding needs a file and an exact quote; Myelint opens the file and drops any finding whose quote is not there.
6. **Score.** A later sleep closes a prediction when the evidence appears (right). If its date passes first, it is wrong. The instinct it rested on moves +5 or -10 points; below 20% it is retired.
7. **Deep sleep.** Weekly: patterns become instincts, each project gets a profile, and older knowledge that was replaced is marked so.
8. **Feedback.** Correct / Wrong in the Cortex. Rejected items are never used as evidence again, and your verdicts are shown to the next sleep.

## Privacy and guardrails

- Brain, signals and view stay on your machine. The Cortex listens on 127.0.0.1 only.
- Claude Code does all the thinking. The text of signals goes to Claude through your own
  Claude Code login during sleep and recall; that is the only thing that leaves the machine.
  Check your employer's policy before pointing it at work code.
- The investigate step lets Claude Code read source files in the repo, so their content goes
  to Claude too. It needs a Claude Code version with `--restricted`; set `sleep.investigate`
  to 0 in `~/.myelint/config.json` to switch it off.
- Redaction is pattern-based: it catches the usual shapes of secrets, not every possible one.
- Myelint is read-only towards your tools. It never comments, sends or edits anything.
- `myelint pause` stops everything. `myelint remove --delete-brain` erases it.
- The screen sense is off unless you run `myelint connect screen`. It needs
  [screenpipe](https://screenpi.pe) running locally, which records everything visible,
  including other people's messages, and has its own licence terms for work use.

## How it compares

Myelint is not the only tool that gives a team a memory. An honest map, from a search in
November 2026:

| If you use | What it does well | What Myelint adds |
| --- | --- | --- |
| Your coding agent's built-in memory | Remembers facts about a repo across sessions. GitHub Copilot's stores them with citations to the code and shares them with collaborators. | It reads the whole history, including work done outside any agent session, and follows each decision to see what happened next. |
| A team memory kept in git | Decisions and notes as files in the repo, shared by push and pull. | Nobody has to write anything: it builds the memory from commits, reviews and tickets. |
| A hosted context engine | Cited answers across code, chat, tickets and docs for a whole company. | No server, no admin, no seat licence: one developer installs it alone, and the data stays on the machine. |
| Engineering analytics | Hotspots, knowledge maps and delivery forecasts on a dashboard. | The numbers sit next to the decisions behind them, and the tool scores its own forecasts. |

What we did not find in any of them: a check of what happened in the code after each
decision.

Where the others are ahead: they are mature products with real users and many integrations.
Myelint has not yet been run on a real project.

## Status of this version (1.0)

Run and checked (`python -m unittest discover -s tests`, 38 tests, on Python 3.9, 3.11, 3.12
and 3.13 on Linux, and clean under pyflakes): discovery, the git sense with diffs, redaction,
the graph and its day-by-day history, sleep / pulse / deep sleep / recall through the engine
protocol, closing open items, prediction scoring and expiry, code investigation with quote
checking, replaced knowledge, the radar, the heat score, `check` and its hook, decision
records, drop-in senses, notes, the prompt outbox, the one-run-at-a-time lock, feedback,
standup, the decision scorecard, the demo, the doctor, the local API, the Cortex in headless Chrome (time travel,
replay, heat lens, search, tabs, keys), the one-command setup, and the MCP server (Claude
Code 2.1 registers it and reports it connected).

Not yet run against the real thing:

- **A real Claude Code sleep or investigation.** Tests use `tests/fake_claude.py`, a
  stand-in that speaks the same stdin/JSON protocol. Claude Code 2.1 accepts the flags, but
  the prompts are untuned, and the quality of real predictions and findings is unknown.
- **A real project.** Everything has only seen made-up samples, the largest with three years
  and about 220 commits. A repo with tens of thousands of commits has not been tried. The heat weights
  (35/25/20/20) are a reasoned first guess, not a validated model.
- **The forecasts on a real project.** The methods are standard and each is tested against
  hand-worked numbers, but their accuracy on real work is unknown. On a made-up three-year
  history with random fixes the fix forecast scored no better than the base rate, and said
  so. Delivery dates assume no new tickets are added and, from git alone, that a ticket is
  finished after 14 days without a commit.
- **The decision scorecard on a real project.** The test is standard and checked against
  hand-worked numbers. On made-up histories where nothing changes it gave a clear verdict to
  between 0% and 4% of ordinary commits. Whether real decisions leave a mark this simple
  count can see is unknown, and it counts a fix by the words in the commit title.
- **A real team.** The shared brain has only met two made-up developers on one sample repo.
  How it behaves with real merges and ten people is unknown.
- **Jira through the browser.** Claude Code 2.1 accepts the command line, and the plumbing is
  tested with the stand-in. Whether a headless run can drive Chrome, and how well it reads a
  ticket page, is unknown.
- **GitHub, Jira, Azure DevOps, screenpipe.** Written to their documented APIs, tested
  against a local stub only. The GitLab example sense is untested.
- **The brain tools inside a live coding session**, and MCP clients other than Claude Code.
- **Auto-run** on macOS, Windows and Linux, and desktop notifications.
- **Windows and macOS.** Everything above was run on Linux only.

The team pages (`who`, `digest`, the first-day brief) are tested on the sample project only.

Not built: meeting prep, built-in GitLab and Linear senses, sharing instincts across a team.

MIT licence. The 3D view bundles 3d-force-graph (MIT); see `myelint/web/vendor/NOTICE`.
