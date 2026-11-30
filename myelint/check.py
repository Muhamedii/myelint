"""myelint check: what the brain knows about the files you are about to commit. No model involved."""
import subprocess
from pathlib import Path

from . import forecast, radar
from . import store as st
from .graph import Graph
from .senses.git import module_of


def changed_files(repo, staged=False):
    cmd = ["git", "-C", str(repo), "diff", "--name-only"] + (["--cached"] if staged else ["HEAD"])
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return [l.strip() for l in out.stdout.splitlines() if l.strip()] if out.returncode == 0 else []


def review(cfg, store, proj, files) -> dict:
    graph = Graph(store, cfg)
    heat = {h["id"]: h for h in radar.heat(cfg, store, graph)}
    labels = {r["id"]: r["label"] for r in store.rows("select id,label from nodes")}
    cs = forecast.commits(store)
    odds = {f"module:{k[0]}/{k[1]}": p for k, p in forecast.fix_chances(cs, st.epoch(graph.as_of()) / forecast.DAY).items()}
    clean = [f.replace(chr(92), "/") for f in files]
    together = forecast.rules(cs, proj["name"], clean)
    touched = {}
    for f in files:
        touched.setdefault(f"module:{proj['name']}/{module_of(f.replace(chr(92), '/'))}", []).append(f)
    areas = []
    for nid, paths in touched.items():
        if not store.one("select id from nodes where id=?", (nid,)):
            areas.append({"id": nid, "label": nid.split("/", 1)[1], "files": paths, "known": False})
            continue
        rows = store.rows("select id,kind,text,status,ts from engrams where status in ('active','confirmed') "
                          "and nodes like ? order by ts desc", (f'%"{nid}"%',))
        pairs = store.rows("select src,dst,weight from edges where rel='changes_with' and (src=? or dst=?) "
                           "and weight>=2 order by weight desc", (nid, nid))
        partners = [{"label": labels.get(o, o), "times": round(w)} for o, w in
                    ((p["dst"] if p["src"] == nid else p["src"], p["weight"]) for p in pairs) if o not in touched][:3]
        areas.append({"id": nid, "label": labels.get(nid, nid), "files": paths, "known": True,
                      "heat": heat.get(nid, {}).get("score"), "why": heat.get(nid, {}).get("why", []),
                      "risks": [{"id": r["id"], "text": r["text"]} for r in rows if r["kind"] == "risk"][:4],
                      "questions": [{"id": r["id"], "text": r["text"]} for r in rows if r["kind"] == "question"][:3],
                      "decisions": [{"id": r["id"], "text": r["text"]} for r in rows if r["kind"] == "decision"][:3],
                      "fix_chance": odds.get(nid),
                      "rules": [r for r in together if nid == f"module:{proj['name']}/{module_of(r['with'])}"],
                      "usually_with": partners})
    rules = store.rows("select text,confidence from instincts where status='active' and project=? "
                       "order by confidence desc limit 5", (proj["name"],))
    return {"project": proj["name"], "files": len(files), "areas": areas,
            "rules": [{"text": r["text"], "confidence": round(r["confidence"], 2)} for r in rules]}


def render(res, ui) -> str:
    out = [ui.dim(f"{res['files']} file{'s' if res['files'] != 1 else ''} in this change, project {res['project']}"), ""]
    for a in res["areas"]:
        if not a["known"]:
            out += [ui.bold(a["label"]) + ui.dim("   new to the brain"), ""]
            continue
        heat = a["heat"]
        tag = "" if heat is None else ("   " + (ui.red if heat >= 60 else ui.yellow if heat >= 35 else ui.dim)(f"heat {heat}/100"))
        if a.get("fix_chance") is not None:
            tag += ui.dim(f"   {round(a['fix_chance'] * 100)}% chance of a fix here in the next {forecast.HORIZON} days")
        out.append(ui.bold(a["label"]) + tag)
        if a["why"]:
            out.append(ui.dim("  why       ") + " · ".join(a["why"]))
        for r in a["risks"]:
            out.append(ui.red("  risk      ") + f"{r['text']} " + ui.dim(f"(e{r['id']})"))
        for r in a["questions"]:
            out.append(ui.yellow("  open      ") + f"{r['text']} " + ui.dim(f"(e{r['id']})"))
        for r in a["decisions"]:
            out.append(ui.green("  decided   ") + f"{r['text']} " + ui.dim(f"(e{r['id']})"))
        for r in a.get("rules") or []:
            out.append(ui.cyan("  reminder  ") + f"{r['file']} changed in {r['times']} of the {r['of']} commits that changed "
                       f"{r['with'].rsplit('/', 1)[-1]} ({round(r['confidence'] * 100)}%) and is not in this change")
        for p in a["usually_with"] if not a.get("rules") else []:
            out.append(ui.cyan("  reminder  ") + f"{p['label']} usually changes with this ({p['times']}x) and is not in this change")
        out.append("")
    if res["rules"]:
        out.append(ui.bold(f"rules learned for {res['project']}"))
        out += [f"  - {r['text']} " + ui.dim(f"({round(r['confidence'] * 100)}%)") for r in res["rules"]]
    return "\n".join(out).rstrip()


HOOK = "# >>> myelint\nmyelint check --staged 2>/dev/null || true\n# <<< myelint\n"


def hook(repo, on=True) -> str:
    """Add (or remove) an advisory pre-commit hook. It prints context and never blocks a commit."""
    path = Path(repo) / ".git" / "hooks" / "pre-commit"
    text = path.read_text() if path.exists() else ""
    if "# >>> myelint" in text:
        head, _, rest = text.partition("# >>> myelint")
        text = head + rest.partition("# <<< myelint\n")[2]
    if on:
        text = (text if text.strip() else "#!/bin/sh\n") + ("" if text.endswith("\n") or not text else "\n") + HOOK
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
        return f"pre-commit hook added in {path} (advisory: it never blocks a commit)"
    if text.strip() in ("", "#!/bin/sh"):
        path.unlink(missing_ok=True)
    else:
        path.write_text(text)
    return "pre-commit hook removed"
