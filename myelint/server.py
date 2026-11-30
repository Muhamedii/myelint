"""Cortex: the local view. Serves one page and a small JSON API on 127.0.0.1 only."""
import json
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import NAME, VERSION, config, engine, forecast, outcomes, radar, sleep, standup
from . import store as st
from .graph import ITEMS, Graph

WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript"}


def state(cfg, store, span, project, at=None):
    g = Graph(store, cfg)
    snap = g.snapshot(span, project or None, at=at)
    row = store.one("select data from pulses order by day desc limit 1")
    pulse = json.loads(row["data"]) if row else None
    evidence = {}
    if pulse:
        wanted = {i for key in ("decisions", "plan", "predictions") for item in pulse.get(key, [])
                  for i in item["evidence"] if isinstance(i, int)}
        for o in pulse.get("radar", []):
            evidence[o["id"]] = {"id": o["id"], "kind": "radar", "text": o["text"]}
        for e in store.rows(f"select id,kind,text from engrams where id in ({','.join('?' * len(wanted))})",
                            tuple(wanted)) if wanted else []:
            evidence[e["id"]] = e
    marks = store.get("marks", {"right": 0, "wrong": 0})
    total = marks["right"] + marks["wrong"]
    return {
        "name": NAME, "version": VERSION, "span": span, "as_of": snap["as_of"], "day": snap["day"],
        "live": snap["live"], "timeline": g.timeline(),
        "graph": {"nodes": snap["nodes"], "links": snap["links"]},
        "heat": {a["id"]: a["score"] for a in radar.heat(cfg, store, g)},
        "pulse": pulse, "evidence": evidence,
        "instincts": store.rows("select * from instincts where status='active' order by confidence desc limit 8"),
        "projects": [p["name"] for p in cfg["projects"]],
        "stats": {"signals": store.one("select count(*) c from signals")["c"],
                  "engrams": store.one("select count(*) c from engrams where status!='rejected'")["c"],
                  "nodes": store.one("select count(*) c from nodes")["c"],
                  "accuracy": round(100 * marks["right"] / total) if total else None, "marked": total,
                  "predictions": sleep.scorecard(store), "redactions": store.get("redactions", 0)},
        "open_predictions": store.rows("select id,text,due,confidence,basis from engrams where kind='prediction' "
                                       "and status in ('active','confirmed') order by due limit 6"),
        "paused": cfg["paused"], "engine": engine.available(cfg), "tour": not store.get("toured"),
        "reading": {"busy": config.busy(), "queued": store.one("select count(*) c from signals where slept=0")["c"],
                    "history_left": store.get("history_left", 0), "back_to": store.get("history_back_to", "")},
    }


def day_detail(store, day, project=None):
    """What happened on one day: the signals, what was learned from them, and what was settled."""
    proj = " and project=?" if project else ""
    args = (day,) + ((project,) if project else ())
    return {
        "day": day,
        "signals": store.rows("select n,kind,actor,title,url,mine from signals where substr(ts,1,10)=?" + proj +
                              " order by ts limit 60", args),
        "learned": store.rows("select id,kind,text,status from engrams where status!='rejected' and substr(ts,1,10)=?"
                              + proj + " order by id", args),
        "settled": store.rows("select id,kind,text,outcome,note from engrams where closed_at is not null "
                              "and substr(closed_at,1,10)=?" + proj + " order by id", args),
    }


def areas(cfg, store):
    return radar.heat(cfg, store, Graph(store, cfg))


def decisions(cfg, store, project=None):
    """Every decision, risk, question, promise and prediction, newest first, with where it stands."""
    rows = store.rows("select id,kind,title,text,project,ts,status,outcome,note,due,closed_at,nodes from engrams "
                      "where status!='rejected' and kind in (%s) order by ts desc limit 200" % ",".join("?" * len(ITEMS)),
                      ITEMS)
    out = []
    after = outcomes.by_id(outcomes.build(cfg, store, Graph(store, cfg), project))
    for r in rows:
        if project and r["project"] not in (None, project):
            continue
        if r["kind"] == "decision" and r["id"] in after:
            o = after[r["id"]]
            r["after"] = {"verdict": o["verdict"], "mark": o["mark"], "line": o["line"], "where": o["where"]}
        own = f"{r['kind']}:{r['id']}"
        r["anchor"] = next((n for n in json.loads(r.pop("nodes")) if n != own), None)
        r["state"] = {"active": "open", "confirmed": "open", "resolved": "settled", "superseded": "replaced"}.get(r["status"], r["status"])
        if r["kind"] == "decision" and r["state"] == "open":
            r["state"] = "in force"
        out.append(r)
    return out


def node_detail(cfg, store, nid):
    node = store.one("select * from nodes where id=?", (nid,))
    if not node and ":" in nid and nid.split(":")[0] in ITEMS and nid.split(":")[1].isdigit():
        e = store.one("select * from engrams where id=? and kind=?", (int(nid.split(":")[1]), nid.split(":")[0]))
        if e:  # settled or replaced: no longer on the live map, still part of the record
            node = {"id": nid, "type": e["kind"], "label": e["title"], "summary": e["text"], "project": e["project"],
                    "first_seen": e["ts"], "last_seen": e["closed_at"] or e["ts"], "weight": 0}
    if not node:
        return None
    engrams = [e for e in store.rows("select * from engrams where status!='rejected' and nodes like ? "
                                     "order by ts desc limit 30", (f'%"{nid}"%',))]
    edges = store.rows("select * from edges where src=? or dst=? order by weight desc limit 40", (nid, nid))
    labels = {r["id"]: r["label"] for r in store.rows("select id,label from nodes")}
    ev = []
    for e in engrams:
        ev += json.loads(e["evidence"])
    for e in edges:
        ev += json.loads(e["evidence"])
    ev = sorted(set(ev), reverse=True)[:60]
    signals = store.rows(f"select n,ts,kind,source,actor,title,url from signals where n in ({','.join('?' * len(ev))}) "
                         "order by ts desc limit 12", tuple(ev)) if ev else []
    return {"node": node, "engrams": engrams, "signals": signals,
            "neighbors": [{"id": e["dst"] if e["src"] == nid else e["src"], "rel": e["rel"],
                           "out": e["src"] == nid,
                           "label": labels.get(e["dst"] if e["src"] == nid else e["src"], "?")} for e in edges[:14]]}


def feedback(store, kind, ident, verdict):
    right = verdict == "confirmed"
    if kind == "engram":
        store.db.execute("update engrams set status=? where id=?", (verdict, ident))
        if not right:  # a rejected decision / risk / question leaves the map
            for k in ("decision", "risk", "question", "promise", "prediction"):
                store.db.execute("delete from edges where src=? or dst=?", (f"{k}:{ident}",) * 2)
                store.db.execute("delete from nodes where id=?", (f"{k}:{ident}",))
    else:
        if right:
            store.db.execute("update instincts set confidence=min(1.0, confidence+0.1), updated=? where id=?",
                             (st.now(), ident))
        else:
            store.db.execute("update instincts set status='rejected', updated=? where id=?", (st.now(), ident))
    marks = store.get("marks", {"right": 0, "wrong": 0})
    marks["right" if right else "wrong"] += 1
    store.set("marks", marks)


class Handler(BaseHTTPRequestHandler):
    server_version = "Myelint"
    last_hit = time.time()

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _local(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        Handler.last_hit = time.time()
        if not self._local():
            return self._send(403, {"error": "local only"})
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        if url.path.startswith("/api/"):
            cfg, store = config.load(), st.Store()
            try:
                if url.path == "/api/state":
                    span = q.get("span") if q.get("span") in ("day", "week", "month", "all") else "week"
                    at = q.get("at") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", q.get("at") or "") else None
                    return self._send(200, state(cfg, store, span, q.get("project"), at))
                if url.path == "/api/day" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", q.get("d") or ""):
                    return self._send(200, day_detail(store, q["d"], q.get("project") or None))
                if url.path == "/api/forecast":
                    return self._send(200, forecast.build(cfg, store, Graph(store, cfg), q.get("project") or None))
                if url.path == "/api/areas":
                    return self._send(200, areas(cfg, store))
                if url.path == "/api/decisions":
                    return self._send(200, decisions(cfg, store, q.get("project") or None))
                if url.path == "/api/outcomes":
                    res = outcomes.build(cfg, store, Graph(store, cfg), q.get("project") or None)
                    res["trust"] = outcomes.trust(res)
                    return self._send(200, res)
                if url.path == "/api/standup":
                    return self._send(200, {"text": standup.build(cfg, store)})
                if url.path == "/api/node":
                    detail = node_detail(cfg, store, q.get("id", ""))
                    return self._send(200 if detail else 404, detail or {"error": "unknown node"})
            finally:
                store.close()
            return self._send(404, {"error": "not found"})
        rel = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
        target = (WEB / rel).resolve()
        if WEB.resolve() not in target.parents or not target.is_file():
            return self._send(404, b"not found", "text/plain")
        self._send(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))

    def do_POST(self):
        # the custom header blocks cross-site form posts; Host check blocks DNS rebinding
        Handler.last_hit = time.time()
        if not self._local() or self.headers.get("X-Myelint") != "1":
            return self._send(403, {"error": "local only"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._send(400, {"error": "bad json"})
        cfg, store = config.load(), st.Store()
        try:
            if self.path == "/api/feedback":
                if body.get("kind") not in ("engram", "instinct") or body.get("verdict") not in ("confirmed", "rejected"):
                    return self._send(400, {"error": "bad feedback"})
                feedback(store, body["kind"], int(body.get("id", 0)), body["verdict"])
                return self._send(200, {"ok": True})
            if self.path == "/api/recall":
                return self._send(200, sleep.recall(cfg, store, str(body.get("q", ""))[:500]))
            if self.path == "/api/toured":
                store.set("toured", st.now())
                return self._send(200, {"ok": True})
            if self.path == "/api/pause":
                cfg["paused"] = bool(body.get("paused"))
                config.save(cfg)
                return self._send(200, {"paused": cfg["paused"]})
        finally:
            store.close()
        self._send(404, {"error": "not found"})


def serve(port, block=True):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if block:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        return httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
