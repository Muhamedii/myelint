"""Screen and meeting audio via a locally running screenpipe (https://screenpi.pe).

This is how chats (Teams, Slack), email and meetings reach the brain without any
admin access: screenpipe records what is on screen and what is said, on this machine,
and Myelint reads its local API. Raw captures are noisy, so they are folded into one
signal per app window per 10 minutes, with repeated lines removed.
"""
import urllib.parse
from collections import OrderedDict

from .. import config
from .. import store as st
from . import clip, http
from .git import find_tickets

NAME = "screen"
BUCKET = 600


def collect(cfg, store, since):
    sc = cfg["senses"]["screen"]
    key = config.secret("screen")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    ignore = {a.lower() for a in sc.get("ignore_apps") or []}
    keys = sorted({k for p in cfg["projects"] for k in p.get("ticket_keys") or []})
    by_key = {k: p["name"] for p in cfg["projects"] for k in p.get("ticket_keys") or []}
    buckets = OrderedDict()
    offset = 0
    while offset < 20000:
        q = urllib.parse.urlencode({"content_type": "all", "start_time": since, "limit": 200, "offset": offset})
        res = http(f"{sc['url'].rstrip('/')}/search?{q}", headers, timeout=60)
        items = (res or {}).get("data") or []
        for it in items:
            c = it.get("content") or {}
            kind = "meeting" if (it.get("type") or "").lower() == "audio" else "screen"
            text = c.get("transcription") if kind == "meeting" else c.get("text")
            app = c.get("app_name") or c.get("device_name") or ""
            if not text or app.lower() in ignore:
                continue
            ts = st.to_utc(c.get("timestamp"))
            slot = int(st.epoch(ts) // BUCKET)
            window = c.get("window_name") or ""
            b = buckets.setdefault((kind, app, window, slot), {"ts": ts, "lines": OrderedDict(), "who": set()})
            speaker = (c.get("speaker") or {}).get("name") if isinstance(c.get("speaker"), dict) else None
            if speaker:
                b["who"].add(speaker)
            for line in text.splitlines():
                line = line.strip()
                if len(line) > 3:
                    b["lines"].setdefault((f"{speaker}: " if speaker else "") + line, 1)
        if len(items) < 200:
            break
        offset += 200
    for (kind, app, window, slot), b in buckets.items():
        body = clip("\n".join(b["lines"]), 2500)
        tickets = find_tickets(f"{window}\n{body}", set(keys)) if keys else []
        project = next((by_key[t.split("-")[0]] for t in tickets if t.split("-")[0] in by_key), "general")
        yield {
            "uid": f"screen:{kind}:{app}:{window[:80]}:{slot}", "source": "screen", "kind": kind,
            "ts": b["ts"], "project": project, "actor": "", "mine": True,
            "title": clip(f"{'Meeting audio' if kind == 'meeting' else app}: {window}".strip(": "), 300),
            "body": body,
            "refs": {"app": app, "tickets": tickets, "speakers": sorted(b["who"])},
        }


def prune(cfg, store):
    """Raw screen text is only kept for a short while; the knowledge made from it stays."""
    days = cfg["senses"]["screen"].get("retain_days", 14)
    cutoff = st.to_utc(st.epoch(st.now()) - days * 86400)
    rows = store.rows("select n from signals where source='screen' and slept=1 and ts<?", (cutoff,))
    for r in rows:
        store.db.execute("delete from signals_fts where rowid=?", (r["n"],))
        store.db.execute("update signals set body='' where n=?", (r["n"],))
    store.db.commit()
    return len(rows)
