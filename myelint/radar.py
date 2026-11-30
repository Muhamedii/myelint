"""Radar: things worth noticing that can be computed straight from the signals, with no model.

Each observation carries the signals it was computed from, so it can be opened and checked.
"""
import json
import re
from collections import Counter, defaultdict

from . import store as st

FIX = re.compile(r"(?i)\b(fix(es|ed)?|bug|hotfix|revert|regression|broken)\b")


def compute(cfg, store, graph) -> list:
    end = graph.as_of()
    t = lambda days: st.to_utc(st.epoch(end) - days * 86400)  # noqa: E731
    commits = store.rows("select n,ts,project,actor,actor_email,title,refs,mine from signals "
                         "where kind='commit' and ts>=? order by ts", (t(90),))
    for c in commits:
        c["refs"] = json.loads(c["refs"])
    out = []

    # 1. Changed under you: someone else edited a file you worked on, after your last touch.
    mine_last = {}
    for c in commits:
        if c["mine"]:
            for f in c["refs"].get("files") or []:
                mine_last[(c["project"], f)] = c["ts"]
    seen = set()
    for c in reversed(commits):
        if c["mine"] or c["ts"] < t(3):
            continue
        for f in c["refs"].get("files") or []:
            last = mine_last.get((c["project"], f))
            if last and last < c["ts"] and last >= t(60) and (c["project"], f) not in seen:
                seen.add((c["project"], f))
                out.append({"kind": "changed_under_you", "evidence": [c["n"]],
                            "text": f"{c['actor']} changed {f}, which you last touched on "
                                    f"{st.local_day(last)}: \"{c['title']}\"."})
    out = out[:3]

    by_mod = defaultdict(list)
    for c in commits:
        for m in c["refs"].get("modules") or []:
            if m != "(root)":
                by_mod[(c["project"], m)].append(c)

    # 2. Hotspots: a code area where a large share of recent changes were fixes.
    for (proj, mod), rows in by_mod.items():
        recent = [c for c in rows if c["ts"] >= t(30)]
        fixes = [c for c in recent if FIX.search(c["title"])]
        if len(fixes) >= 3 and len(fixes) / len(recent) >= 0.4:
            out.append({"kind": "hotspot", "evidence": [c["n"] for c in fixes[-4:]],
                        "text": f"{mod}: {len(fixes)} of the last {len(recent)} changes in 30 days were fixes."})

    # 3. Bus factor: one person carries a whole code area.
    for (proj, mod), rows in by_mod.items():
        if len(rows) < 8:
            continue
        who = Counter(c["actor"] for c in rows)
        name, n = who.most_common(1)[0]
        if n / len(rows) >= 0.8:
            is_me = any(c["mine"] for c in rows if c["actor"] == name)
            out.append({"kind": "single_owner", "evidence": [c["n"] for c in rows[-3:]],
                        "text": (f"Only you have worked on {mod}" if is_me else f"Only {name} has worked on {mod}")
                                + f" ({n} of {len(rows)} changes in 90 days)."})

    # 4. Pull requests left open.
    prs = store.rows("select n,ts,title,refs,project from signals where kind='pr' order by ts")
    latest = {}
    for p in prs:
        refs = json.loads(p["refs"])
        latest[(p["project"], refs.get("pr"))] = (refs.get("state"), p)
    for (proj, num), (state, p) in latest.items():
        age = (st.epoch(end) - st.epoch(p["ts"])) / 86400
        if state == "open" and age >= 5:
            out.append({"kind": "stale_pr", "evidence": [p["n"]],
                        "text": f"PR #{num} in {proj} has been open for {int(age)} days."})

    for i, o in enumerate(out[:8], 1):
        o["id"] = f"o{i}"
    return out[:8]


def heat(cfg, store, graph) -> list:
    """A 0-100 risk score per code area, from four things anyone can check:

      35%  share of recent changes that were fixes
      25%  how much it is changing (relative to the busiest area)
      20%  how much it depends on one person
      20%  open risks and questions the brain is tracking about it
    """
    end = graph.as_of()
    t = lambda days: st.to_utc(st.epoch(end) - days * 86400)  # noqa: E731
    by_mod = defaultdict(list)
    for c in store.rows("select n,ts,project,actor,title,refs,mine from signals where kind='commit' and ts>=?",
                        (t(90),)):
        refs = json.loads(c["refs"])
        for m in refs.get("modules") or []:
            if m != "(root)":
                by_mod[(c["project"], m)].append(c)
    open_items = store.rows("select nodes,kind from engrams where kind in ('risk','question') "
                            "and status in ('active','confirmed')")
    busiest = max((sum(1 for c in rows if c["ts"] >= t(30)) for rows in by_mod.values()), default=0) or 1
    out = []
    for (proj, mod), rows in by_mod.items():
        if len(rows) < 2:
            continue
        nid = f"module:{proj}/{mod}"
        recent = [c for c in rows if c["ts"] >= t(30)]
        fixes = [c for c in recent if FIX.search(c["title"])]
        who = Counter(c["actor"] for c in rows)
        name, top = who.most_common(1)[0]
        share = top / len(rows)
        opened = sum(1 for e in open_items if nid in json.loads(e["nodes"]))
        fix_ratio = len(fixes) / len(recent) if len(recent) >= 3 else 0.0
        solo = max(0.0, (share - 0.5) * 2) if len(rows) >= 5 else 0.0
        score = round(100 * (0.35 * fix_ratio + 0.25 * len(recent) / busiest + 0.2 * solo + 0.2 * min(1.0, opened / 3)))
        why = []
        if recent:
            why.append(f"{len(recent)} changes in 30 days" + (f", {len(fixes)} of them fixes" if fixes else ""))
        if solo >= 0.6:
            mine = any(c["mine"] for c in rows if c["actor"] == name)
            why.append(("only you work here" if mine else f"mostly {name}") + f" ({round(share * 100)}%)")
        if opened:
            why.append(f"{opened} open risk{'s' if opened != 1 else ''} or question{'s' if opened != 1 else ''}")
        out.append({"id": nid, "label": mod, "project": proj, "score": score, "changes_30": len(recent),
                    "fixes_30": len(fixes), "owner": name, "owner_share": round(share, 2), "open": opened,
                    "why": why or ["quiet"]})
    return sorted(out, key=lambda x: (-x["score"], x["label"]))
