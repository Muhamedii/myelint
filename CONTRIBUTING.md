# Contributing

    git clone <your fork> && cd myelint
    python -m unittest discover -s tests      # no network, no account, about 5 seconds
    python -m myelint demo                   # a brain to poke at

Read `ARCHITECTURE.md` first; it is short.

## Rules of the house

- **Standard library only.** No runtime dependencies. This is why people can audit it.
- **Evidence or it is dropped.** Anything a model returns must cite real ids and is validated
  in code. Never store a model's claim on trust.
- **No model where arithmetic will do.** Radar, heat, check, standup and the graph are
  deterministic. Keep them that way.
- **Read-only towards the outside.** A sense reads. Nothing comments, sends or edits.
- **Say what is untested.** The README has a status section. If you add something that has
  not met a real service, write it there.
- Every change comes with a test in `tests/test_e2e.py`, and `pyflakes` stays clean.

## Most wanted

1. **A real run.** Use it on a real project with Claude Code for a week and report what the
   sleep got wrong. This is worth more than any feature.
2. **Senses**: GitLab, Linear, Bitbucket, Gerrit. Start from `examples/sense_gitlab.py`.
3. **Windows and macOS**: scheduler registration and notifications have only run on Linux.
4. **Heat calibration**: does the score predict where the next bug lands on your repo?
5. **Prompts**: `SLEEP_PROMPT`, `PULSE_PROMPT` and `DEEP_PROMPT` in `sleep.py` are untuned.

## Writing a sense

One module, two names:

    NAME = "gitlab"

    def collect(cfg, store, since):      # since: ISO time, UTC
        yield {"uid": ..., "source": NAME, "kind": "pr", "ts": ..., "project": ...,
               "actor": ..., "title": ..., "body": ..., "url": ..., "refs": {...}}

`uid` must be stable and unique so a signal is never stored twice. `kind` is one of
`commit`, `merge`, `pr`, `ticket`, `note`. Raise an exception if you cannot run; the other
senses carry on. Test it by dropping the file into `~/.myelint/senses/` and running
`myelint sense`.
