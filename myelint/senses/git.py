"""Local git history: commits, who made them, what they touched, which tickets they mention."""
import re
import subprocess

from ..discover import NOT_KEYS, TICKET, git
from . import clip

NAME = "git"
PR_PATTERNS = [re.compile(r"Merge pull request #(\d+)"), re.compile(r"\(#(\d+)\)\s*$"),
               re.compile(r"Merged PR (\d+)"), re.compile(r"See merge request .*!(\d+)")]
WRAPPERS = {"src", "source", "apps", "app", "packages", "services", "libs", "lib", "projects",
            "modules", "internal", "pkg", "cmd", "tests", "test"}


def module_of(path: str) -> str:
    parts = path.split("/")
    if len(parts) == 1:
        return "(root)"
    if parts[0].lower() in WRAPPERS and len(parts) > 2:
        return "/".join(parts[:2])
    return parts[0]


NOISE = re.compile(r"(?i)(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Cargo\.lock|go\.sum|"
                   r"packages\.lock\.json|composer\.lock)$|\.(min\.js|min\.css|map|snap|svg|png|jpg|jpeg|gif|ico|pdf|"
                   r"lock|designer\.cs|g\.cs|pb\.go)$|(^|/)(dist|build|node_modules|vendor|Migrations)/")


def diff_excerpt(repo, sha, limit) -> str:
    """The changed lines of a commit, trimmed hard: enough to see what it did, not the whole patch."""
    try:
        proc = subprocess.Popen(["git", "-C", str(repo), "show", "--format=", "--unified=0", "--no-color",
                                 "--no-ext-diff", sha], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        raw = proc.stdout.read(48000).decode("utf-8", "replace")  # never read a giant patch
        proc.kill()
        proc.wait()
    except OSError:
        return ""
    out, size, skip, per_file = [], 0, False, 0
    for line in raw.splitlines():
        if line.startswith("diff --git"):
            path = line.split(" b/", 1)[-1]
            skip, per_file = bool(NOISE.search(path)), 0
            if not skip:
                out.append(f"@ {path}")
                size += len(path) + 3
        elif skip or line.startswith(("+++", "---", "index ", "@@", "new file", "deleted file", "similarity",
                                      "rename ", "Binary ", "old mode", "new mode")):
            continue
        elif line[:1] in "+-" and line[1:].strip() and per_file < 12:
            text = line[:1] + " " + line[1:].strip()[:160]
            out.append(text)
            size += len(text) + 1
            per_file += 1
        if size >= limit:
            out.append("…")
            break
    return "\n".join(out) if any(l[:1] in "+-" for l in out) else ""


def find_tickets(text, keys=None, azure=False):
    out = []
    for key, num in TICKET.findall(text or ""):
        if (keys and key in keys) or (not keys and key not in NOT_KEYS):
            out.append(f"{key}-{num}")
    if azure:  # Azure Boards work items are referenced as #123 / AB#123
        out += [f"#{n}" for n in re.findall(r"(?<![\w&])(?:AB)?#(\d{1,7})\b", text or "")]
    return sorted(set(out))


def collect(cfg, store, since):
    fmt = "%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%P%x1f%s%x1f%b%x1f"
    diff_chars = cfg["senses"]["git"].get("diff_chars", 700)
    for proj in cfg["projects"]:
        azure = proj.get("provider") == "azure_devops"
        keys = set(proj.get("ticket_keys") or [])
        raw = git(proj["repo"], "log", "--all", f"--since={since}", f"--pretty=format:{fmt}",
                  "--numstat", timeout=600)
        for rec in raw.split("\x1e")[1:]:
            f = rec.split("\x1f")
            if len(f) < 8:
                continue
            sha, name, email, when, parents, subject, body, stat = f[:8]
            files, adds, dels = [], 0, 0
            for line in stat.strip().splitlines():
                cols = line.split("\t")
                if len(cols) == 3:
                    adds += int(cols[0]) if cols[0].isdigit() else 0
                    dels += int(cols[1]) if cols[1].isdigit() else 0
                    files.append(cols[2])
            text = f"{subject}\n{body}"
            pr = next((int(m.group(1)) for p in PR_PATTERNS for m in [p.search(subject)] if m), None)
            tickets = find_tickets(text, keys, azure)
            if azure and pr:
                tickets = [t for t in tickets if t != f"#{pr}"]
            uid = f"git:{proj['name']}:{sha}"
            diff = ""
            if (diff_chars and files and len(files) <= 25 and adds + dels <= 1500
                    and not store.one("select 1 x from signals where uid=?", (uid,))):
                diff = diff_excerpt(proj["repo"], sha, diff_chars)
            yield {
                "uid": uid, "source": "git",
                "kind": "merge" if len(parents.split()) > 1 else "commit",
                "ts": when, "project": proj["name"], "actor": name, "actor_email": email,
                "title": clip(subject, 300), "body": clip(body, 1200),
                "refs": {"repo": proj["name"], "sha": sha[:10], "tickets": tickets, "pr": pr,
                         "files": files[:40],
                         "modules": sorted({module_of(p) for p in files if not p.startswith(".myelint/")})[:12],
                         "adds": adds, "dels": dels, "diff": diff},
            }
