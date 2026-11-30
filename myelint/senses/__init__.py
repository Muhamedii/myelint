"""Senses: each one turns a source of work activity into signals.

A sense is a module with `NAME` and `collect(cfg, store, since) -> iterable of signal dicts`.
Add a file here and list it in SENSES to support a new tool.
"""
import importlib.util
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .. import config
from .. import store as st


def http(url, headers=None, data=None, method=None, timeout=30):
    """Small JSON-over-HTTP helper (stdlib only)."""
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method or ("POST" if body else "GET"))
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "myelint/0.1")
    if body:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else None


def clip(text, n):
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def extra(log=print):
    """Senses that did not ship with Myelint.

    Two ways to add one: a package that declares the entry point group `myelint.senses`, or a
    Python file dropped into ~/.myelint/senses/. Either way it is a module with `NAME` and
    `collect(cfg, store, since)` that yields signal dicts.
    """
    found = []
    try:
        from importlib.metadata import entry_points
        eps = entry_points()
        group = eps.select(group="myelint.senses") if hasattr(eps, "select") else eps.get("myelint.senses", [])
        for ep in group:
            found.append(ep.load())
    except Exception as e:  # noqa: BLE001
        log(f"  senses: could not load installed senses ({type(e).__name__}: {e})")
    folder = config.home() / "senses"
    for f in sorted(folder.glob("*.py")) if folder.is_dir() else []:
        try:
            spec = importlib.util.spec_from_file_location(f"myelint_sense_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            found.append(mod)
        except Exception as e:  # noqa: BLE001
            log(f"  senses: {f.name} could not be loaded ({type(e).__name__}: {e})")
    return [m for m in found if hasattr(m, "NAME") and callable(getattr(m, "collect", None))]


def run(cfg, store, log=print):
    """Run every enabled sense. One failing sense never stops the others."""
    from . import azure_devops, git, github, jira, screen
    builtin = [git, github, jira, azure_devops, screen]
    added = [m for m in extra(log) if m.NAME not in {b.NAME for b in builtin}]
    SENSES = builtin + added
    me = {e.lower() for e in cfg["me"]["emails"]} | {a.lower() for a in cfg["me"]["aliases"]}
    if cfg["me"]["name"]:
        me.add(cfg["me"]["name"].lower())
    ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    days = cfg.get("since_days") or 0
    code_floor = ago(days) if days else "1970-01-01T00:00:00Z"          # 0: from the first commit
    remote_floor = ago(min(days, cfg.get("remote_days", 365)) if days else cfg.get("remote_days", 365))
    totals = {}
    for sense in SENSES:
        default_on = sense in added  # you installed it, so it runs unless you switch it off
        if not cfg["senses"].get(sense.NAME, {}).get("enabled", default_on):
            continue
        last = store.get(f"sensed:{sense.NAME}")
        # re-read a one-day overlap so nothing is missed; duplicates are ignored by uid
        floor = code_floor if sense is git else remote_floor
        since = floor if not last else max(floor, st.to_utc(st.epoch(last) - 86400))
        started, new = st.now(), 0
        try:
            for sig in sense.collect(cfg, store, since):
                who = {(sig.get("actor") or "").lower(), (sig.get("actor_email") or "").lower()}
                sig["mine"] = bool(who & me) or bool(sig.get("mine"))
                new += store.add_signal(sig)
            store.set(f"sensed:{sense.NAME}", started)
            totals[sense.NAME] = new
        except urllib.error.HTTPError as e:
            log(f"  {sense.NAME}: HTTP {e.code} from {urllib.parse.urlsplit(e.url).netloc} - check the token")
            totals[sense.NAME] = new
        except Exception as e:  # noqa: BLE001 - a sense must never take the brain down
            log(f"  {sense.NAME}: skipped ({type(e).__name__}: {e})")
            totals[sense.NAME] = new
        store.db.commit()
    return totals
