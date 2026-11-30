# Changelog

## 1.0.0

First public release.

- **Senses**: git (commits with trimmed diffs), GitHub, Jira (by API token, or with no token
  through your logged-in Chrome, experimental), Azure DevOps, your own notes, and drop-in
  senses in one Python file. Secrets are redacted before anything is stored.
- **The graph**: people, code areas, tickets, pull requests and concepts, wired without a
  model. Links strengthen with use and fade with a 30-day half-life.
- **Reads from the first commit**: the whole history is on the map; reasoning covers recent
  work first, then older history in the background.
- **Sleep**: Claude Code, with tools off, turns signals into facts, decisions, risks,
  questions and promises. Anything without evidence is dropped.
- **Pulse**: a daily summary, decisions waiting, a plan, a radar and dated predictions.
- **Learning loop**: predictions are scored, instincts gain or lose confidence, your
  Correct / Wrong verdicts feed the next sleep, replaced decisions are marked.
- **Code investigation**: open questions are checked against the repo, read-only, and every
  finding must quote a line that is verified.
- **No-model tools**: radar, risk heat, `check` before a commit, standup, decision records
  (`adr`), handover briefs.
- **The Cortex**: a local 3D view with time travel and replay, a heat lens, search, and
  Today / Areas / Decisions tabs.
- **Forecast**: delivery dates (Monte Carlo), business rules and topics likely to change again
  and where the next fix will land (Poisson with forgetting), slow tickets and overdue
  questions (Kaplan-Meier), promises (Laplace), knowledge at risk (truck factor), all from the
  project's own history with no model. The fix forecast is graded with the Brier score.
- **Did it work?**: `myelint decisions` follows every decision: fixes in the files it touched,
  in equal stretches before and after, with a verdict only when chance is an unlikely
  explanation (exact binomial test, run with and without an adjustment for activity). It
  tests itself on ordinary commits and prints the false-alarm rate. Also shown in the view,
  the digest, the decision records and to coding agents.
- **Smarter inside**: recall ranks with personalised PageRank fused with keyword search; the
  pre-commit reminder uses association rules with support and confidence.
- **For the team**: `who` knows a code area, ticket or topic; `digest`, the week on one page
  with a source on every line; `brief`, a first-day brief for a new teammate. No model, and
  nothing from private notes.
- **A common brain for the team**: shared knowledge as one file in the repo, synced by git,
  taken in only when its evidence can be checked locally. Private notes never leave.
- **It shows you around**: setup ends with three things to try, the view opens with a short
  tour the first time, and `myelint team` walks a team through sharing.
- **MCP server** for coding agents, **one-word setup** that asks nothing, `demo`, `doctor`,
  `--json` output, pause and remove.
