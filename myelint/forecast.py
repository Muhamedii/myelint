"""Forecasts from the project's own history. No model: every number here is arithmetic you can check.

    fix_probability   where a fix is likely next       Poisson process, exponentially weighted,
                                                       shrunk toward the project rate (gamma prior)
    holt              how much an area will change     Holt's linear trend smoothing (1957)
    surge             is this week unusual             EWMA control chart (Roberts, 1959)
    kaplan_meier      how long open items stay open    Kaplan-Meier estimator (1958)
    truck_factor      whose leaving would hurt         degree of authorship (Fritz et al.) and the
                                                       truck-factor heuristic (Avelino et al., 2016)
    rules             what changes together            association rules (Zimmermann et al., 2004)
    brier / backtest  how good the forecasts are       Brier score (1950) against the base rate

And the same for the work itself, not only the code:

    delivery          when the tickets in progress      Monte Carlo simulation of weekly throughput
                      will be done
    topics            which rules and topics will move  the same Poisson model on decisions, questions
                      again, and which may need a fix   and replacements; noisy-OR over the linked code
    promises          which promises will be kept       Laplace's rule of succession on your record

The forecasts are graded: each one is stored, scored when its time is up, and the method is
replayed over the project's past so you see how it would have done before you trust it.
"""
import bisect
import json
import math
import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from . import store as st
from .radar import FIX

HORIZON = 14        # days ahead
HALF_LIFE = 45.0    # days: how fast an old fix stops counting
PRIOR_DAYS = 30.0   # the project-wide rate counts as much as this many days of an area's own history
DAY = 86400.0
QUIET = 14          # days without a commit before a ticket known only from git counts as finished
RULE_HORIZON = 14   # days ahead for "will this rule or topic move again"
DONE = {"done", "closed", "resolved", "completed", "complete", "merged", "released", "fixed", "cancelled",
        "canceled", "won't do", "wont do", "rejected", "removed"}


def commits(store):
    """Every commit as (day number, project, areas, files, author, is it a fix)."""
    out = []
    for c in store.rows("select ts,project,actor,title,refs from signals where kind='commit' order by ts"):
        refs = json.loads(c["refs"])
        mods = [m for m in refs.get("modules") or [] if m != "(root)"]
        out.append({"t": st.epoch(c["ts"]) / DAY, "project": c["project"], "areas": mods,
                    "files": refs.get("files") or [], "who": c["actor"] or "?", "fix": bool(FIX.search(c["title"] or "")),
                    "tickets": refs.get("tickets") or []})
    return out


# ---- 1. where a fix is likely next -------------------------------------------------------------

def rate(fix_days, first, now, base, half_life=HALF_LIFE, prior_days=PRIOR_DAYS) -> float:
    """Fixes per day, with recent fixes counting more and thin histories pulled toward the project rate.

        weighted fixes     w = sum 0.5^(age / half_life)
        weighted exposure  E = integral of the same weight over the days observed
        rate               (w + base * prior_days) / (E + prior_days)
    """
    w = sum(0.5 ** ((now - t) / half_life) for t in fix_days if t <= now)
    seen = max(0.0, now - first)
    exposure = half_life / math.log(2) * (1 - 0.5 ** (seen / half_life))
    return (w + base * prior_days) / (exposure + prior_days)


def chance(lam, horizon=HORIZON) -> float:
    """Poisson: the chance of at least one event in `horizon` days at `lam` events per day."""
    return 1 - math.exp(-lam * horizon)


def _areas(cs, upto=None):
    """area -> {"first": day, "fixes": [days], "changes": [days]} using commits up to `upto`."""
    out = {}
    for c in cs:
        if upto is not None and c["t"] > upto:
            break
        for m in c["areas"]:
            a = out.setdefault((c["project"], m), {"first": c["t"], "fixes": [], "changes": [], "who": Counter()})
            a["changes"].append(c["t"])
            a["who"][c["who"]] += 1
            if c["fix"]:
                a["fixes"].append(c["t"])
    return out


def _base(areas, now) -> float:
    """The project-wide fix rate per area and day, weighted the same way."""
    w = sum(0.5 ** ((now - t) / HALF_LIFE) for a in areas.values() for t in a["fixes"])
    e = sum(HALF_LIFE / math.log(2) * (1 - 0.5 ** (max(0.0, now - a["first"]) / HALF_LIFE)) for a in areas.values())
    return w / e if e else 0.0


def fix_chances(cs, now) -> dict:
    areas = {k: a for k, a in _areas(cs, now).items() if len(a["changes"]) >= 2}
    base = _base(areas, now)
    return {k: chance(rate(a["fixes"], a["first"], now, base)) for k, a in areas.items()}


# ---- 2. how much an area will change, and whether this week is unusual ---------------------------

def weekly(days, now, weeks=12) -> list:
    """Counts per week, oldest first; the last entry is the seven days ending now."""
    out = [0] * weeks
    for t in days:
        k = int((now - t) // 7)
        if 0 <= k < weeks:
            out[weeks - 1 - k] += 1
    return out


def holt(series, alpha=0.5, beta=0.3, ahead=2):
    """Holt's linear trend method. Returns (the sum of the next `ahead` steps, the trend per step)."""
    if len(series) < 2:
        return float(sum(series)) * ahead, 0.0
    level, trend = float(series[0]), float(series[1] - series[0])
    for x in series[1:]:
        last = level
        level = alpha * x + (1 - alpha) * (level + trend)
        trend = beta * (level - last) + (1 - beta) * trend
    return max(0.0, sum(level + (k + 1) * trend for k in range(ahead))), trend


def surge(series, lam=0.3, limit=3.0) -> bool:
    """EWMA control chart: is the latest week above the smoothed mean of the earlier weeks by 3 sigma?"""
    if len(series) < 5 or series[-1] < 4:
        return False
    mean = var = None
    for x in series[:-1]:
        if mean is None:
            mean, var = float(x), 0.0
        else:
            diff = x - mean
            mean += lam * diff
            var = (1 - lam) * (var + lam * diff * diff)
    return series[-1] > mean + limit * math.sqrt(var) and series[-1] >= 2 * max(mean, 1.0)


# ---- 3. how long open items stay open -----------------------------------------------------------

def kaplan_meier(items):
    """items: (days, settled?). Returns the survival curve [(day, share still open)]; open items are censored."""
    curve, at_risk, alive = [], len(items), 1.0
    for d in sorted({d for d, done in items if done}):
        gone_before = sum(1 for x, done in items if x < d)
        at_risk = len(items) - gone_before
        closed = sum(1 for x, done in items if done and x == d)
        if at_risk:
            alive *= 1 - closed / at_risk
            curve.append((d, alive))
    return curve


def quantile(curve, share):
    """The first day by which `share` of the items were settled, or None if that never happened."""
    return next((d for d, alive in curve if alive <= 1 - share), None)


def settling(store, now, project=None):
    rows = store.rows("select id,kind,text,ts,closed_at,status,project from engrams where kind in ('question','risk') "
                      "and status!='rejected'")
    rows = [r for r in rows if not project or r["project"] == project]
    items = []
    for r in rows:
        done = r["status"] in ("resolved", "superseded")
        end = st.epoch(r["closed_at"]) / DAY if done and r["closed_at"] else now
        items.append((max(0.0, round(end - st.epoch(r["ts"]) / DAY, 1)), done, r))
    curve = kaplan_meier([(d, done) for d, done, _ in items])
    median, late = quantile(curve, 0.5), quantile(curve, 0.75)
    closed = sum(1 for _, done, _ in items if done)
    out = {"settled": closed, "open": len(items) - closed, "median_days": median, "late_days": late, "overdue": []}
    if closed >= 3 and late is not None:
        out["overdue"] = sorted(({"id": r["id"], "kind": r["kind"], "text": r["text"], "days": round(d)}
                                 for d, done, r in items if not done and d > late), key=lambda x: -x["days"])[:5]
    return out


# ---- 4. whose leaving would hurt ----------------------------------------------------------------

def authorship(cs, project=None):
    """file -> the people who count as its authors, by degree of authorship (DOA).

        DOA = 3.293 + 1.098 * created_it + 0.164 * own_changes - 0.321 * ln(1 + changes_by_others)

    A person is an author of a file when their DOA is at least 3.293 and above 75% of the best DOA for it.
    """
    files = {}
    for c in cs:
        if project and c["project"] != project:
            continue
        for f in c["files"]:
            if f.startswith(".myelint/"):
                continue
            info = files.setdefault((c["project"], f), {"first": c["who"], "by": Counter()})
            info["by"][c["who"]] += 1
    out = {}
    for key, info in files.items():
        total = sum(info["by"].values())
        doa = {w: 3.293 + 1.098 * (w == info["first"]) + 0.164 * n - 0.321 * math.log(1 + total - n)
               for w, n in info["by"].items()}
        best = max(doa.values())
        out[key] = sorted(w for w, d in doa.items() if d >= 3.293 and d > 0.75 * best)
    return out


def truck_factor(authors):
    """How few people have to leave before more than half the files have no author left."""
    left = {f: set(a) for f, a in authors.items() if a}
    total, gone = len(left), []
    while total and sum(1 for a in left.values() if not a) <= total / 2:
        count = Counter(w for a in left.values() for w in a)
        if not count:
            break
        who = max(sorted(count), key=lambda w: count[w])
        gone.append(who)
        for a in left.values():
            a.discard(who)
    return gone


def knowledge(cs, project=None):
    from .senses.git import module_of
    authors = authorship(cs, project)
    by_area = defaultdict(list)
    for (proj, f), who in authors.items():
        by_area[(proj, module_of(f))].append(who)
    alone = defaultdict(list)
    for (proj, area), lists in by_area.items():
        if area == "(root)" or len(lists) < 2:
            continue
        only = {w for who in lists for w in who}
        if len(only) == 1 and all(lists):
            alone[next(iter(only))].append(area)
    gone = truck_factor(authors)
    return {"truck_factor": len(gone), "people": gone, "files": len(authors),
            "sole_author": [{"person": p, "areas": sorted(a)} for p, a in sorted(alone.items(), key=lambda x: -len(x[1]))]}


# ---- 5. what changes together -------------------------------------------------------------------

def rules(cs, project, changed, min_support=2, min_confidence=0.5, days=365, now=None):
    """For the files in a change: which other files changed in most of the commits that touched them.

    Association rules over commits: support = commits with both, confidence = support / commits with the file.
    """
    now = now if now is not None else (cs[-1]["t"] if cs else 0)
    changed = set(changed)
    with_file, both = Counter(), defaultdict(Counter)
    for c in cs:
        if c["project"] != project or now - c["t"] > days:
            continue
        hit = set(c["files"]) & changed
        for f in hit:
            with_file[f] += 1
        if 2 <= len(c["files"]) <= 25:   # a sweeping commit says little about what belongs together
            for f in hit:
                for g in c["files"]:
                    if g not in changed:
                        both[f][g] += 1
    out = {}
    for f, others in both.items():
        for g, n in others.items():
            conf = n / with_file[f]
            if n >= min_support and conf >= min_confidence and conf > out.get(g, {}).get("confidence", 0):
                out[g] = {"file": g, "with": f, "times": n, "of": with_file[f], "confidence": round(conf, 2)}
    return sorted(out.values(), key=lambda r: (-r["confidence"], -r["times"], r["file"]))[:5]


# ---- 6. how good are the forecasts --------------------------------------------------------------

def brier(pairs) -> float:
    """Mean squared difference between the chance given and what happened (0 perfect, 0.25 a coin flip)."""
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs) if pairs else 0.0


def backtest(cs, now, step=7, warmup=28, max_weeks=104):
    """Replay the fix forecast over the project's past: at each past week, forecast with only what was
    known then, and compare with what the next 14 days brought."""
    if not cs:
        return {"n": 0}
    fixes = defaultdict(list)
    for c in cs:
        if c["fix"]:
            for m in c["areas"]:
                fixes[(c["project"], m)].append(c["t"])
    pairs, t = [], max(cs[0]["t"] + warmup, now - max_weeks * 7)
    while t + HORIZON <= now:
        for key, p in fix_chances(cs, t).items():
            days = fixes.get(key, [])
            k = bisect.bisect_right(days, t)
            pairs.append((p, 1.0 if k < len(days) and days[k] <= t + HORIZON else 0.0))
        t += step
    if not pairs:
        return {"n": 0}
    base = sum(y for _, y in pairs) / len(pairs)
    score, ref = brier(pairs), brier([(base, y) for _, y in pairs])
    return {"n": len(pairs), "brier": round(score, 3), "base_brier": round(ref, 3), "base_rate": round(base, 2),
            "skill": round(1 - score / ref, 2) if ref else 0.0}


def remember(store, areas, now_ts) -> None:
    """Keep this week's fix forecasts so they can be scored when their fourteen days are up."""
    store.db.execute("create table if not exists forecasts(id integer primary key autoincrement, made text, due text, "
                     "subject text, p real, outcome real)")
    week_ago = st.to_utc(st.epoch(now_ts) - 7 * DAY)
    for a in areas:
        if not store.one("select id from forecasts where subject=? and made>?", (a["id"], week_ago)):
            store.db.execute("insert into forecasts(made,due,subject,p) values(?,?,?,?)",
                             (now_ts, st.to_utc(st.epoch(now_ts) + HORIZON * DAY), a["id"], a["chance"]))
    store.db.commit()


def score(store, cs, now_ts) -> dict:
    """Score the stored forecasts whose time is up, and report the record so far."""
    store.db.execute("create table if not exists forecasts(id integer primary key autoincrement, made text, due text, "
                     "subject text, p real, outcome real)")
    for f in store.rows("select * from forecasts where outcome is null and due<=?", (now_ts,)):
        proj, _, area = f["subject"].partition(":")[2].partition("/")
        a, b = st.epoch(f["made"]) / DAY, st.epoch(f["due"]) / DAY
        hit = any(c["fix"] and c["project"] == proj and area in c["areas"] and a < c["t"] <= b for c in cs)
        store.db.execute("update forecasts set outcome=? where id=?", (1.0 if hit else 0.0, f["id"]))
    store.db.commit()
    done = [(f["p"], f["outcome"]) for f in store.rows("select p,outcome from forecasts where outcome is not null")]
    return {"n": len(done), "brier": round(brier(done), 3) if done else None,
            "open": store.one("select count(*) c from forecasts where outcome is null")["c"]}


# ---- 7. the work itself: delivery, rules that keep moving, promises --------------------------------

def tickets(store, cs, now, project=None) -> dict:
    """Every ticket that has commits: when work started, when it last moved, and whether it is finished.

    Finished means the tracker says so, when a tracker is connected. From git alone it means no commit
    for 14 days, which is a guess, and is said to be one wherever it is shown.
    """
    out = {}
    for c in cs:
        if project and c["project"] != project:
            continue
        for k in c["tickets"]:
            t = out.setdefault((c["project"], k), {"key": k, "project": c["project"], "first": c["t"], "last": c["t"],
                                                   "commits": 0, "title": "", "status": None})
            t["last"], t["commits"] = max(t["last"], c["t"]), t["commits"] + 1
    for r in store.rows("select project,ts,title,refs from signals where kind='ticket' order by ts"):
        refs = json.loads(r["refs"])
        key = (r["project"], (refs.get("tickets") or [None])[0])
        if key in out:
            out[key].update(status=str(refs.get("status") or "").lower() or None, title=r["title"], seen=st.epoch(r["ts"]) / DAY)
    for t in out.values():
        if t["status"]:
            t["done"] = t["status"] in DONE
            t["end"] = max(t["last"], t.get("seen", t["last"])) if t["done"] else None
        else:
            t["done"] = now - t["last"] > QUIET
            t["end"] = t["last"] if t["done"] else None
        t["days"] = round((t["end"] if t["done"] else now) - t["first"] + 1, 1)
    return out


def monte_carlo(open_n, weekly_done, runs=2000, seed=7, cap=52):
    """How many weeks until `open_n` items are done, if each coming week looks like a random past week.
    Returns the weeks needed in half of the runs and in 85% of them, or None if nothing was ever finished."""
    if open_n <= 0:
        return {"p50": 0, "p85": 0}
    if not any(weekly_done):
        return None
    rnd, results = random.Random(seed), []
    for _ in range(runs):
        left, weeks = open_n, 0
        while left > 0 and weeks < cap:
            left -= rnd.choice(weekly_done)
            weeks += 1
        results.append(weeks)
    results.sort()
    return {"p50": results[runs // 2], "p85": results[int(runs * 0.85)]}


def delivery(store, cs, now, now_ts, project=None) -> dict:
    ts = tickets(store, cs, now, project)
    done = [t for t in ts.values() if t["done"]]
    doing = [t for t in ts.values() if not t["done"]]
    tracked = any(t["status"] for t in ts.values())
    per_week = weekly([t["end"] for t in done], now, 12)
    sample = per_week if tracked else per_week[:-2]          # from git alone the last two weeks cannot be finished yet
    sim = monte_carlo(len(doing), sample)
    day = lambda weeks: (datetime.fromtimestamp(st.epoch(now_ts), timezone.utc) + timedelta(weeks=weeks)).strftime("%Y-%m-%d")  # noqa: E731
    curve = kaplan_meier([(t["days"], t["done"]) for t in ts.values()])
    usual, long = quantile(curve, 0.5), quantile(curve, 0.85)
    slow = []
    if len(done) >= 5 and long is not None:
        slow = sorted(({"key": t["key"], "days": round(t["days"]), "title": t["title"]} for t in doing
                       if t["days"] > max(long, 3) and (t["status"] or now - t["last"] <= 3)), key=lambda x: -x["days"])[:5]
    return {"in_progress": len(doing), "finished": len(done), "per_week": round(sum(sample) / len(sample), 1) if sample else 0,
            "tracked": tracked, "weeks": sim, "half_by": day(sim["p50"]) if sim else None,
            "likely_by": day(sim["p85"]) if sim else None, "usual_days": usual, "long_days": long, "slow": slow,
            "keys": sorted(t["key"] for t in doing)[:12]}


def topics(store, now, odds, project=None) -> list:
    """Business rules and topics (the concepts the brain has learned), not folders.

    For each: the chance that it moves again within 14 days (a new decision, question, risk or a replaced
    decision), from how often that happened before; and the chance that its code needs a fix within 14 days,
    which is one minus the chance that none of the code areas behind it does (noisy-OR).
    """
    concepts = [c for c in store.rows("select id,label,project,first_seen from nodes where type='concept'")
                if not project or c["project"] in (None, project)]
    if not concepts:
        return []
    seen = {c["id"]: {"c": c, "events": [], "areas": set(), "decisions": 0, "replaced": 0, "open": 0} for c in concepts}
    for e in store.rows("select kind,status,ts,closed_at,nodes from engrams where status!='rejected' "
                        "and kind in ('decision','question','risk')"):
        nodes = json.loads(e["nodes"])
        for cid in nodes:
            if cid not in seen:
                continue
            x = seen[cid]
            x["events"].append(st.epoch(e["ts"]) / DAY)
            x["areas"] |= {n for n in nodes if n.startswith("module:")}
            x["decisions"] += e["kind"] == "decision"
            x["open"] += e["kind"] != "decision" and e["status"] in ("active", "confirmed")
            if e["status"] == "superseded" and e["closed_at"]:
                x["events"].append(st.epoch(e["closed_at"]) / DAY)
                x["replaced"] += 1
    for e in store.rows("select src,dst from edges where (src like 'concept:%' and dst like 'module:%') "
                        "or (dst like 'concept:%' and src like 'module:%')"):
        cid, mod = (e["src"], e["dst"]) if e["src"].startswith("concept:") else (e["dst"], e["src"])
        if cid in seen:
            seen[cid]["areas"].add(mod)
    # The event that made a topic known is not a move: only what happened after it counts, from then on.
    first = {cid: min(x["events"]) for cid, x in seen.items() if x["events"]}
    for x in seen.values():
        x["again"] = sorted(x["events"])[1:]
    w = sum(0.5 ** ((now - t) / HALF_LIFE) for x in seen.values() for t in x["again"])
    e_ = sum(HALF_LIFE / math.log(2) * (1 - 0.5 ** (max(0.0, now - first[cid]) / HALF_LIFE)) for cid in first)
    base = w / e_ if e_ else 0.0
    out = []
    for cid, x in seen.items():
        if not x["events"]:
            continue
        miss = 1.0
        for a in x["areas"]:
            proj_area = tuple(a.split(":", 1)[1].split("/", 1))
            miss *= 1 - odds.get(proj_area, 0.0)
        why = [f"{x['decisions']} decision{'s' if x['decisions'] != 1 else ''}"] if x["decisions"] else []
        if x["replaced"]:
            why.append(f"{x['replaced']} replaced")
        if x["open"]:
            why.append(f"{x['open']} open question{'s' if x['open'] != 1 else ''} or risk{'s' if x['open'] != 1 else ''}")
        out.append({"id": cid, "label": x["c"]["label"], "moves": round(chance(rate(x["again"], first[cid], now, base), RULE_HORIZON), 2),
                    "fix": round(1 - miss, 2) if x["areas"] else None, "why": why,
                    "areas": sorted(a.split("/", 1)[1] for a in x["areas"])})
    return sorted(out, key=lambda t: (-t["moves"], t["label"]))


def promises(store, now, project=None) -> dict:
    """Open promises with the chance each is kept: (kept + 1) / (made + 2), Laplace's rule of succession."""
    today = datetime.fromtimestamp(now * DAY, timezone.utc).strftime("%Y-%m-%d")
    kept = broken = 0
    waiting = []
    for e in store.rows("select id,text,due,status,outcome,closed_at,project from engrams where kind='promise' and status!='rejected'"):
        if project and e["project"] not in (None, project):
            continue
        if e["status"] == "resolved":
            if e["outcome"] in ("obsolete", "void"):
                continue
            late = e["due"] and e["closed_at"] and e["closed_at"][:10] > e["due"]
            kept, broken = kept + (not late), broken + bool(late)
        elif e["due"] and e["due"] < today:
            broken += 1
            waiting.append({"id": e["id"], "text": e["text"], "due": e["due"], "overdue": True})
        else:
            waiting.append({"id": e["id"], "text": e["text"], "due": e["due"], "overdue": False})
    p = round((kept + 1) / (kept + broken + 2), 2) if kept + broken else None   # no record yet: no number
    for x in waiting:
        x["chance"] = None if x["overdue"] else p
    return {"kept": kept, "broken": broken, "open": sorted(waiting, key=lambda x: (not x["overdue"], x["due"] or "9"))[:6]}


# ---- the forecast ------------------------------------------------------------------------------

def build(cfg, store, graph, project=None, keep=False) -> dict:
    now_ts = graph.as_of()
    now = st.epoch(now_ts) / DAY
    cs = commits(store)
    areas = {k: a for k, a in _areas(cs, now).items() if len(a["changes"]) >= 2}
    base = _base(areas, now)
    rows = []
    for (proj, mod), a in areas.items():
        lam = rate(a["fixes"], a["first"], now, base)
        series = weekly(a["changes"], now)
        expected, trend = holt(series)
        why = []
        if a["fixes"]:
            ago = round(now - max(a["fixes"]))
            why.append(f"{len(a['fixes'])} fix{'es' if len(a['fixes']) != 1 else ''}, the last {ago} day{'s' if ago != 1 else ''} ago")
        else:
            why.append("no fixes yet")
        direction = "rising" if trend > 0.25 else "falling" if trend < -0.25 else "steady"
        why.append(f"about {round(expected)} change{'s' if round(expected) != 1 else ''} expected, {direction}")
        rows.append({"id": f"module:{proj}/{mod}", "label": mod, "project": proj, "chance": round(chance(lam), 2),
                     "expected_changes": round(expected, 1), "trend": direction, "surge": surge(series),
                     "weeks": series, "why": why})
    rows.sort(key=lambda r: (-r["chance"], r["label"]))
    if keep:
        remember(store, rows, now_ts)
    shown = [r for r in rows if not project or r["project"] == project]
    odds = {(r["project"], r["label"]): r["chance"] for r in rows}
    return {"as_of": now_ts[:10], "horizon": HORIZON, "rule_horizon": RULE_HORIZON,
            "delivery": delivery(store, cs, now, now_ts, project), "topics": topics(store, now, odds, project),
            "promises": promises(store, now, project), "areas": shown,
            "surges": [r["label"] for r in shown if r["surge"]],
            "settling": settling(store, now, project), "knowledge": knowledge(cs, project),
            "record": {"backtest": backtest(cs, now), "live": score(store, cs, now_ts)}}


def headline(fc, limit=4) -> list:
    """The few lines worth putting in front of someone today: the work first, then the code."""
    out, d = [], fc["delivery"]
    if d["in_progress"] and d["weeks"]:
        out.append(f"{d['in_progress']} tickets in progress: likely all done by {d['likely_by']} (half the time by {d['half_by']})")
    out += [f"{t['key']} has been in progress {t['days']} days, longer than most tickets here" for t in d["slow"][:1]]
    out += [f"{round(t['moves'] * 100)}% chance that \"{t['label']}\" changes again within {fc['rule_horizon']} days ({', '.join(t['why'])})"
            for t in fc["topics"][:1] if t["moves"] >= 0.4]
    out += [f"A promise is past its date: {p['text'][:90]}" for p in fc["promises"]["open"][:1] if p["overdue"]]
    out += [f"{round(a['chance'] * 100)}% chance of a fix in {a['label']} within {fc['horizon']} days ({a['why'][0]})"
            for a in fc["areas"][:2] if a["chance"] >= 0.3]
    out += [f"{label} is changing far faster than usual this week" for label in fc["surges"][:1]]
    if fc["settling"]["overdue"]:
        o = fc["settling"]["overdue"][0]
        out.append(f"A {o['kind']} has been open {o['days']} days, longer than three in four ever were: {o['text'][:90]}")
    return out[:limit]


def render(fc, ui) -> str:
    bt, live, kn, se = fc["record"]["backtest"], fc["record"]["live"], fc["knowledge"], fc["settling"]
    d, pr = fc["delivery"], fc["promises"]
    out = [ui.bold("Forecast") + ui.dim(f"   as of {fc['as_of']}"), "", ui.bold("When the work in progress will be done")]
    if not d["in_progress"]:
        out.append(ui.dim("  no tickets in progress"))
    elif not d["weeks"]:
        out.append(ui.dim(f"  {d['in_progress']} tickets in progress; none finished long enough ago to judge the pace"))
    else:
        out.append(f"  {d['in_progress']} tickets in progress, about {d['per_week']} finished a week. If nothing is added:")
        out.append(f"  half the time all done by {ui.bold(d['half_by'])}, 85% of the time by {ui.bold(d['likely_by'])}")
    for t in d["slow"]:
        out.append(ui.yellow("  slow     ") + f"{t['key']}, {t['days']} days in progress; most take under {round(d['long_days'])}")
    if d["in_progress"] and not d["tracked"]:
        out.append(ui.dim("  (from git alone: a ticket counts as finished after 14 days without a commit)"))
    out += ["", ui.bold(f"Rules and topics likely to move in the next {fc['rule_horizon']} days")]
    width = max((len(t["label"]) for t in fc["topics"][:6]), default=10)
    for t in fc["topics"][:6]:
        pct = round(t["moves"] * 100)
        paint = ui.red if pct >= 60 else ui.yellow if pct >= 35 else ui.dim
        fix = f" · {round(t['fix'] * 100)}% chance its code needs a fix" if t["fix"] else ""
        out.append(f"  {t['label']:<{width}}  {paint(ui.bar(pct))} {pct:>3}%  " + ui.dim(", ".join(t["why"]) + fix))
    if not fc["topics"]:
        out.append(ui.dim("  no topics learned yet (they come from the nightly reasoning)"))
    if pr["open"]:
        out += ["", ui.bold("Promises")]
        for p in pr["open"]:
            when = f"due {p['due']}" if p["due"] else "no date"
            odds = (ui.red("past its date") if p["overdue"] else "no record of earlier promises yet" if p["chance"] is None
                    else f"{round(p['chance'] * 100)}% likely kept (record: {pr['kept']} kept, {pr['broken']} not)")
            out.append(f"  {when}  {p['text'][:90]}  " + ui.dim(odds))
    out += ["", ui.bold(f"Where a fix is most likely in the next {fc['horizon']} days")]
    width = max((len(a["label"]) for a in fc["areas"]), default=10)
    for a in fc["areas"][:8]:
        pct = round(a["chance"] * 100)
        paint = ui.red if pct >= 60 else ui.yellow if pct >= 35 else ui.dim
        out.append(f"  {a['label']:<{width}}  {paint(ui.bar(pct))} {pct:>3}%  " + ui.dim(" · ".join(a["why"]))
                   + (ui.red("  surge") if a["surge"] else ""))
    if not fc["areas"]:
        out.append(ui.dim("  not enough history yet"))
    out += ["", ui.bold("Open questions and risks")]
    if se["median_days"] is None:
        out.append(ui.dim(f"  {se['open']} open, {se['settled']} settled: too few settled to say how long they usually take"))
    else:
        out.append(f"  half are settled within {round(se['median_days'])} day{'s' if round(se['median_days']) != 1 else ''}; {se['open']} open now")
        for o in se["overdue"]:
            out.append(ui.yellow("  overdue  ") + f"{o['kind']}, {o['days']} days: {o['text'][:100]} " + ui.dim(f"(e{o['id']})"))
    out += ["", ui.bold("Knowledge at risk")]
    if kn["files"]:
        out.append(f"  truck factor {kn['truck_factor']}: most files lose their author if "
                   + (" and ".join(kn["people"]) or "nobody") + (" leave" if len(kn["people"]) != 1 else " leaves"))
        for s in kn["sole_author"][:3]:
            out.append(f"  {s['person']} is the only author of {', '.join(s['areas'][:4])}")
    else:
        out.append(ui.dim("  not enough history yet"))
    out += ["", ui.bold("How good are these numbers")]
    if bt.get("n", 0) >= 20:
        verdict = (f"{round(bt['skill'] * 100)}% better than always guessing the base rate" if bt["skill"] > 0.02
                   else "no better than always guessing the base rate: treat the fix chances as a ranking only")
        out.append(f"  replayed on this project's past: {bt['n']} forecasts, Brier {bt['brier']} "
                   f"against {bt['base_brier']} for the base rate. {verdict[0].upper() + verdict[1:]}.")
    else:
        out.append(ui.dim("  too little history to replay the forecast on this project's past"))
    if live["n"]:
        out.append(f"  scored since you started: {live['n']} forecasts, Brier {live['brier']} ({live['open']} still running)")
    else:
        out.append(ui.dim(f"  {live['open']} live forecasts running; they are scored when their {fc['horizon']} days are up"))
    return "\n".join(out)
