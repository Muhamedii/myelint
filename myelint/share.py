"""The shared brain: what a team knows in common, kept as one plain file in the repo.

There is no server. Each teammate still has a private brain; the part worth sharing is written
to `.myelint/shared.jsonl` inside the repo, one line per piece of knowledge, and travels with
git like any other file: commit it, review it in a pull request, pull it.

Four rules:

0. One brain may think for many: a teammate without Claude Code still takes in everything, and
   adds the decisions and facts it finds, but opens no risks or questions for the team.
1. Only knowledge that rests entirely on things the whole team can see (commits, pull requests,
   tickets) is shared. Anything touched by your notes or your screen stays on your machine, and
   so do your pulse, promises and predictions.
2. Evidence or it is dropped, for teammates as for the model: a shared line is taken in only if
   this brain has seen at least one of the commits, pull requests or tickets it cites.
3. Nothing is committed or pushed for you. Myelint writes the file; git is yours.
"""
import hashlib
import json
import re
from pathlib import Path

from . import engine
from . import store as st

FOLDER, FILE = ".myelint", "shared.jsonl"
KINDS = ("fact", "decision", "risk", "question")
TEAM_SOURCES = ("git", "github", "jira", "azure_devops")
README = """# Shared brain

`shared.jsonl` is written by [Myelint](../README.md). One line is one thing the team knows: a
fact, decision, risk or open question, with the commits, pull requests and tickets it rests on.

- Commit it and review it like any other file. Nothing here is committed for you.
- Edit or delete a line if it is wrong. The next export keeps your change.
- It holds only what was learned from shared sources. Nobody's notes, screen or daily summary.
- Merge conflicts are avoided with a union merge; duplicate lines are folded on the next run.
"""


def path_for(proj) -> Path:
    return Path(proj["repo"]) / FOLDER / FILE


def key(kind, text) -> str:
    """The same sentence gets the same id on every machine."""
    words = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    return hashlib.sha1(f"{kind}|{words}".encode()).hexdigest()[:12]


def _same(a, b, threshold=0.8) -> bool:
    wa, wb = set(re.findall(r"[a-z0-9]+", a.lower())), set(re.findall(r"[a-z0-9]+", b.lower()))
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= threshold


def twin(kind, text, refs, others):
    """The same knowledge in other words: same kind, and either nearly the same sentence, or a
    looser match that rests on the same commit, pull request or ticket. `others` yields
    (kind, text, refs, thing)."""
    refs = set(refs)
    for k, t, r, thing in others:
        if k == kind and (_same(text, t) or (refs & set(r) and _same(text, t, 0.35))):
            return thing
    return None


# ---- evidence that means the same thing on every machine ----

def portable(sig):
    """A local signal as a reference any teammate can resolve, or None. Second value: is it private?"""
    if sig is None:
        return None, False
    refs = json.loads(sig["refs"])
    if sig["source"] not in TEAM_SOURCES:
        return None, sig["kind"] != "inspection"   # a code check is local but not private; notes and screen are
    if sig["kind"] in ("commit", "merge") and refs.get("sha"):
        return f"c:{refs['sha']}", False
    if sig["kind"] == "pr" and refs.get("pr"):
        return f"pr:{refs['pr']}", False
    if sig["kind"] == "ticket" and refs.get("tickets"):
        return f"t:{refs['tickets'][0]}", False
    return None, False


def resolve(store, proj, ref):
    """A shared reference as a signal in this brain, or None if this brain has not seen it."""
    what, _, value = ref.partition(":")
    name = proj["name"]
    if what == "c" and re.fullmatch(r"[0-9a-f]{7,40}", value):
        row = store.one("select n from signals where uid like ? limit 1", (f"git:{name}:{value}%",))
        return row["n"] if row else None
    rows = []
    if what == "pr" and value.isdigit():
        rows = [r for r in store.rows("select n,refs from signals where kind='pr' and project=? order by ts desc", (name,))
                if str(json.loads(r["refs"]).get("pr")) == value]
    elif what == "t":
        rows = [r for r in store.rows("select n,refs from signals where kind='ticket' and project=? order by ts desc", (name,))
                if (json.loads(r["refs"]).get("tickets") or [None])[0] == value]
    return rows[0]["n"] if rows else None


def _node_out(nid, name):
    if re.fullmatch(r"(fact|decision|risk|question|promise|prediction):\d+", nid):
        return None                                 # the engram's own node: a local number
    return nid.replace(f":{name}/", ":~/", 1).replace(f"repo:{name}", "repo:~")


def _node_in(nid, name):
    return nid.replace(":~/", f":{name}/", 1).replace("repo:~", f"repo:{name}")


# ---- the file ----

def read(path) -> dict:
    """id -> record. Lines doubled by a git union merge are folded: lists are joined, the newest status wins."""
    out = {}
    if not Path(path).is_file():
        return out
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("kind") not in KINDS or len(str(rec.get("text") or "")) < 8:
            continue
        rec["id"] = key(rec["kind"], rec["text"])   # never trust an id in the file: it is derived
        for f in ("evidence", "nodes", "confirmed_by", "rejected_by"):
            rec[f] = sorted({str(x) for x in rec.get(f) or [] if isinstance(x, (str, int))})
        old = out.get(rec["id"])
        if old:
            newer, other = (rec, old) if str(rec.get("updated", "")) >= str(old.get("updated", "")) else (old, rec)
            for f in ("evidence", "nodes", "confirmed_by", "rejected_by"):
                newer[f] = sorted(set(newer[f]) | set(other[f]))
            rec = newer
        out[rec["id"]] = rec
    return out


def write(path, records) -> bool:
    text = "".join(json.dumps(records[k], sort_keys=True, ensure_ascii=False) + "\n" for k in sorted(records))
    path = Path(path)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    for name, body in (("README.md", README), (".gitattributes", f"{FILE} merge=union\n")):
        if not (path.parent / name).exists():
            (path.parent / name).write_text(body, encoding="utf-8")
    return True


# ---- out: what this brain knows that the team can check ----

def export(cfg, store, proj) -> int:
    me, name = cfg["me"]["name"] or "someone", proj["name"]
    path = path_for(proj)
    records = read(path)                             # keep every teammate's line, imported here or not
    mine = store.rows("select * from engrams where project=? and kind in (%s) order by id" % ",".join("?" * len(KINDS)),
                      (name, *KINDS))
    by_local = {e["id"]: key(e["kind"], e["text"]) for e in mine}
    thinks = engine.available(cfg)
    added = 0
    for e in mine:
        k = by_local[e["id"]]
        if e["status"] == "rejected":
            if k in records and me not in records[k]["rejected_by"]:
                records[k]["rejected_by"] = sorted(set(records[k]["rejected_by"]) | {me})
                records[k]["confirmed_by"] = [x for x in records[k]["confirmed_by"] if x != me]
                records[k]["updated"] = st.now()
            continue
        sigs = [store.one("select * from signals where n=?", (n,)) for n in json.loads(e["evidence"])]
        refs = [portable(s) for s in sigs]
        if any(private for _, private in refs):
            continue                                 # touched by a note or the screen: it stays here
        evidence = sorted({r for r, _ in refs if r})
        if not evidence:
            continue
        if k not in records:
            same = twin(e["kind"], e["text"], evidence, ((r["kind"], r["text"], r["evidence"], r) for r in records.values()))
            if same:                                 # the team already has this in other words: add to that line
                k = by_local[e["id"]] = same["id"]
        if k not in records and e["kind"] in ("risk", "question") and not thinks:
            continue                                 # a brain without reasoning cannot tell when a risk or question is settled,
                                                     # so it does not open new ones for the team (it can still settle them)
        status = e["status"] if e["status"] in ("resolved", "superseded") else "active"
        new = {"id": k, "kind": e["kind"], "title": e["title"], "text": e["text"], "ts": e["ts"],
               "status": status, "note": "", "evidence": evidence,
               "nodes": sorted({n for n in (_node_out(x, name) for x in json.loads(e["nodes"])) if n}),
               "by": e["origin"] or me, "confirmed_by": [], "rejected_by": []}
        if status == "resolved":
            new["note"] = (e["note"] or e["outcome"] or "")[:300]
        if status == "superseded":
            m = re.search(r"Replaced by e(\d+)(?::\s*(.*))?", e["note"] or "", re.S)
            if m and int(m.group(1)) in by_local:
                new["replaced_by"], new["note"] = by_local[int(m.group(1))], (m.group(2) or "")[:300]
        old = records.get(k)
        if old:
            new.update(id=k, title=old.get("title") or new["title"], text=old["text"], ts=old.get("ts") or new["ts"])
            new["by"] = old.get("by") or new["by"]
            new["evidence"] = sorted(set(old["evidence"]) | set(new["evidence"]))
            new["nodes"] = sorted(set(old["nodes"]) | set(new["nodes"]))
            new["confirmed_by"], new["rejected_by"] = old["confirmed_by"], [x for x in old["rejected_by"] if x != me]
            if old.get("status") in ("resolved", "superseded") and status == "active":   # never reopen for the team
                new.update(status=old["status"], note=old.get("note", ""))
                if old.get("replaced_by"):
                    new["replaced_by"] = old["replaced_by"]
        else:
            added += 1
        if e["status"] == "confirmed":
            new["confirmed_by"] = sorted(set(new["confirmed_by"]) | {me})
        same = old and all(old.get(f) == new.get(f) for f in new if f != "updated")
        new["updated"] = old["updated"] if same and old.get("updated") else st.now()
        records[k] = new
    write(path, records)
    return added


# ---- in: what teammates know, if this brain can check it ----

def take_in(cfg, store, graph, proj) -> dict:
    me, name = cfg["me"]["name"] or "someone", proj["name"]
    records = read(path_for(proj))
    local, mine_all = {}, []
    for e in store.rows("select id,kind,text,status,evidence from engrams where project=? and status!='rejected'", (name,)):
        refs = {r for r, _ in (portable(store.one("select * from signals where n=?", (n,))) for n in json.loads(e["evidence"])) if r}
        local.setdefault(key(e["kind"], e["text"]), e)
        mine_all.append((e["kind"], e["text"], refs, e))
    gone = {key(e["kind"], e["text"]) for e in store.rows("select kind,text from engrams where project=? and status='rejected'", (name,))}
    known_nodes = {r["id"] for r in store.rows("select id from nodes")}
    res = {"new": 0, "settled": 0, "waiting": 0}
    for k, rec in records.items():
        mine = local.get(k) or twin(rec["kind"], rec["text"], rec["evidence"], mine_all)
        if not mine:
            if me in rec["rejected_by"] or k in gone:
                continue                             # you said it is wrong; it does not come back
            ev = [n for n in (resolve(store, proj, r) for r in rec["evidence"]) if n]
            if not ev:
                res["waiting"] += 1                  # none of its evidence is here yet (pull, then it arrives)
                continue
            ts = str(rec.get("ts") or st.now())[:20]
            nodes = [n for n in (_node_in(x, name) for x in rec["nodes"]) if n in known_nodes][:8]
            eid = store.add_engram(rec["kind"], str(rec.get("title") or rec["text"])[:80], rec["text"][:600], 0.7,
                                   name, ts, nodes, ev[:12])
            store.db.execute("update engrams set origin=? where id=?", (str(rec.get("by") or "a teammate")[:80], eid))
            if rec["kind"] != "fact":
                own = graph.node(f"{rec['kind']}:{eid}", rec["kind"], str(rec.get("title") or rec["text"])[:80], name, ts,
                                 amount=2.0, summary=rec["text"][:600])
                store.db.execute("update engrams set nodes=? where id=?", (json.dumps(nodes + [own]), eid))
                for nid in nodes:
                    graph.edge(own, nid, "about", ts, ev[0])
            mine = {"id": eid, "kind": rec["kind"], "text": rec["text"], "status": "active"}
            local[k] = mine
            mine_all.append((rec["kind"], rec["text"], set(rec["evidence"]), mine))
            res["new"] += 1
        if rec.get("status") in ("resolved", "superseded") and mine["status"] in ("active", "confirmed"):
            note = str(rec.get("note") or "")[:300]
            if rec["status"] == "superseded":
                new = local.get(rec.get("replaced_by") or "")
                note = (f"Replaced by e{new['id']}: " if new else "Replaced. ") + (note or (new or {}).get("text", ""))[:220]
            store.db.execute("update engrams set status=?, note=?, closed_at=?, outcome=coalesce(outcome, ?) where id=?",
                             (rec["status"], note, str(rec.get("updated") or st.now()), 
                              "settled by the team" if rec["status"] == "resolved" else None, mine["id"]))
            store.db.execute("delete from nodes where id=?", (f"{mine['kind']}:{mine['id']}",))
            mine["status"] = rec["status"]
            res["settled"] += 1
    store.db.commit()
    return res


def sync(cfg, store, graph, log=print) -> None:
    """Take in what teammates wrote, then write out what this brain can add. Called around every sleep."""
    for proj in cfg["projects"]:
        if not proj.get("share"):
            continue
        got = take_in(cfg, store, graph, proj)
        added = export(cfg, store, proj)
        if got["new"] or got["settled"] or added or got["waiting"]:
            log(f"  shared brain, {proj['name']}: {got['new']} taken in, {got['settled']} settled by the team, "
                f"{added} added to {FOLDER}/{FILE}" + (f", {got['waiting']} waiting for commits you do not have yet" if got["waiting"] else ""))
