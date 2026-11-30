"""One SQLite file holds the whole brain."""
import json
import sqlite3
from datetime import datetime, timezone

from . import config, redact

SCHEMA = """
create table if not exists signals(
  n integer primary key autoincrement, uid text unique, source text, kind text, ts text,
  project text, actor text, actor_email text, title text, body text, url text,
  refs text default '{}', mine integer default 0, wired integer default 0, slept integer default 0);
create index if not exists signals_ts on signals(ts);
create table if not exists nodes(
  id text primary key, type text, label text, summary text default '', project text,
  first_seen text, last_seen text, weight real default 0);
create table if not exists edges(
  src text, dst text, rel text, weight real default 0, first_seen text, last_seen text,
  evidence text default '[]', primary key(src, dst, rel));
create table if not exists aliases(alias text primary key, node text);
create table if not exists engrams(
  id integer primary key autoincrement, kind text, title text, text text, confidence real,
  project text, ts text, nodes text default '[]', evidence text default '[]',
  status text default 'active');
create table if not exists instincts(
  id integer primary key autoincrement, text text, confidence real, seen integer default 1,
  project text, evidence text default '[]', status text default 'active',
  created text, updated text);
create table if not exists pulses(day text primary key, data text, created text);
create table if not exists meta(k text primary key, v text);
create table if not exists activity(
  day text, a text, b text default '', rel text default '', n real default 0,
  primary key(day, a, b, rel));
create virtual table if not exists signals_fts using fts5(title, body);
create virtual table if not exists engrams_fts using fts5(title, text);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_utc(value) -> str:
    """Normalise any ISO-ish timestamp to 2026-01-31T12:00:00Z."""
    if not value:
        return now()
    if isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, timezone.utc)
    else:
        s = str(value).strip().replace("Z", "+00:00")
        if len(s) > 5 and s[-5] in "+-" and s[-3] != ":":  # +0100 -> +01:00
            s = s[:-2] + ":" + s[-2:]
        if "." in s:  # trim fractional seconds to 6 digits for older Pythons
            head, _, tail = s.partition(".")
            frac = "".join(c for c in tail if c.isdigit())
            rest = tail[len(frac):]
            s = f"{head}.{frac[:6]}{rest}"
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return now()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(ts: str) -> float:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def local_day(ts: str) -> str:
    return datetime.fromtimestamp(epoch(ts)).strftime("%Y-%m-%d")


class Store:
    def __init__(self, path=None):
        self.path = str(path or config.home() / "brain.db")
        self.db = sqlite3.connect(self.path, timeout=30)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("pragma journal_mode=wal")
        except sqlite3.OperationalError:
            pass  # e.g. a read-only or network file system: the default journal still works
        self.db.executescript(SCHEMA)
        for col in ("due text", "outcome text", "note text", "basis text", "closed_at text", "origin text"):
            try:  # columns added after 0.2; harmless if they are already there
                self.db.execute(f"alter table engrams add column {col}")
            except sqlite3.OperationalError:
                pass

    def close(self):
        self.db.commit()
        self.db.close()

    # --- meta ---
    def get(self, k, default=None):
        row = self.db.execute("select v from meta where k=?", (k,)).fetchone()
        return json.loads(row["v"]) if row else default

    def set(self, k, v):
        self.db.execute("insert or replace into meta(k,v) values(?,?)", (k, json.dumps(v)))
        self.db.commit()

    # --- signals ---
    def add_signal(self, s: dict) -> bool:
        if self.db.execute("select 1 from signals where uid=?", (s["uid"],)).fetchone():
            return False
        refs, hits = dict(s.get("refs") or {}), 0
        title, k = redact.scrub((s.get("title") or "")[:500])
        hits += k
        body, k = redact.scrub((s.get("body") or "")[:6000])
        hits += k
        if refs.get("diff"):
            refs["diff"], k = redact.scrub(refs["diff"])
            hits += k
        cur = self.db.execute(
            "insert into signals(uid,source,kind,ts,project,actor,actor_email,title,body,url,refs,mine)"
            " values(?,?,?,?,?,?,?,?,?,?,?,?)",
            (s["uid"], s["source"], s["kind"], to_utc(s.get("ts")), s.get("project") or "general",
             s.get("actor") or "", (s.get("actor_email") or "").lower(), title, body, s.get("url") or "",
             json.dumps(refs), 1 if s.get("mine") else 0))
        self.db.execute("insert into signals_fts(rowid,title,body) values(?,?,?)", (cur.lastrowid, title, body))
        if hits:
            row = self.db.execute("select v from meta where k='redactions'").fetchone()
            self.db.execute("insert or replace into meta(k,v) values('redactions',?)",
                            (json.dumps((json.loads(row["v"]) if row else 0) + hits),))
        return True

    def rows(self, sql, args=()):
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    def add_engram(self, kind, title, text, confidence, project, ts, nodes, evidence, due=None, basis=None) -> int:
        cur = self.db.execute(
            "insert into engrams(kind,title,text,confidence,project,ts,nodes,evidence,due,basis) "
            "values(?,?,?,?,?,?,?,?,?,?)",
            (kind, title, text, confidence, project, ts, json.dumps(nodes), json.dumps(evidence), due, basis))
        self.db.execute("insert into engrams_fts(rowid,title,text) values(?,?,?)", (cur.lastrowid, title, text))
        return cur.lastrowid
