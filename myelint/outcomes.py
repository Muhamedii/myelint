"""Did it work? What happened in the code after each decision. No model: only counting.

For every decision the brain holds, take the files it touched (or the code area it is about) and
count the fixes there in an equal stretch of days before and after:

    window   W = min(90 days, days since the decision, days the code existed before it)
    before   fixes in [T - W, T)        after   fixes in (T, T + W]

A verdict is given only when the difference is unlikely to be chance. With n = before + after fixes,
"nothing changed" means each fix falls after the decision with chance p0, so after ~ Binomial(n, p0)
(the conditional test for two Poisson rates, Przyborowski and Wilenski, 1940). It is run twice:
with p0 = 1/2 (equal time), and with p0 = the share of ordinary, non-fix changes that fell after
(so a quiet stretch is not mistaken for an improvement). Both must give p <= 0.10.

The scorecard grades itself too: every ordinary commit is judged as if it had been a decision, and
the share that gets a clear verdict anyway is shown next to the real ones (a placebo test).

It says what followed a decision, never that the decision caused it.
"""
import json
import math
import random
from datetime import datetime, timezone

from . import store as st
from .radar import FIX

DAY = 86400.0
MAX_WINDOW = 90     # days looked at on each side
MIN_WINDOW = 21     # fewer days than this on either side: no verdict
MIN_FIXES = 3       # fewer fixes than this in total: nothing to compare
ALPHA = 0.10        # how unlikely "by chance" must be for a clear verdict
SWEEPING = 25       # a change touching more files than this says nothing about any one of them
CLEAR = ("fewer", "more")
MARK = {"fewer": "better", "leaning_fewer": "better?", "same": "same", "leaning_more": "worse?", "more": "worse",
        "early": "too early", "new": "no before", "quiet": "quiet", "none": "not code"}


def binom_two_sided(n, k, p0=0.5) -> float:
    """Exact two-sided binomial test: the chance of an outcome as unlikely as k or more so."""
    if n <= 0:
        return 1.0
    p0 = min(max(p0, 1e-9), 1 - 1e-9)
    pmf = [math.comb(n, i) * p0 ** i * (1 - p0) ** (n - i) for i in range(n + 1)]
    return min(1.0, sum(x for x in pmf if x <= pmf[k] * (1 + 1e-9)))


def judge(before, after, quiet_before, quiet_after):
    """(verdict, chance) from fixes and ordinary changes on each side of equal windows."""
    n = before + after
    if n < MIN_FIXES:
        return "quiet", None
    share = (quiet_after + 1) / (quiet_after + quiet_before + 2)   # smoothed, so one stray change decides nothing
    p = max(binom_two_sided(n, after, 0.5), binom_two_sided(n, after, share))
    if after == before or abs(after - before) <= 1:
        return "same", round(p, 3)
    way = "fewer" if after < before else "more"
    return (way if p <= ALPHA else f"leaning_{way}"), round(p, 3)


def history(store):
    """Every commit, oldest first: (signal number, day, project, files, areas, is it a fix)."""
    out = []
    for c in store.rows("select n,ts,project,title,refs from signals where kind='commit' order by ts"):
        refs = json.loads(c["refs"])
        out.append({"n": c["n"], "t": st.epoch(c["ts"]) / DAY, "project": c["project"],
                    "files": set(refs.get("files") or []),
                    "areas": {m for m in refs.get("modules") or [] if m != "(root)"},
                    "fix": bool(FIX.search(c["title"] or ""))})
    return out


def _touches(c, project, scope):
    if c["project"] != project:
        return False
    return bool(c["files"] & scope["files"]) if scope["files"] else bool(c["areas"] & scope["areas"])


def measure(cs, project, scope, t, now, skip=()):
    """Count what happened around day `t` in the files or areas of `scope`. `skip`: the decision's own commits."""
    hits = [c for c in cs if c["n"] not in skip and _touches(c, project, scope)]
    earlier = [c["t"] for c in hits if c["t"] < t]
    age, lived = now - t, (t - min(earlier)) if earlier else 0.0
    out = {"window": None, "before": None, "after": None, "chance": None}
    if age < MIN_WINDOW:
        out.update(verdict="early", ready=t + MIN_WINDOW)
        return out
    if lived < MIN_WINDOW:      # the code was new: there is no before, only what followed
        w = min(MAX_WINDOW, age)
        out.update(verdict="new", window=round(w),
                   after={"fixes": sum(1 for c in hits if t < c["t"] <= t + w and c["fix"]),
                          "changes": sum(1 for c in hits if t < c["t"] <= t + w)})
        return out
    w = min(MAX_WINDOW, age, lived)
    side = lambda lo, hi: [c for c in hits if lo <= c["t"] < hi]   # noqa: E731
    b, a = side(t - w, t), [c for c in hits if t < c["t"] <= t + w]
    fb, fa = sum(c["fix"] for c in b), sum(c["fix"] for c in a)
    verdict, p = judge(fb, fa, len(b) - fb, len(a) - fa)
    out.update(verdict=verdict, chance=p, window=round(w), before={"fixes": fb, "changes": len(b)},
               after={"fixes": fa, "changes": len(a)})
    return out


def _n(count, word="fix"):
    plural = {"fix": "fixes", "day": "days", "file": "files"}[word]
    return f"{count} {word if count == 1 else plural}"


def sentence(o) -> str:
    """One plain line. It says what followed, never why."""
    v, w = o["verdict"], o.get("window")
    if v == "none":
        return "Not tied to code, so there is nothing to count."
    if v == "early":
        return f"Too early to say. It can be judged from {o['ready_day']}."
    if v == "new":
        return (f"The code was new when this was decided, so there is no before. "
                f"{_n(o['after']['fixes'])} followed in {_n(w, 'day')}.")
    counts = f"{_n(o['before']['fixes'])} in the {w} days before, {o['after']['fixes']} in the {w} days after."
    tail = {"quiet": "Too few fixes to compare.",
            "same": "No real change.",
            "fewer": "Fewer fixes followed, and that is unlikely to be chance.",
            "leaning_fewer": "Fewer fixes so far, but too few to be sure.",
            "more": "More fixes followed, and that is unlikely to be chance. Worth a second look.",
            "leaning_more": "More fixes so far, but too few to be sure."}[v]
    return f"{counts} {tail}"


def placebo(cs, now, project=None, limit=300, seed=7):
    """Judge ordinary commits as if they were decisions. The share with a clear verdict is the false-alarm rate."""
    pool = [c for c in cs if c["files"] and len(c["files"]) <= SWEEPING and (not project or c["project"] == project)]
    if len(pool) > limit:
        pool = random.Random(seed).sample(pool, limit)
    judged = clear = 0
    for c in pool:
        m = measure(cs, c["project"], {"files": c["files"], "areas": set()}, c["t"], now, skip={c["n"]})
        if m["verdict"] in ("early", "new"):
            continue
        judged += 1
        clear += m["verdict"] in CLEAR
    return {"judged": judged, "clear": clear, "rate": round(clear / judged, 2) if judged >= 20 else None}


def build(cfg, store, graph, project=None) -> dict:
    """Every decision with what followed it, newest first, plus the summary and the placebo rate."""
    now_ts = graph.as_of()
    now = st.epoch(now_ts) / DAY
    cs = history(store)
    by_n = {c["n"]: c for c in cs}
    day = lambda d: datetime.fromtimestamp(d * DAY, timezone.utc).strftime("%Y-%m-%d")   # noqa: E731
    out = []
    for e in store.rows("select id,title,text,project,ts,status,closed_at,nodes,evidence,origin from engrams "
                        "where kind='decision' and status!='rejected' order by ts desc"):
        if project and e["project"] not in (None, project):
            continue
        t = st.epoch(e["ts"]) / DAY
        own = [by_n[n] for n in json.loads(e["evidence"]) if n in by_n]
        files = set().union(*[c["files"] for c in own if len(c["files"]) <= SWEEPING]) if own else set()
        areas = {n.split(":", 1)[1].split("/", 1)[1] for n in json.loads(e["nodes"])
                 if n.startswith("module:") and "/" in n}
        scope = {"files": files, "areas": areas if not files else set()}
        if files or areas:
            o = measure(cs, e["project"], scope, t, now, skip={c["n"] for c in own})
        else:
            o = {"verdict": "none", "window": None, "before": None, "after": None, "chance": None}
        if o.get("ready"):
            o["ready_day"] = day(o.pop("ready"))
        replaced = e["status"] == "superseded"
        held = round(((st.epoch(e["closed_at"]) / DAY if replaced and e["closed_at"] else now) - t))
        where = (f"{_n(len(files), 'file')} it touched" if files else ", ".join(sorted(areas))) or None
        o.update(id=e["id"], title=e["title"], text=e["text"], project=e["project"], date=e["ts"][:10],
                 where=where, files=sorted(files)[:12], replaced=replaced, held_days=max(0, held),
                 age_days=max(0, round(now - t)),
                 mark=MARK[o["verdict"]], from_teammate=e.get("origin") or None)
        o["line"] = sentence(o)
        out.append(o)
    tally = {v: sum(1 for o in out if o["verdict"] == v) for v in MARK}
    judged = [o for o in out if o["verdict"] not in ("early", "new", "none")]
    return {"as_of": now_ts[:10], "decisions": out,
            "summary": {"decisions": len(out), "judged": len(judged), "fewer": tally["fewer"], "more": tally["more"],
                        "leaning_fewer": tally["leaning_fewer"], "leaning_more": tally["leaning_more"],
                        "no_clear_change": tally["same"] + tally["quiet"], "too_early": tally["early"],
                        "no_before": tally["new"], "not_code": tally["none"],
                        "replaced": sum(1 for o in out if o["replaced"])},
            "placebo": placebo(cs, now, project)}


def by_id(res) -> dict:
    return {o["id"]: o for o in res["decisions"]}


def notable(res, limit=3) -> list:
    """The few worth saying out loud: clear verdicts first, then the leanings."""
    order = {"more": 0, "fewer": 1, "leaning_more": 2, "leaning_fewer": 3}
    rows = sorted((o for o in res["decisions"] if o["verdict"] in order), key=lambda o: (order[o["verdict"]], o["date"]))
    return rows[:limit]


def news(res, days=7, limit=4) -> list:
    """For the weekly page: decisions that became old enough to judge this week, and any followed by clearly more fixes."""
    fresh = [o for o in res["decisions"] if o["verdict"] not in ("early", "none", "quiet")
             and MIN_WINDOW <= o["age_days"] < MIN_WINDOW + days]
    again = [o for o in res["decisions"] if o["verdict"] == "more" and o not in fresh]
    return (fresh + again)[:limit]


def trust(res) -> str:
    """How much the verdicts are worth here, in one line."""
    pl = res["placebo"]
    if pl["rate"] is None:
        return "Too little history to test the scorecard on this project yet: read the verdicts as hints."
    line = (f"For comparison, {pl['judged']} ordinary commits were judged the same way: "
            f"{round(pl['rate'] * 100)}% got a clear verdict by chance.")
    if pl["rate"] > 0.2:
        line += " That is high: this project swings a lot by itself, so read the verdicts as hints."
    return line


def render(res, ui) -> str:
    s = res["summary"]
    out = [ui.bold("Decisions, and what followed") + ui.dim(f"   as of {res['as_of']}"), ""]
    if not res["decisions"]:
        return "\n".join(out + [ui.dim("  No decisions learned yet. They come from commits, pull requests and tickets.")])
    paint = {"fewer": ui.green, "leaning_fewer": ui.green, "more": ui.red, "leaning_more": ui.yellow}
    for o in res["decisions"]:
        tag = paint.get(o["verdict"], ui.dim)(f"{o['mark']:<10}")
        state = f"replaced after {_n(o['held_days'], 'day')}" if o["replaced"] else f"in force {_n(o['held_days'], 'day')}"
        out.append(f"  {tag} {ui.bold(o['title'][:70])}  " + ui.dim(f"{o['date']} · {state} · e{o['id']}"))
        out.append(f"             {o['line']}" + (ui.dim(f"  ({o['where']})") if o["where"] else ""))
    out += ["", f"  {s['judged']} of {s['decisions']} could be judged: {s['fewer']} followed by clearly fewer fixes, "
                f"{s['more']} by clearly more, {s['judged'] - s['fewer'] - s['more']} with no clear change."]
    out.append(ui.dim("  " + trust(res)))
    out.append(ui.dim("  This shows what followed each decision, not that the decision caused it."))
    return "\n".join(out)
