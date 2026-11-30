"""The graph: nodes (people, modules, tickets, PRs, concepts, decisions) joined by synapses.

Synapses are Hebbian: every time two things show up together the link gets stronger,
and links that stop being used fade with a half-life. This layer is built from the
signals alone, with no AI, so the map exists even before the first sleep.
"""
import json
import re
from datetime import date, timedelta

from . import store as st


ITEMS = ("decision", "risk", "question", "promise", "prediction")  # engrams that sit on the map
BOTS = {"dependabot", "renovate", "renovate-bot", "github-actions", "greenkeeper", "snyk-bot", "mergify",
        "azure-pipelines", "gitlab-bot", "codecov"}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or "x"


class Graph:
    def __init__(self, store, cfg):
        self.s, self.cfg = store, cfg
        self.half = cfg["sleep"]["half_life_days"] * 86400
        me = cfg["me"]
        self.me_id = "person:" + slug(me["name"] or "me")
        known = {r["alias"] for r in self.s.rows("select alias from aliases where node=?", (self.me_id,))}
        new = {a.lower() for a in [me["name"], *me["emails"], *me["aliases"]] if a} - known
        if new:  # write only when there is something to write: the view must never hold a lock while a sleep runs
            self.s.db.executemany("insert or ignore into aliases(alias,node) values(?,?)", [(a, self.me_id) for a in new])
            self.s.db.commit()

    # --- primitives -----------------------------------------------------------
    def _bump(self, old_w, old_last, ts, amount):
        if ts <= old_last:
            return old_w + amount, old_last
        gap = st.epoch(ts) - st.epoch(old_last)
        return old_w * 0.5 ** (gap / self.half) + amount, ts

    def _act(self, ts, a, b, rel, amount):
        """The activity log: what was reinforced on which day. Strength at any date is derived from it."""
        if amount:
            self.s.db.execute(
                "insert into activity(day,a,b,rel,n) values(?,?,?,?,?) "
                "on conflict(day,a,b,rel) do update set n = n + excluded.n", (ts[:10], a, b, rel, amount))

    def node(self, nid, typ, label, project, ts, amount=1.0, summary=""):
        self._act(ts, nid, "", "", amount)
        row = self.s.db.execute("select weight,last_seen,first_seen from nodes where id=?", (nid,)).fetchone()
        if row is None:
            self.s.db.execute(
                "insert into nodes(id,type,label,summary,project,first_seen,last_seen,weight) values(?,?,?,?,?,?,?,?)",
                (nid, typ, label, summary, project, ts, ts, amount))
        else:
            w, last = self._bump(row["weight"], row["last_seen"], ts, amount)
            self.s.db.execute("update nodes set weight=?,last_seen=?,first_seen=? where id=?",
                              (w, last, min(row["first_seen"], ts), nid))
            if summary:
                self.s.db.execute("update nodes set summary=? where id=?", (summary, nid))
        return nid

    def edge(self, src, dst, rel, ts, evidence=None, amount=1.0):
        if not src or not dst or src == dst:
            return
        self._act(ts, src, dst, rel, amount)
        row = self.s.db.execute("select weight,last_seen,evidence from edges where src=? and dst=? and rel=?",
                                (src, dst, rel)).fetchone()
        if row is None:
            self.s.db.execute(
                "insert into edges(src,dst,rel,weight,first_seen,last_seen,evidence) values(?,?,?,?,?,?,?)",
                (src, dst, rel, amount, ts, ts, json.dumps([evidence] if evidence else [])))
        else:
            w, last = self._bump(row["weight"], row["last_seen"], ts, amount)
            ev = json.loads(row["evidence"])
            if evidence and evidence not in ev:
                ev = (ev + [evidence])[-6:]
            self.s.db.execute("update edges set weight=?,last_seen=?,evidence=? where src=? and dst=? and rel=?",
                              (w, last, json.dumps(ev), src, dst, rel))

    def person(self, name, email, ts, project):
        name, email = (name or "").strip(), (email or "").strip().lower()
        low = name.lower()
        if not (name or email) or "[bot]" in low or low.endswith(("-bot", " bot")) or low in BOTS \
                or email.endswith("[bot]@users.noreply.github.com"):
            return None
        nid = None
        for alias in (email, name.lower()):
            if alias:
                row = self.s.db.execute("select node from aliases where alias=?", (alias,)).fetchone()
                if row:
                    nid = row["node"]
                    break
        if nid is None:
            nid = "person:" + slug(name or email.split("@")[0])
        for alias in (email, name.lower()):
            if alias:
                self.s.db.execute("insert or ignore into aliases(alias,node) values(?,?)", (alias, nid))
        label = self.cfg["me"]["name"] if nid == self.me_id and self.cfg["me"]["name"] else (name or email.split("@")[0])
        return self.node(nid, "person", label, None, ts)

    def ticket(self, key, project, ts, summary=""):
        return self.node(f"ticket:{key}", "ticket", key, project, ts, summary=summary)

    # --- signals -> graph -----------------------------------------------------
    def wire(self) -> int:
        rows = self.s.rows("select * from signals where wired=0 order by ts")
        for r in rows:
            refs, ts, proj, n = json.loads(r["refs"]), r["ts"], r["project"], r["n"]
            who = self.person(r["actor"], r["actor_email"], ts, proj)
            tickets = [self.ticket(k, proj, ts) for k in refs.get("tickets") or []]
            if r["kind"] in ("commit", "merge"):
                repo = self.node(f"repo:{proj}", "repo", proj, proj, ts)
                mods = []
                for m in refs.get("modules") or []:
                    mid = self.node(f"module:{proj}/{m}", "module", m, proj, ts)
                    self.edge(mid, repo, "part_of", ts, amount=0.2)
                    self.edge(who, mid, "works_on", ts, n)
                    mods.append(mid)
                for t in tickets:
                    self.edge(who, t, "works_on", ts, n)
                    for mid in mods[:6]:
                        self.edge(t, mid, "touches", ts, n)
                if 2 <= len(mods) <= 4:
                    for i, a in enumerate(mods):
                        for b in mods[i + 1:]:
                            self.edge(a, b, "changes_with", ts, n)
            elif r["kind"] == "pr":
                pr = self.node(f"pr:{proj}#{refs.get('pr')}", "pr", f"PR #{refs.get('pr')}", proj, ts,
                               summary=r["title"])
                self.edge(who, pr, "opened", ts, n)
                for name in refs.get("reviewers") or []:
                    rv = self.person(name, "", ts, proj)
                    self.edge(rv, pr, "reviewed", ts, n)
                    self.edge(rv, who, "reviews", ts, n)
                for t in tickets:
                    self.edge(pr, t, "resolves", ts, n)
            elif r["kind"] == "ticket":
                for t in tickets:
                    self.node(t, "ticket", t.split(":", 1)[1], proj, ts, amount=0, summary=r["title"])
                    self.edge(self.person(refs.get("assignee"), "", ts, proj), t, "owns", ts, n)
                    self.edge(self.person(refs.get("reporter"), "", ts, proj), t, "reported", ts, n, amount=0.5)
                    for name in refs.get("commenters") or []:
                        self.edge(self.person(name, "", ts, proj), t, "discussed", ts, n, amount=0.5)
                    if refs.get("parent"):
                        self.edge(t, self.ticket(refs["parent"], proj, ts), "child_of", ts, n)
            else:  # screen / meeting / note: you saw, discussed or wrote about these tickets
                me = self.node(self.me_id, "person", self.cfg["me"]["name"] or "Me", None, ts)
                rel = {"meeting": "discussed", "note": "noted"}.get(r["kind"], "saw")
                for t in tickets:
                    self.edge(me, t, rel, ts, n, amount=1.0 if r["kind"] == "note" else 0.5)
            self.s.db.execute("update signals set wired=1 where n=?", (n,))
        self.s.db.commit()
        return len(rows)

    # --- reading --------------------------------------------------------------
    def as_of(self) -> str:
        row = self.s.one("select max(ts) t from signals")
        return (row and row["t"]) or st.now()

    def _backfill_activity(self):
        """A brain built before the activity log existed: seed the log from the current weights."""
        if self.s.one("select 1 x from activity limit 1") or not self.s.one("select 1 x from nodes limit 1"):
            return
        for r in self.s.rows("select id,last_seen,weight from nodes"):
            self._act(r["last_seen"], r["id"], "", "", r["weight"])
        for r in self.s.rows("select src,dst,rel,last_seen,weight from edges"):
            self._act(r["last_seen"], r["src"], r["dst"], r["rel"], r["weight"])
        self.s.db.commit()

    def timeline(self):
        """Signals per day, first day to last: what the time slider in the view runs along."""
        rows = self.s.rows("select substr(ts,1,10) d, count(*) c from signals group by d order by d")
        if not rows:
            return []
        counts = {r["d"]: r["c"] for r in rows}
        learned = {r["d"]: r["c"] for r in self.s.rows(
            "select substr(ts,1,10) d, count(*) c from engrams where status!='rejected' group by d")}
        first, last = date.fromisoformat(rows[0]["d"]), date.fromisoformat(rows[-1]["d"])
        days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
        return [{"day": d, "n": counts.get(d, 0), "learned": learned.get(d, 0)} for d in days]

    def snapshot(self, span="week", project=None, limit=260, at=None):
        """The graph as it stood at the end of a day (default: the latest day with activity).

        Strength is the sum of every reinforcement up to that day, each halved per half-life of age,
        so links that keep being used are strong and unused ones fade. Decisions, risks, questions,
        promises and predictions are drawn from the engrams: an item is on the map from the day it
        was learned until the day it was settled or replaced.
        """
        self._backfill_activity()
        end = self.as_of()
        day = min(at, end[:10]) if at else end[:10]
        d0 = date.fromisoformat(day).toordinal()
        half = self.cfg["sleep"]["half_life_days"]
        back = {"day": 0, "week": 6, "month": 29}.get(span)
        cutoff = (date.fromordinal(d0 - back)).isoformat() if back is not None else "0000-00-00"
        ordinal = {}
        node_w, node_last, edge_w, edge_last = {}, {}, {}, {}
        for r in self.s.rows("select day,a,b,rel,n from activity where day<=?", (day,)):
            o = ordinal.get(r["day"])
            if o is None:
                o = ordinal[r["day"]] = date.fromisoformat(r["day"]).toordinal()
            w = r["n"] * 0.5 ** ((d0 - o) / half)
            if r["b"] == "":
                node_w[r["a"]] = node_w.get(r["a"], 0.0) + w
                if r["day"] > node_last.get(r["a"], ""):
                    node_last[r["a"]] = r["day"]
            elif r["rel"] != "about":
                k = (r["a"], r["b"], r["rel"])
                edge_w[k] = edge_w.get(k, 0.0) + w
                if r["day"] > edge_last.get(k, ""):
                    edge_last[k] = r["day"]
        nodes = {}
        for r in self.s.rows("select * from nodes"):
            if r["type"] in ITEMS or r["id"] not in node_last or node_last[r["id"]] < cutoff:
                continue
            if project and r["project"] not in (None, project):
                continue
            r["strength"] = round(node_w[r["id"]], 3)
            r["last_seen"] = node_last[r["id"]] + "T00:00:00Z"
            r["hot"] = node_last[r["id"]] == day
            r["me"] = r["id"] == self.me_id
            del r["weight"]
            nodes[r["id"]] = r
        keep = sorted(nodes.values(), key=lambda x: (x["me"], x["hot"], x["strength"]), reverse=True)[:limit]
        ids = {x["id"] for x in keep}
        links = [{"source": a, "target": b, "rel": rel, "strength": round(w, 3), "hot": edge_last[(a, b, rel)] == day}
                 for (a, b, rel), w in edge_w.items() if a in ids and b in ids]
        linked = {l["source"] for l in links} | {l["target"] for l in links}
        out = [n for n in keep if n["id"] in linked or n["me"]]
        ids = {n["id"] for n in out}
        for e in self.s.rows("select * from engrams where status!='rejected' and kind in (%s)"
                             % ",".join("?" * len(ITEMS)), ITEMS):
            born = e["ts"][:10]
            if born > day or (project and e["project"] not in (None, project)):
                continue
            closed = (e["closed_at"] or "")[:10]
            still_open = e["status"] in ("active", "confirmed") or (closed and closed > day)
            if not still_open:
                continue
            if e["kind"] == "decision" or span == "day":
                if born < cutoff:
                    continue  # decisions follow the window; open items stay visible until settled
            own = f"{e['kind']}:{e['id']}"
            about = [n for n in json.loads(e["nodes"]) if n != own and n in ids]
            if not about:
                continue
            age = d0 - date.fromisoformat(born).toordinal()
            out.append({"id": own, "type": e["kind"], "label": e["title"], "summary": e["text"],
                        "project": e["project"], "first_seen": e["ts"], "last_seen": e["ts"],
                        "strength": round(1 + 3 * 0.5 ** (age / half), 3), "hot": born == day, "me": False})
            links += [{"source": own, "target": n, "rel": "about", "strength": 1.0, "hot": born == day} for n in about]
        return {"as_of": end, "day": day, "live": day == end[:10], "nodes": out, "links": links}
