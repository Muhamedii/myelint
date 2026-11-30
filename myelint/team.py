"""For the team: who knows what, the week in one page, and a first-day brief for a new teammate.

None of this needs a model. It is built from what the brain already holds, and it leaves out
anything that rests on your private notes or your screen, so it is safe to post.
"""
import json
from collections import defaultdict

from . import forecast, outcomes, radar, share
from . import store as st

DAY = 86400.0


def shareable(store, e) -> bool:
    """True when everything this engram rests on is something the whole team can see."""
    sigs = [store.one("select * from signals where n=?", (n,)) for n in json.loads(e["evidence"])]
    refs = [share.portable(s) for s in sigs]
    return bool(refs) and not any(private for _, private in refs)


def cite(store, e) -> str:
    """Where a piece of knowledge comes from, in words a person can follow up."""
    for n in json.loads(e["evidence"])[:4]:
        s = store.one("select kind,actor,ts,refs,title from signals where n=?", (n,))
        if not s or s["kind"] not in ("commit", "merge", "pr", "ticket"):
            continue
        refs = json.loads(s["refs"])
        who = f" by {s['actor']}" if s["actor"] else ""
        if s["kind"] in ("commit", "merge"):
            ticket = f", {refs['tickets'][0]}" if refs.get("tickets") else ""
            return f"commit {refs.get('sha', '')[:7]}{who}, {s['ts'][:10]}{ticket}"
        if s["kind"] == "pr":
            return f"pull request #{refs.get('pr')}{who}, {s['ts'][:10]}"
        return f"{(refs.get('tickets') or ['ticket'])[0]}, {s['ts'][:10]}"
    return ""


# ---- who knows this ----------------------------------------------------------------------------

def who(cfg, store, graph, about, proj=None):
    """People ranked by how much they know about a code area, ticket, topic or decision, with the reason."""
    from .mcp import find_node
    nid = find_node(cfg, store, about, proj)
    if not nid:
        return None
    node = store.one("select * from nodes where id=?", (nid,))
    now = st.epoch(graph.as_of()) / DAY
    labels = {r["id"]: r["label"] for r in store.rows("select id,label from nodes where type='person'")}
    people = defaultdict(lambda: {"score": 0.0, "why": [], "last": None})

    def seen(pid, when):
        day = st.epoch(when) / DAY
        if people[pid]["last"] is None or day > people[pid]["last"]:
            people[pid]["last"] = day

    for e in store.rows("select * from edges where (src=? and dst like 'person:%') or (dst=? and src like 'person:%')", (nid, nid)):
        pid = e["src"] if e["src"].startswith("person:") else e["dst"]
        people[pid]["score"] += e["weight"]
        seen(pid, e["last_seen"])
        verb = {"works_on": "works on it", "reviews": "reviews it", "reviewed": "reviewed it", "owns": "owns it",
                "opened": "opened it", "discussed": "discussed it", "reported": "reported it"}.get(e["rel"])
        if verb and verb not in people[pid]["why"]:
            people[pid]["why"].append(verb)
    by_name = {v: k for k, v in labels.items()}
    if node["type"] == "module":
        proj_name, area = nid.split(":", 1)[1].split("/", 1)
        from .senses.git import module_of
        files = {f: a for (p, f), a in forecast.authorship(forecast.commits(store), proj_name).items() if module_of(f) == area}
        count = defaultdict(int)
        for authors in files.values():
            for a in authors:
                count[a] += 1
        for name, n in count.items():
            pid = by_name.get(name)
            if pid:
                people[pid]["score"] += 2.0 * n
                people[pid]["why"].insert(0, f"main author of {n} of its {len(files)} files")
    else:
        cited = defaultdict(int)
        for e in store.rows("select evidence from engrams where status!='rejected' and nodes like ?", (f'%"{nid}"%',)):
            for n in json.loads(e["evidence"]):
                s = store.one("select actor,ts from signals where n=? and kind in ('commit','merge','pr')", (n,))
                if s and s["actor"] in by_name:
                    cited[by_name[s["actor"]]] += 1
                    seen(by_name[s["actor"]], s["ts"])
        for pid, n in cited.items():
            people[pid]["score"] += 1.5 * n
            people[pid]["why"].insert(0, f"did the work behind {n} thing{'s' if n != 1 else ''} known about it")
    ranked = sorted(({"id": pid, "name": labels.get(pid, pid), "score": round(p["score"], 1), "why": p["why"][:3],
                      "days_ago": None if p["last"] is None else max(0, round(now - p["last"]))}
                     for pid, p in people.items() if p["score"] > 0), key=lambda x: -x["score"])[:5]
    total = sum(p["score"] for p in ranked) or 1.0
    for p in ranked:
        p["share"] = round(p["score"] / total, 2)
    return {"id": nid, "label": node["label"], "type": node["type"], "people": ranked,
            "alone": bool(ranked) and (len(ranked) == 1 or ranked[0]["share"] >= 0.75)}


def render_who(res, ui) -> str:
    if not res["people"]:
        return f"Nobody is linked to {res['label']} yet."
    out = [ui.bold(f"Who knows {res['label']}")]
    width = max(len(p["name"]) for p in res["people"])
    for p in res["people"]:
        ago = "" if p["days_ago"] is None else f" · last active {p['days_ago']} day{'s' if p['days_ago'] != 1 else ''} ago"
        out.append(f"  {p['name']:<{width}}  {ui.bar(p['share'] * 100, 8)}  " + ui.dim(", ".join(p["why"]) + ago))
    first = res["people"][0]["name"]
    out.append("")
    if res["alone"]:
        out.append(ui.yellow(f"Ask {first}. Nobody else knows this well: worth pairing someone in."))
    else:
        out.append(f"Ask {first} first. If they are away: {res['people'][1]['name']}.")
    return "\n".join(out)


# ---- the week in one page ----------------------------------------------------------------------

def digest(cfg, store, graph, proj, days=7) -> str:
    """What the team decided, settled and left open this week, and what is coming. Markdown, ready to post."""
    name = proj["name"]
    end_ts = graph.as_of()
    start = st.to_utc(st.epoch(end_ts) - days * DAY)
    rows = [e for e in store.rows("select * from engrams where project=? and status!='rejected' order by ts", (name,))
            if shareable(store, e)]
    line = lambda e, extra="": f"- {e['text']}" + (f" {extra}" if extra else "") + (f"  \n  _{cite(store, e)}_" if cite(store, e) else "")  # noqa: E731
    decided = [e for e in rows if e["kind"] == "decision" and e["ts"] >= start and e["status"] != "superseded"]
    replaced = [e for e in rows if e["status"] == "superseded" and (e["closed_at"] or "") >= start]
    settled = [e for e in rows if e["kind"] in ("question", "risk") and e["status"] == "resolved" and (e["closed_at"] or "") >= start]
    opened = [e for e in rows if e["kind"] in ("question", "risk") and e["status"] in ("active", "confirmed") and e["ts"] >= start]
    waiting = [e for e in rows if e["kind"] in ("question", "risk") and e["status"] in ("active", "confirmed") and e["ts"] < start][:5]
    fc = forecast.build(cfg, store, graph, name)
    out = [f"# {name}: the week to {end_ts[:10]}", ""]
    quiet = not (decided or replaced or settled or opened)
    if quiet:
        out += ["Nothing was decided, settled or newly questioned this week.", ""]
    for title, items, fmt in (
            ("Decided", decided, lambda e: line(e)),
            ("Changed our mind", replaced, lambda e: line(e, f"**No longer holds.** {(e['note'] or '').split(': ', 1)[-1][:200]}")),
            ("Settled", settled, lambda e: line(e, f"**{(e['outcome'] or 'settled').capitalize()}.** {(e['note'] or '')[:200]}")),
            ("New questions and risks", opened, lambda e: line(e)),
            ("Still open from before", waiting,
             lambda e: line(e, f"(open {max(1, round((st.epoch(end_ts) - st.epoch(e['ts'])) / DAY))} days)"))):
        if items:
            out += [f"## {title}", ""] + [fmt(e) for e in items] + [""]
    ok = {e["id"] for e in rows}
    followed = [o for o in outcomes.news(outcomes.build(cfg, store, graph, name), days) if o["id"] in ok]
    if followed:
        out += ["## What followed earlier decisions", ""]
        out += [f"- {o['text']} ({o['date']})  \n  {o['line']}" for o in followed]
        out += ["", "_Counted from the commit history: what followed each decision, not proof that it caused it._", ""]
    ahead = forecast.headline(fc, limit=5)
    if ahead:
        out += ["## Coming up", ""] + [f"- {x}" for x in ahead] + [""]
    kn = fc["knowledge"]
    if kn["sole_author"]:
        out += ["## Worth sharing around", ""]
        out += [f"- {s['person']} is the only author of {', '.join(s['areas'][:4])}" for s in kn["sole_author"][:4]] + [""]
    out += ["---", "_Written by Myelint from the team's commits, pull requests and tickets. Every line above names where it "
            "comes from. Nothing from anyone's private notes is included._"]
    return "\n".join(out)


# ---- a first-day brief -------------------------------------------------------------------------

def onboarding(cfg, store, graph, proj) -> str:
    """What a new teammate should know first: why things are the way they are, what is open, who to ask."""
    name = proj["name"]
    rows = [e for e in store.rows("select * from engrams where project=? and status in ('active','confirmed') order by ts desc", (name,))
            if shareable(store, e)]
    decisions = [e for e in rows if e["kind"] == "decision"][:12]
    open_items = [e for e in rows if e["kind"] in ("question", "risk")][:8]
    facts = [e for e in rows if e["kind"] == "fact"][:8]
    out = [f"# Starting on {name}", "", "What the team already knows, so you do not have to find it out again.", ""]
    if decisions:
        out += ["## Why things are the way they are", ""]
        out += [f"- {e['text']}" + (f"  \n  _{cite(store, e)}_" if cite(store, e) else "") for e in decisions] + [""]
    if facts:
        out += ["## Good to know", ""] + [f"- {e['text']}" for e in facts] + [""]
    rules = store.rows("select text,confidence from instincts where status='active' and project=? order by confidence desc limit 6", (name,))
    if rules:
        out += ["## What experience has taught the team", ""] + [f"- {r['text']}" for r in rules] + [""]
    if open_items:
        out += ["## Not settled yet", ""] + [f"- ({e['kind']}) {e['text']}" for e in open_items] + [""]
    hot = [h for h in radar.heat(cfg, store, graph) if h["project"] == name][:3]
    if hot:
        out += ["## Where to be careful", ""]
        out += [f"- **{h['label']}**: " + ", ".join(w.replace("only you work here", f"only {h['owner']} works here") for w in h["why"])
                for h in hot] + [""]
    asks = []
    for h in [h for h in radar.heat(cfg, store, graph) if h["project"] == name][:6]:
        res = who(cfg, store, graph, h["id"], proj)
        if res and res["people"]:
            second = f", then {res['people'][1]['name']}" if len(res["people"]) > 1 and not res["alone"] else ""
            asks.append(f"- **{h['label']}**: {res['people'][0]['name']}{second}")
    if asks:
        out += ["## Who to ask", ""] + asks + [""]
    words = [c for c in store.rows("select label,summary from nodes where type='concept' and (project=? or project is null) "
                                   "order by weight desc limit 10", (name,)) if c["summary"]]
    if words:
        out += ["## Words you will hear", ""] + [f"- **{c['label']}**: {c['summary']}" for c in words] + [""]
    out += ["---", "_Written by Myelint from the team's commits, pull requests and tickets. The lessons under "
            "\"What experience has taught the team\" are the brain's own summary: read them before you pass this on._"]
    return "\n".join(out)
