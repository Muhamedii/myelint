"""Standup notes from what you actually did. No model involved: it is read straight off your signals."""
import json
from collections import OrderedDict
from datetime import datetime

from . import store as st


def _lines(signals):
    """One line per ticket (or code area when there is no ticket)."""
    groups = OrderedDict()
    for s in signals:
        refs = json.loads(s["refs"])
        if s["kind"] in ("screen", "meeting", "note", "inspection"):
            continue
        keys = refs.get("tickets") or [(refs.get("modules") or [s["project"]])[0]]
        g = groups.setdefault(keys[0], {"titles": [], "commits": 0, "prs": []})
        title = s["title"]
        for k in refs.get("tickets") or []:
            title = title.replace(k, "").strip(" :-")
        if s["kind"] == "pr":
            g["prs"].append(f"PR #{refs.get('pr')} {refs.get('state', '')}".strip())
        else:
            g["commits"] += 1
        if title and title not in g["titles"] and s["kind"] != "merge":
            g["titles"].append(title)
    out = []
    for key, g in groups.items():
        what = "; ".join(g["titles"][:2]) + (f" (+{len(g['titles']) - 2} more)" if len(g["titles"]) > 2 else "")
        extra = ", ".join(filter(None, [f"{g['commits']} commits" if g["commits"] > 1 else "", *g["prs"][:2]]))
        out.append(f"- {key}: {what}" + (f" ({extra})" if extra else ""))
    return out


def build(cfg, store, now=None) -> str:
    today = (now or datetime.now()).strftime("%Y-%m-%d")
    since = st.to_utc(st.epoch(st.now()) - 10 * 86400)
    mine = store.rows("select * from signals where mine=1 and ts>=? order by ts", (since,))
    by_day = OrderedDict()
    for s in mine:
        by_day.setdefault(st.local_day(s["ts"]), []).append(s)
    earlier = [d for d in by_day if d < today]
    out = []
    if earlier:
        last = earlier[-1]
        label = datetime.strptime(last, "%Y-%m-%d").strftime("%a %d %b")
        out += [f"Last worked ({label})"] + (_lines(by_day[last]) or ["- (meetings and messages only)"])
    else:
        out += ["Last worked", "- nothing of yours in the last 10 days"]
    row = store.one("select data from pulses order by day desc limit 1")
    pulse = json.loads(row["data"]) if row else {}
    nxt = _lines(by_day.get(today, []))
    nxt = [l.replace("- ", "- (started) ", 1) for l in nxt]
    nxt += [f"- {p['text']}" for p in pulse.get("plan", [])]
    out += ["", "Today"] + (nxt or ["- (nothing planned yet)"])
    blockers = [f"- {d['question']}" for d in pulse.get("decisions", []) if d.get("urgency") == "high"]
    blockers += [f"- Promised{' by ' + p['due'] if p.get('due') else ''}: {p['text']}"
                 for p in pulse.get("promises", []) if p.get("overdue")]
    out += ["", "Blockers"] + (blockers or ["- none"])
    return "\n".join(out)
