"""myelint - your team's memory, with proof.

  myelint                    set up in this project, or open the view. It asks nothing.
  myelint ask "why ...?"     ask the project's memory; the answer names its sources
  myelint check              before you commit: what the team already knows about your change
  myelint forecast           what is coming: delivery, rules likely to change, likely fixes
  myelint decisions          every decision, and what happened in the code after it

For the team
  myelint team               set up one shared memory, step by step
  myelint digest             the team's week on one page, ready to post
  myelint who <thing>        who knows this code, ticket or topic
  myelint brief [thing]      bring a new teammate up to speed (or hand over one thing)

More: demo, doctor, note, standup, areas, adr, status, pause, resume, outbox, remove.
Most commands take --json. After setup it runs by itself.
"""
import argparse
import getpass
import os
import shutil
import subprocess
import sys
import textwrap
import time
import webbrowser
from datetime import datetime

import json
import platform
from pathlib import Path

from . import (NAME, VERSION, adr, auto, check, config, discover, engine, forecast, investigate, mcp, outcomes, radar, sample,
               senses, server, share, sleep, standup, team, ui)
from . import store as st
from .graph import Graph


def say(msg=""):
    print(msg, flush=True)


def interactive(args) -> bool:
    return sys.stdin.isatty() and not getattr(args, "yes", False)


def ask(prompt, default=""):
    try:
        val = input(f"{prompt} ").strip()
    except EOFError:
        val = ""
    return val or default


def show_pulse(pulse, store):
    say(f"\n  Pulse for {pulse['day']}" + ("  (offline mode: no Claude reasoning)" if pulse["offline"] else ""))
    for line in textwrap.wrap(pulse["summary"], 78):
        say(f"  {line}")
    if pulse["decisions"]:
        say("\n  Decisions waiting")
        for d in pulse["decisions"]:
            say(f"   - [{d['urgency']}] {d['question']}")
    if pulse["plan"]:
        say("\n  Plan")
        for i, p in enumerate(pulse["plan"], 1):
            say(f"   {i}. {p['text']}")
    if pulse.get("radar"):
        say("\n  Radar")
        for o in pulse["radar"][:5]:
            say(f"   - {o['text']}")
    if pulse.get("promises"):
        say("\n  Promises at risk")
        for p in pulse["promises"]:
            say(f"   - {p['text']}" + (f" (due {p['due']}{', overdue' if p['overdue'] else ''})" if p["due"] else ""))
    if pulse.get("predictions"):
        say("\n  Predictions (scored on their date)")
        for p in pulse["predictions"]:
            say(f"   - by {p['due']}: {p['text']}")
    sc = pulse.get("score") or {}
    if sc.get("right") or sc.get("wrong"):
        say(f"\n  Track record: {sc['right']} of {sc['right'] + sc['wrong']} predictions right")
    inst = store.rows("select text,confidence from instincts where status='active' order by confidence desc limit 3")
    if inst:
        say("\n  Instincts")
        for i in inst:
            say(f"   - {i['text']} ({round(i['confidence'] * 100)}%)")
    say()


# --- commands ----------------------------------------------------------------

def cmd_wake(args):
    """Set everything up without asking anything. Everything it guesses can be changed later."""
    say(ui.bold(f"{NAME} {VERSION}") + " - waking up\n")
    cfg = config.load()
    roots, guessed = discover.roots_for(args.paths)
    repos, me = discover.scan(roots)
    if guessed:
        repos = discover.mine_only(repos, me)
    if not repos:
        say("I could not find a git repo with commits here.\n"
            "Run `myelint` inside one of your projects, or `myelint wake <folder with your projects>`.\n"
            "To just look around first: `myelint demo`.")
        return 1
    say(("Your projects" if guessed else "Found") + (" (repos you have committed to):" if guessed else ":"))
    for r in repos:
        keys = f"  tickets: {', '.join(r['ticket_keys'])}" if r["ticket_keys"] else ""
        say(f"  {r['name']:<28} {r['commits']:>6} commits, since {r['born'] or '?'}{keys}")
    was_shared = {p["repo"] for p in cfg["projects"] if p.get("share")}
    cfg["projects"] = [{k: r[k] for k in ("name", "repo", "provider", "ticket_keys", "github", "azure") if k in r}
                       for r in repos]
    for p in cfg["projects"]:  # a repo that carries a shared brain: the team opted in, so join it
        if p["repo"] in was_shared or share.path_for(p).is_file():
            p["share"] = True
            say(f"  {p['name']} has a shared brain ({share.FOLDER}/{share.FILE}): joining it")
    cfg["since_days"] = args.months * 30 if args.months else 0
    cfg["me"] = {"name": cfg["me"]["name"] or me["name"],
                 "emails": sorted(set(cfg["me"]["emails"]) | set(me["emails"])),
                 "aliases": sorted(set(cfg["me"]["aliases"]) | set(me["aliases"]))}
    say(f"You are: {cfg['me']['name'] or '?'} <{', '.join(cfg['me']['emails']) or 'no email found'}>")

    # Use every source that already has a key on this machine. Never stop to ask for one.
    later = []
    providers = {r["provider"] for r in repos}
    if "github" in providers:
        if config.secret("github"):
            cfg["senses"]["github"]["enabled"] = True
        else:
            later.append("GitHub pull requests and reviews:  gh auth login   (or: myelint connect github)")
    if "azure_devops" in providers:
        if config.secret("azure_devops"):
            cfg["senses"]["azure_devops"]["enabled"] = True
        else:
            later.append("Azure DevOps pull requests and work items:  myelint connect azure_devops")
    if any(r["ticket_keys"] for r in repos) and not cfg["senses"]["jira"]["enabled"]:
        if args.jira_url and config.secret("jira"):
            cfg["senses"]["jira"].update(base_url=args.jira_url, email=args.jira_email or "", enabled=True)
        elif "azure_devops" not in providers:
            later.append("Jira tickets:  myelint connect jira   (no token? myelint connect jira --browser)")
    if cfg["senses"]["github"]["enabled"]:
        try:  # your GitHub login, so your own PRs are recognised as yours
            login = senses.http(cfg["senses"]["github"]["api"].rstrip("/") + "/user",
                                {"Authorization": f"Bearer {config.secret('github')}"})["login"]
            cfg["me"]["aliases"] = sorted(set(cfg["me"]["aliases"]) | {login})
        except Exception:  # noqa: BLE001
            pass
    on = [k for k, v in cfg["senses"].items() if v.get("enabled")]
    say(f"Reading from: {', '.join(on)}")

    exe = shutil.which(cfg["engine"]["command"][0])
    thinking = bool(exe and engine.available(cfg))
    if thinking:
        cfg["engine"]["command"][0] = exe  # absolute path, so scheduled runs find it
        if shutil.which(cfg["engine"]["investigate"][0]):
            cfg["engine"]["investigate"][0] = shutil.which(cfg["engine"]["investigate"][0])
        say("Thinking with: Claude Code, tools off")
    else:
        say("Thinking with: nothing yet (Claude Code not found). You get the map, heat, radar and time travel now;\n"
            "  install Claude Code and the reasoning starts with the next sleep.")
        later.append("The reasoning layer:  install Claude Code, run `claude` once to log in")
    config.save(cfg)

    store = st.Store()
    first = min((r["born"] for r in repos if r["born"]), default="")
    say("\n" + (f"Reading the last {args.months} month(s)..." if args.months else
                f"Reading the whole story, from the first commit{' on ' + first if first else ''}..."))
    totals = senses.run(cfg, store, say)
    Graph(store, cfg).wire()
    n = lambda sql: store.one(sql)["c"]  # noqa: E731
    say(f"  {sum(totals.values())} signals -> {n('select count(*) c from nodes')} nodes, "
        f"{n('select count(*) c from edges')} synapses. The map is ready.")

    # Everything is in place before the long part starts, so it is safe to walk away (or press Ctrl+C).
    running = False
    if not args.no_auto:
        try:
            auto.on()
            running = True
        except (RuntimeError, subprocess.CalledProcessError, OSError) as e:
            later.append(f"Auto-run could not be registered ({e}):  myelint auto on")
    if not args.no_claude:
        try:
            auto.claude_on()
        except (RuntimeError, subprocess.SubprocessError, OSError):
            if thinking:
                later.append("Brain tools inside Claude Code:  claude mcp add --scope user myelint -- python -m myelint mcp")
    if not args.no_open:
        auto.spawn_cortex()
        say(f"  The view is open: http://127.0.0.1:{cfg['cortex']['port']}/  (it fills in while I read)")

    if args.no_sleep:
        say("\nSkipped the first sleep (--no-sleep). Run `myelint sleep --deep` when ready.")
    else:
        say("\nFirst sleep: turning signals into knowledge...")
        result = sleep.run(cfg, store, say, deep_too=True, investigate_limit=max(5, cfg["sleep"].get("investigate", 2)))
        learned(cfg, store)
        show_pulse(result["pulse"], store)
        left = store.get("history_left", 0)
        if left:
            say(f"\nStill to read: {left} older signals, back to the first commit. That happens by itself, a batch every night.")
    store.close()
    if running:
        say("\n" + ui.green("That is all.") + f" It senses every hour and sleeps daily after {cfg['sleep']['time']}. "
            "`myelint` opens the view, `myelint pause` stops it, `myelint remove` undoes this setup.")
    else:
        say("\nThe brain is built. It will not update by itself until auto-run is on (`myelint auto on`).")
    say("\n" + ui.bold("Three things to try now"))
    say("  myelint ask \"why ...?\"   ask the project anything; the answer names its sources")
    say("  myelint check             before your next commit: what the team already knows about your change")
    say("  myelint digest            the last week on one page, ready to post")
    say(ui.dim("  Working with others? `myelint team` sets up one shared memory in two minutes."))
    if later:
        say("\nOptional, whenever you like:")
        for line in later:
            say("  " + line)
    return 0


def learned(cfg, store):
    n = lambda sql: store.one(sql)["c"]  # noqa: E731
    say(f"\nHere is what I learned\n  {n('select count(*) c from signals')} signals -> "
        f"{n('select count(*) c from nodes')} nodes, {n('select count(*) c from edges')} synapses, "
        f"{n('select count(*) c from engrams')} engrams")
    for p in cfg["projects"]:
        f = config.home() / "profiles" / f"{sleep.slug(p['name'])}.md"
        if f.exists():
            say(f"\n  -- {p['name']} --")
            for line in f.read_text(encoding="utf-8").strip().splitlines()[:14]:
                say("  " + line)


def connect_github(cfg, optional=False):
    tok = getpass.getpass("GitHub token (repo read access)" + (", or Enter to skip: " if optional else ": "))
    if tok:
        config.set_secret("github", tok.strip())
        cfg["senses"]["github"]["enabled"] = True


def connect_azure(cfg, optional=False):
    tok = getpass.getpass("Azure DevOps personal access token (Code: read, Work Items: read)"
                          + (", or Enter to skip: " if optional else ": "))
    if tok:
        config.set_secret("azure_devops", tok.strip())
        cfg["senses"]["azure_devops"]["enabled"] = True


def connect_jira(cfg, optional=False):
    url = ask("Jira URL, e.g. https://yourteam.atlassian.net" + (" (Enter to skip):" if optional else ":"))
    if not url:
        return
    email = ask("Jira account email (leave empty on Jira Server with a personal access token):")
    tok = getpass.getpass("Jira API token: ")
    if tok:
        config.set_secret("jira", tok.strip())
        cfg["senses"]["jira"].update(base_url=url, email=email, enabled=True)


def cmd_connect(args):
    cfg = config.load()
    if args.sense == "github":
        connect_github(cfg)
    elif args.sense == "jira" and args.browser:
        url = (args.url or ask("Jira address, e.g. https://yourteam.atlassian.net:")).strip().rstrip("/")
        if not url.startswith("http"):
            say("I need the address of your Jira, starting with https://")
            return 1
        cfg["senses"]["jira"].update(base_url=url, via="chrome", enabled=True)
        say("Jira will be read in your own Chrome, with no token: once a day, only tickets that appear in your\n"
            "recent commits, at most " + str(cfg["senses"]["jira"]["browse_max"]) + " a run, and only by looking "
            "(no clicking, typing or submitting).\n"
            "It needs Chrome open, you logged in to Jira, the Claude in Chrome extension, and Claude Code\n"
            "logged in with a Claude account. In the extension, allow your Jira site and nothing else.\n"
            "Experimental: this path has not been run against a real browser yet. Check that your employer\n"
            "is fine with an AI extension reading work tickets.")
    elif args.sense == "jira":
        connect_jira(cfg)
        cfg["senses"]["jira"]["via"] = "api"
    elif args.sense == "azure_devops":
        connect_azure(cfg)
    elif args.sense == "screen":
        url = cfg["senses"]["screen"]["url"]
        if not config.secret("screen") and shutil.which("screenpipe"):
            try:  # screenpipe guards its history with a local API key; ask it for the key
                out = subprocess.run(["screenpipe", "auth", "token"], capture_output=True, text=True, timeout=60)
                lines = [l.strip() for l in out.stdout.splitlines() if l.strip()]
                if out.returncode == 0 and lines:
                    config.set_secret("screen", lines[-1])
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            senses.http(f"{url}/search?limit=1", {"Authorization": f"Bearer {config.secret('screen')}"}
                        if config.secret("screen") else {}, timeout=10)
            cfg["senses"]["screen"]["enabled"] = True
            say(f"screenpipe is answering on {url}. Screen and meeting text will be read from now on.\n"
                "It records everything visible, including other people's messages: exclude private apps\n"
                "in screenpipe, and check its licence and your employer's policy before using it for work.")
        except Exception as e:  # noqa: BLE001
            say(f"Could not read screenpipe's history on {url} ({type(e).__name__}).\n"
                "Install and start it (https://screenpi.pe), then run this again.\n"
                "If it answers with 403, set SCREENPIPE_API_KEY to the output of `screenpipe auth token`.")
            return 1
    config.save(cfg)
    say(f"{args.sense}: " + ("connected" if cfg["senses"][args.sense]["enabled"] else "not connected"))
    return 0


def cmd_sense(args):
    cfg, store = config.load(), st.Store()
    totals = senses.run(cfg, store, say)
    Graph(store, cfg).wire()
    say(", ".join(f"{k}: {v} new" for k, v in totals.items()) or "no senses enabled")
    store.close()
    return 0


def cmd_sleep(args):
    cfg, store = config.load(), st.Store()
    result = sleep.run(cfg, store, say, deep_too=args.deep)
    say(f"{result['engrams']} new engrams")
    show_pulse(result["pulse"], store)
    store.close()
    return 0


def cmd_tick(args):
    cfg = config.load()
    if cfg["paused"] or not config.exists():
        return 0
    store = st.Store()
    quiet = lambda *_: None  # noqa: E731
    senses.run(cfg, store, quiet)
    graph = Graph(store, cfg)
    graph.wire()
    for proj in cfg["projects"]:  # what teammates added arrives with your next pull, within the hour
        if proj.get("share"):
            share.take_in(cfg, store, graph, proj)
    now = datetime.now()
    hh, mm = (int(x) for x in cfg["sleep"]["time"].split(":"))
    slept = store.get("slept_at")
    due = (now.hour, now.minute) >= (hh, mm) and (not slept or st.local_day(slept) != now.strftime("%Y-%m-%d"))
    if due and not args.force and not store.one("select count(*) c from signals where slept=0")["c"]:
        store.set("slept_at", st.now())  # quiet day: nothing new, so no sleep and no notification
        due = False
    if due or args.force:
        deep_at = store.get("deep_at")
        deep_due = now.weekday() == cfg["sleep"]["deep_day"] and (
            not deep_at or st.epoch(st.now()) - st.epoch(deep_at) > 3 * 86400)
        result = sleep.run(cfg, store, quiet, deep_too=deep_due)
        pulse, how = result["pulse"], cfg["sleep"]["on_pulse"]
        if how == "notify":
            auto.notify(f"{NAME}: your day is ready",
                        f"{pulse['new_engrams']} things learned, {len(pulse['decisions'])} decisions waiting. "
                        "Run: myelint cortex")
        elif how == "open":
            auto.spawn_cortex()
    store.close()
    return 0


def cmd_pulse(args):
    store = st.Store()
    row = store.one("select data from pulses order by day desc limit 1")
    if row and emit(args, json.loads(row["data"])):
        pass
    elif not row:
        say("No pulse yet. Run `myelint sleep`.")
    else:
        show_pulse(json.loads(row["data"]), store)
    store.close()
    return 0


def cmd_recall(args):
    cfg, store = config.load(), st.Store()
    res = sleep.recall(cfg, store, " ".join(args.question))
    if emit(args, res):
        store.close()
        return 0
    say(res["answer"])
    for e in res["engrams"][:8]:
        mark = {"superseded": ", replaced", "resolved": ", settled"}.get(e["status"], "")
        say(f"  [e{e['id']}] ({e['kind']}{mark}) {e['text']}"
            + (f"\n        -> {e['note']}" if e["status"] == "resolved" and e.get("note") else ""))
    for s in res["signals"][:6]:
        say(f"  [s{s['n']}] {s['ts'][:10]} {s['title']}")
    store.close()
    return 0


def cmd_cortex(args):
    cfg = config.load()
    port = args.port or cfg["cortex"]["port"]
    url = f"http://127.0.0.1:{port}/"
    try:
        httpd = server.serve(port, block=False)
    except OSError:
        say(f"Already running at {url}")
        if not args.no_open:
            webbrowser.open(url)
        return 0
    say(f"{NAME} cortex at {url}  (Ctrl+C to stop)")
    if not args.no_open:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(20)
            if args.idle_minutes and time.time() - server.Handler.last_hit > args.idle_minutes * 60:
                break  # opened in the background and nobody is looking any more
    except KeyboardInterrupt:
        pass
    httpd.shutdown()
    return 0


def cmd_investigate(args):
    cfg, store = config.load(), st.Store()
    n = investigate.run(cfg, store, Graph(store, cfg), say, args.limit)
    say(f"{n} open items settled or confirmed from the code")
    store.close()
    return 0


def cmd_note(args):
    """Something that only happened out loud (a call, a hallway decision): tell the brain in one line."""
    import hashlib
    from .senses.git import find_tickets
    cfg, store = config.load(), st.Store()
    text = " ".join(args.text).strip()
    if len(text) < 4:
        say('Write the note after the command, e.g. myelint note "we agreed to cap batches at 250"')
        return 1
    keys = {k for p in cfg["projects"] for k in p.get("ticket_keys") or []}
    tickets = find_tickets(text, keys or None)
    here = mcp.current_project(cfg)
    by_key = {k: p["name"] for p in cfg["projects"] for k in p.get("ticket_keys") or []}
    project = here["name"] if here else next((by_key[t.split("-")[0]] for t in tickets if t.split("-")[0] in by_key),
                                             cfg["projects"][0]["name"] if len(cfg["projects"]) == 1 else "general")
    now = st.now()
    store.add_signal({"uid": f"note:{now}:{hashlib.sha1(text.encode()).hexdigest()[:8]}", "source": "note",
                      "kind": "note", "ts": now, "project": project, "actor": cfg["me"]["name"], "mine": True,
                      "title": text[:300], "body": text if len(text) > 300 else "", "refs": {"tickets": tickets}})
    Graph(store, cfg).wire()
    store.close()
    say(f"Noted for {project}. It becomes knowledge at the next sleep.")
    return 0


def cmd_outbox(args):
    """Everything that was sent to Claude is kept here, so you can read exactly what left the machine."""
    box = config.home() / "outbox"
    files = sorted(box.glob("*.txt")) if box.is_dir() else []
    say(f"{len(files)} prompts kept in {box}")
    for f in files[-10:]:
        say(f"  {f.name}  ({f.stat().st_size // 1024 + 1} KB)")
    return 0


def cmd_standup(args):
    store = st.Store()
    text = standup.build(config.load(), store)
    store.close()
    if not emit(args, {"text": text}):
        say(text)
    return 0


def cmd_remove(args):
    say(auto.off())
    say(auto.claude_off())
    if args.delete_brain:
        shutil.rmtree(config.home(), ignore_errors=True)
        say(f"Brain deleted ({config.home()})")
    else:
        say(f"The brain itself is kept in {config.home()} (add --delete-brain to erase it).")
    return 0


def cmd_mcp(args):
    return mcp.serve()


def cmd_auto(args):
    if args.state == "on":
        try:
            say(auto.on())
        except (RuntimeError, subprocess.CalledProcessError, OSError) as e:
            say(f"Could not register with the scheduler: {e}")
            return 1
        cfg = config.load()
        say(f"Senses every hour, sleeps once a day after {cfg['sleep']['time']}. `myelint pause` stops everything.")
    elif args.state == "off":
        say(auto.off())
    else:
        say("auto is " + ("on" if auto.status() else "off"))
    return 0


def cmd_pause(args, paused=True):
    cfg = config.load()
    cfg["paused"] = paused
    config.save(cfg)
    say("Paused: nothing is sensed and nothing sleeps until `myelint resume`." if paused else "Resumed.")
    return 0


def emit(args, data) -> bool:
    """--json: print machine-readable output and tell the caller to stop there."""
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, default=str))
        return True
    return False


def cmd_status(args):
    cfg = config.load()
    if not config.exists():
        if not emit(args, {"set_up": False}):
            say("Not set up yet. Run `myelint wake <folder with your projects>`, or `myelint demo` to try it.")
        return 0
    store = st.Store()
    n = lambda sql: store.one(sql)["c"]  # noqa: E731
    sc = sleep.scorecard(store)
    data = {"set_up": True, "version": VERSION, "brain": store.path,
            "projects": [p["name"] for p in cfg["projects"]],
            "senses": [k for k, v in cfg["senses"].items() if v.get("enabled")] + [m.NAME for m in senses.extra(lambda *_: None)],
            "engine": "claude-code" if engine.available(cfg) else "offline",
            "signals": n("select count(*) c from signals"), "nodes": n("select count(*) c from nodes"),
            "synapses": n("select count(*) c from edges"), "engrams": n("select count(*) c from engrams"),
            "instincts": n("select count(*) c from instincts"),
            "queued": n("select count(*) c from signals where slept=0"), "predictions": sc,
            "history_left": store.get("history_left", 0), "history_back_to": store.get("history_back_to", ""),
            "first_signal": (store.one("select min(ts) t from signals")["t"] or "")[:10],
            "redactions": store.get("redactions", 0), "sensed_at": store.get("sensed:git"),
            "slept_at": store.get("slept_at"), "auto": auto.status(), "paused": cfg["paused"]}
    store.close()
    if emit(args, data):
        return 0
    data["claude"] = auto.claude_status()
    say(ui.bold(f"{NAME} {VERSION}") + ui.dim(f"   brain: {data['brain']}"))
    say(f"  projects : {', '.join(data['projects']) or '-'}")
    say(f"  senses   : {', '.join(data['senses']) or '-'}")
    say(f"  engine   : {'Claude Code' if data['engine'] == 'claude-code' else 'offline'}")
    say(f"  memory   : {data['signals']} signals, {data['nodes']} nodes, {data['synapses']} synapses, "
        f"{data['engrams']} engrams, {data['instincts']} instincts")
    say(f"  queued   : {data['queued']} signals waiting for sleep")
    if data["first_signal"]:
        say(f"  history  : from {data['first_signal']}" + (
            f"; read in depth back to {data['history_back_to']}, {data['history_left']} older signals to go"
            if data["history_left"] else "; all of it read"))
    say(f"  learning : {sc['right']} right / {sc['wrong']} wrong predictions, {sc['open']} open; "
        f"{data['redactions']} secrets redacted")
    say(f"  last     : sensed {data['sensed_at'] or 'never'}, slept {data['slept_at'] or 'never'}")
    say(f"  auto     : {'on' if data['auto'] else 'off'}{'   PAUSED' if data['paused'] else ''}")
    say(f"  claude   : {'connected (MCP)' if data['claude'] else 'not connected'}")
    return 0


def _project_here(cfg, name=None):
    if name:
        return next((p for p in cfg["projects"] if p["name"] == name), None)
    return mcp.current_project(cfg) or (cfg["projects"][0] if len(cfg["projects"]) == 1 else None)


def cmd_areas(args):
    """Code areas ranked by risk heat."""
    cfg, store = config.load(), st.Store()
    rows = radar.heat(cfg, store, Graph(store, cfg))
    store.close()
    if emit(args, rows):
        return 0
    if not rows:
        say("No code areas yet. Run `myelint wake` first.")
        return 0
    width = max(len(r["label"]) for r in rows)
    for r in rows[: args.top]:
        paint = ui.red if r["score"] >= 60 else ui.yellow if r["score"] >= 35 else ui.dim
        say(f"  {r['label']:<{width}}  {paint(ui.bar(r['score']))} {r['score']:>3}  " + ui.dim(" · ".join(r["why"])))
    say(ui.dim("\n  heat = 35% fix share + 25% change rate + 20% single-owner + 20% open risks"))
    return 0


def cmd_forecast(args):
    """The next 14 days: where a fix is likely, what is overdue, whose knowledge is at risk."""
    cfg, store = config.load(), st.Store()
    proj = _project_here(cfg, getattr(args, "project", None)) if len(cfg["projects"]) > 1 else None
    fc = forecast.build(cfg, store, Graph(store, cfg), proj["name"] if proj else None)
    store.close()
    if not emit(args, fc):
        say(forecast.render(fc, ui))
    return 0


def cmd_decisions(args):
    """Every decision the team made, and what happened in the code after it."""
    cfg, store = config.load(), st.Store()
    proj = _project_here(cfg, getattr(args, "project", None)) if len(cfg["projects"]) > 1 else None
    res = outcomes.build(cfg, store, Graph(store, cfg), proj["name"] if proj else None)
    store.close()
    if not emit(args, res):
        say(outcomes.render(res, ui))
    return 0


def cmd_check(args):
    """What the brain knows about the files in your current change."""
    cfg, store = config.load(), st.Store()
    proj = _project_here(cfg, args.project)
    if not proj:
        say("Run this inside one of your project folders (or pass --project).")
        return 1
    files = args.files or check.changed_files(proj["repo"], args.staged)
    res = check.review(cfg, store, proj, files)
    store.close()
    if emit(args, res):
        return 0
    if not files:
        say("No changed files. Pass file paths, or change something first.")
        return 0
    say(check.render(res, ui))
    return 0


def cmd_share(args):
    """Turn the shared brain on or off for the project you are in."""
    cfg = config.load()
    proj = _project_here(cfg, getattr(args, "project", None))
    if not proj:
        say("Run this inside one of your project folders.")
        return 1
    path = share.path_for(proj)
    if args.state == "status":
        n = len(share.read(path))
        say(f"{proj['name']}: shared brain {'on' if proj.get('share') else 'off'}"
            + (f", {n} lines in {path}" if path.is_file() else ", no shared file in this repo yet"))
        return 0
    proj["share"] = args.state in ("on", "sync")
    if args.state == "off":
        config.save(cfg)
        say(f"{proj['name']}: sharing is off. {path} is left as it is; delete it from the repo if the team wants it gone.")
        return 0
    config.save(cfg)
    store = st.Store()
    graph = Graph(store, cfg)
    got = share.take_in(cfg, store, graph, proj)
    added = share.export(cfg, store, proj)
    total = len(share.read(path))
    store.close()
    say(f"{proj['name']}: shared brain is on.")
    say(f"  taken in from teammates: {got['new']}" + (f"  (waiting for commits you do not have: {got['waiting']})" if got["waiting"] else ""))
    say(f"  added by you: {added}   total: {total} lines in {path}")
    say("  Shared: facts, decisions, risks and open questions that rest only on commits, pull requests and tickets.\n"
        "  Not shared: your notes, your daily summary, promises, predictions, anything from your screen.\n"
        f"  Nothing is committed for you. Commit {share.FOLDER}/ like any other change; teammates get it when they pull.")
    return 0


def cmd_team(args):
    """Set up one shared memory for the team, step by step."""
    cfg = config.load()
    if not config.exists():
        say("Set up your own copy first: run `myelint` inside the project.")
        return 1
    proj = _project_here(cfg, None)
    if not proj:
        say("Run this inside the project your team shares.")
        return 1
    path = share.path_for(proj)
    was_on = bool(proj.get("share"))
    proj["share"] = True
    config.save(cfg)
    store = st.Store()
    graph = Graph(store, cfg)
    got = share.take_in(cfg, store, graph, proj)
    share.export(cfg, store, proj)
    lines = len(share.read(path))
    store.close()
    folder = f"{share.FOLDER}/"
    tracked = subprocess.run(["git", "-C", proj["repo"], "ls-files", "--error-unmatch", f"{share.FOLDER}/{share.FILE}"],
                             capture_output=True).returncode == 0
    step = lambda n, done, text: say(("  " + ui.green("done ") if done else "  " + ui.bold(f"{n}.   ")) + text)  # noqa: E731
    say(ui.bold(f"One shared memory for {proj['name']}") + "\n")
    step(1, True, f"Sharing is {'already ' if was_on else ''}on. {lines} things the team can check are in {folder}"
         + (f" ({got['new']} of them came from teammates)" if got["new"] else ""))
    step(2, tracked, "Put it in the repo, like any other change:" if not tracked else "The shared file is in the repo.")
    if not tracked:
        say(f"         git add {folder} && git commit -m \"Add the shared team memory\" && git push")
    step(3, False, "Tell your teammates. A message you can paste:")
    say(ui.dim("         We now keep the project's decisions, open questions and risks in the repo, with the commit\n"
               "         behind each one. To join: install Myelint, then run `myelint` inside the repo.\n"
               "         It asks nothing and your private notes never leave your machine."))
    step(4, False, "On Monday, post the week:  myelint digest")
    say("\n" + ui.dim("What is shared: decisions, risks and open questions that rest on commits, pull requests and tickets.\n"
                      "What never is: your notes, your daily summary, anything from your screen. Nothing is committed for you.\n"
                      "One teammate with Claude Code is enough; everyone who pulls gets the knowledge."))
    return 0


def cmd_hook(args):
    cfg = config.load()
    proj = _project_here(cfg, None)
    if not proj:
        say("Run this inside one of your project folders.")
        return 1
    say(check.hook(proj["repo"], args.state == "on"))
    return 0


def cmd_adr(args):
    """Write the learned decisions as Markdown decision records."""
    cfg, store = config.load(), st.Store()
    proj = _project_here(cfg, args.project)
    if not proj:
        say("Run this inside one of your project folders (or pass --project).")
        return 1
    out = Path(args.out) if args.out else Path(proj["repo"]) / "docs" / "adr"
    files = adr.export(store, proj["name"], out, Graph(store, cfg))
    store.close()
    say(f"{len(files)} decision records written to {out}" if files else "No decisions learned yet for this project.")
    return 0


def cmd_brief(args):
    """With a subject: a handover brief on it. With none: a first-day brief on the project for a new teammate."""
    cfg, store = config.load(), st.Store()
    graph = Graph(store, cfg)
    if args.about:
        print(mcp.tool_context(cfg, store, {"about": " ".join(args.about)}))
    else:
        proj = _project_here(cfg, None)
        if not proj:
            say("Run this inside one of your project folders.")
            return 1
        text = team.onboarding(cfg, store, graph, proj)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            say(f"Written to {args.out}")
        else:
            print(text)
    store.close()
    return 0


def cmd_who(args):
    """Who knows this code area, ticket or topic."""
    cfg, store = config.load(), st.Store()
    res = team.who(cfg, store, Graph(store, cfg), " ".join(args.about), _project_here(cfg, None))
    store.close()
    if res is None:
        say(f"I do not know \"{' '.join(args.about)}\" yet. Try a folder, a file path, a ticket key or a topic from the view.")
        return 1
    if not emit(args, res):
        say(team.render_who(res, ui))
    return 0


def cmd_digest(args):
    """The team's week on one page, ready to post."""
    cfg, store = config.load(), st.Store()
    proj = _project_here(cfg, args.project)
    if not proj:
        say("Run this inside one of your project folders (or pass --project).")
        return 1
    text = team.digest(cfg, store, Graph(store, cfg), proj, args.days)
    store.close()
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        say(f"Written to {args.out}")
    else:
        print(text)
    return 0


def cmd_demo(args):
    """Try it in ten seconds on a made-up project. Touches none of your repos and needs no account."""
    home = Path.home() / ".myelint-demo"
    if args.reset and home.exists():
        shutil.rmtree(home, ignore_errors=True)
    os.environ.update(MYELINT_HOME=str(home), MYELINT_ENGINE="offline", GIT_CONFIG_GLOBAL=os.devnull)
    if not config.exists():
        say(f"Building a sample project and its brain in {home} ...")
        sample.main(str(home / "work"))
        quiet = argparse.Namespace(paths=[str(home / "work")], months=0, yes=True, no_sleep=False, no_auto=True,
                                   no_claude=True, no_open=True, jira_url=None, jira_email=None)
        import contextlib
        import io
        with config.lock(), contextlib.redirect_stdout(io.StringIO()):
            cmd_wake(quiet)
    say(ui.bold("Myelint demo") + ui.dim("  (made-up project: city-library, 4 people, two months of history)"))
    say("  This demo runs offline: the map, radar, heat and time travel are real, and decisions are picked\n"
        "  from commit messages. The reasoning layer (instincts, predictions, code checks) needs Claude Code.")
    say(ui.dim(f"  Delete {home} to remove it. Try also:  MYELINT_HOME={home} myelint areas"))
    if args.no_open:
        return 0
    return cmd_cortex(argparse.Namespace(port=args.port or 4318, no_open=False, idle_minutes=0))


def cmd_doctor(args):
    """Check that everything Myelint needs is in place, and say how to fix what is not."""
    cfg = config.load()
    rows = []

    def row(ok, what, fix=""):
        rows.append({"ok": ok, "check": what, "fix": "" if ok else fix})

    row(sys.version_info >= (3, 9), f"Python {platform.python_version()}", "Python 3.9 or newer is needed")
    row(bool(shutil.which("git")), "git is installed", "install git")
    claude = shutil.which(cfg["engine"]["command"][0]) or (os.path.isfile(cfg["engine"]["command"][0]) and cfg["engine"]["command"][0])
    row(bool(claude), "Claude Code is installed", "install Claude Code and run `claude` once to log in "
                                                    "(without it you get the map and radar, no reasoning)")
    if claude:
        try:
            help_text = subprocess.run([claude, "--help"], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            help_text = ""
        row("--tools" in help_text, "Claude Code supports running with tools off (--tools)", "update Claude Code")
        row("--restricted" in help_text, "Claude Code supports read-only code checks (--restricted)",
            "update Claude Code, or set sleep.investigate to 0")
    row(config.exists(), "the brain is set up", "run `myelint wake <folder with your projects>`")
    if config.exists():
        for p in cfg["projects"]:
            row(Path(p["repo"]).is_dir(), f"project folder exists: {p['name']}", f"{p['repo']} is gone; run wake again")
        store = st.Store()
        slept, queued = store.get("slept_at"), store.one("select count(*) c from signals where slept=0")["c"]
        store.close()
        row(bool(slept), "it has slept at least once", "run `myelint sleep`")
        row(queued < 2000, f"{queued} signals waiting for sleep", "run `myelint sleep` (a large backlog means sleep is failing)")
        row(auto.status(), "auto-run is registered with the scheduler", "run `myelint auto on`")
        row(not cfg["paused"], "not paused", "run `myelint resume`")
        if claude:
            row(auto.claude_status(), "Claude Code can reach the brain (MCP)", "run `myelint wake` again, or "
                "`claude mcp add --scope user myelint -- python -m myelint mcp`")
        if cfg["senses"]["screen"]["enabled"]:
            from .senses import screen
            row(screen.healthy(cfg) if hasattr(screen, "healthy") else True, "screenpipe is running", "start screenpipe")
    if emit(args, rows):
        return 0 if all(r["ok"] for r in rows) else 1
    for r in rows:
        say(("  " + ui.green("ok  ") if r["ok"] else "  " + ui.red("fix ")) + r["check"] + (ui.dim("  ->  " + r["fix"]) if r["fix"] else ""))
    bad = sum(1 for r in rows if not r["ok"])
    say("\n" + (ui.green("Everything is in place.") if not bad else ui.yellow(f"{bad} thing{'s' if bad != 1 else ''} to fix.")))
    return 0 if not bad else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="myelint", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", metavar="command")
    w = sub.add_parser("wake", help="set everything up (the only command you need)")
    w.add_argument("paths", nargs="*", help="folders to scan (default: this repo, or your usual code folders)")
    w.add_argument("--months", type=int, default=0, help="read only the last N months (default: from the first commit)")
    w.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)  # kept for old scripts: wake never asks
    w.add_argument("--no-sleep", action="store_true", help="build the map only, skip the first sleep")
    w.add_argument("--no-auto", action="store_true", help="do not register the hourly job")
    w.add_argument("--no-claude", action="store_true", help="do not register the MCP server in Claude Code")
    w.add_argument("--no-open", action="store_true", help="do not open the view")
    w.add_argument("--jira-url")
    w.add_argument("--jira-email")
    w.set_defaults(fn=cmd_wake)
    x = sub.add_parser("cortex", help="open the 3D view")
    x.add_argument("--port", type=int)
    x.add_argument("--no-open", action="store_true")
    x.add_argument("--idle-minutes", type=float, default=0, help=argparse.SUPPRESS)
    x.set_defaults(fn=cmd_cortex)
    J = argparse.ArgumentParser(add_help=False)
    J.add_argument("--json", action="store_true", help="machine-readable output")
    dm = sub.add_parser("demo", help="try it in ten seconds on a made-up project")
    dm.add_argument("--reset", action="store_true", help="rebuild the demo brain")
    dm.add_argument("--no-open", action="store_true")
    dm.add_argument("--port", type=int)
    dm.set_defaults(fn=cmd_demo)
    ck = sub.add_parser("check", parents=[J], help="what the brain knows about the files you are changing")
    ck.add_argument("files", nargs="*", help="files to check (default: your uncommitted changes)")
    ck.add_argument("--staged", action="store_true", help="only what is staged for commit")
    ck.add_argument("--project")
    ck.set_defaults(fn=cmd_check)
    fo = sub.add_parser("forecast", parents=[J], help="the next 14 days: likely fixes, overdue items, knowledge at risk")
    fo.add_argument("--project")
    fo.set_defaults(fn=cmd_forecast)
    dc = sub.add_parser("decisions", parents=[J], help="every decision, and what happened in the code after it")
    dc.add_argument("--project")
    dc.set_defaults(fn=cmd_decisions)
    ar = sub.add_parser("areas", parents=[J], help="code areas ranked by risk heat")
    ar.add_argument("--top", type=int, default=15)
    ar.set_defaults(fn=cmd_areas)
    ad = sub.add_parser("adr", help="write learned decisions as Markdown decision records")
    ad.add_argument("--out", help="folder (default: docs/adr in the project)")
    ad.add_argument("--project")
    ad.set_defaults(fn=cmd_adr)
    bf = sub.add_parser("brief", help="a handover brief on a file, folder, ticket, person or concept")
    bf.add_argument("about", nargs="*", help="leave empty for a first-day brief on the whole project")
    bf.add_argument("--out", help="write the first-day brief to this file")
    bf.set_defaults(fn=cmd_brief)
    wh = sub.add_parser("who", parents=[J], help="who knows this code area, ticket or topic")
    wh.add_argument("about", nargs="+")
    wh.set_defaults(fn=cmd_who)
    dg = sub.add_parser("digest", help="the team's week on one page, ready to post")
    dg.add_argument("--days", type=int, default=7)
    dg.add_argument("--project")
    dg.add_argument("--out", help="write to this file instead of printing")
    dg.set_defaults(fn=cmd_digest)
    sub.add_parser("doctor", parents=[J], help="check the setup and say how to fix what is wrong").set_defaults(fn=cmd_doctor)
    sh = sub.add_parser("share", help="a common brain for the team, kept as a file in the repo")
    sh.add_argument("state", choices=["on", "off", "status", "sync"])
    sh.set_defaults(fn=cmd_share)
    sub.add_parser("team", help="set up one shared memory for the team, step by step").set_defaults(fn=cmd_team)
    hk = sub.add_parser("hook")
    hk.add_argument("state", choices=["on", "off"])
    hk.set_defaults(fn=cmd_hook)
    sub.add_parser("pause", help="kill switch: stop sensing and sleeping").set_defaults(fn=cmd_pause)
    sub.add_parser("resume", help="undo pause").set_defaults(fn=lambda a: cmd_pause(a, False))
    sub.add_parser("status", parents=[J], help="what it knows and what is running").set_defaults(fn=cmd_status)
    sub.add_parser("standup", parents=[J], help="standup notes from what you actually did").set_defaults(fn=cmd_standup)
    nt = sub.add_parser("note", help="tell it something that only happened out loud")
    nt.add_argument("text", nargs="+")
    nt.set_defaults(fn=cmd_note)
    sub.add_parser("outbox", help="see exactly what was sent to Claude").set_defaults(fn=cmd_outbox)
    rm = sub.add_parser("remove", help="undo what wake set up")
    rm.add_argument("--delete-brain", action="store_true")
    rm.set_defaults(fn=cmd_remove)
    # advanced: these run by themselves once wake has been run
    c = sub.add_parser("connect")
    c.add_argument("sense", choices=["github", "jira", "azure_devops", "screen"])
    c.add_argument("--browser", action="store_true", help="jira only: no token, read tickets in your logged-in Chrome")
    c.add_argument("--url", help="jira only: the address of your Jira")
    c.set_defaults(fn=cmd_connect)
    sub.add_parser("sense").set_defaults(fn=cmd_sense)
    s = sub.add_parser("sleep")
    s.add_argument("--deep", action="store_true", help="also update instincts and project profiles")
    s.set_defaults(fn=cmd_sleep)
    t = sub.add_parser("tick")
    t.add_argument("--force", action="store_true")
    t.set_defaults(fn=cmd_tick)
    sub.add_parser("pulse", parents=[J]).set_defaults(fn=cmd_pulse)
    iv = sub.add_parser("investigate")
    iv.add_argument("--limit", type=int, default=5)
    iv.set_defaults(fn=cmd_investigate)
    for word in ("ask", "recall"):   # `ask` is the name people use; `recall` is kept for old habits
        r = sub.add_parser(word, parents=[J], help="ask the project's memory a question" if word == "ask" else argparse.SUPPRESS)
        r.add_argument("question", nargs="+")
        r.set_defaults(fn=cmd_recall)
    a = sub.add_parser("auto")
    a.add_argument("state", choices=["on", "off", "status"])
    a.set_defaults(fn=cmd_auto)
    sub.add_parser("mcp").set_defaults(fn=cmd_mcp)
    args = ap.parse_args(argv)
    if not args.cmd:  # just `myelint`: do the obvious thing
        args = ap.parse_args(["cortex"] if config.exists() else ["wake"])
    try:
        if args.cmd in ("wake", "sense", "sleep", "tick", "investigate"):
            try:  # these change the brain: one at a time
                with config.lock():
                    return args.fn(args) or 0
            except config.Busy:
                if args.cmd == "tick":
                    return 0  # the scheduler simply tries again next hour
                say("Another Myelint run is in progress. Try again when it finishes.")
                return 1
        return args.fn(args) or 0
    except BrokenPipeError:  # output piped into something that stopped reading (e.g. `| head`)
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
