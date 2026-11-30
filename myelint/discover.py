"""Auto-detect: find git repos, work out where they are hosted and which ticket keys they use."""
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

SKIP = {"node_modules", ".venv", "venv", "bin", "obj", "dist", "build", "target", ".cache",
        "Library", "AppData", ".npm", ".nuget", ".cargo", "vendor", "__pycache__", ".Trash"}
TICKET = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9})-(\d{1,6})(?![A-Za-z0-9])")
NOT_KEYS = {"UTF", "SHA", "ISO", "HTTP", "TLS", "SSL", "RFC", "CVE", "MD", "UTC", "GMT", "COVID",
            "X86", "ARM", "AES", "RSA", "BASE", "WIN", "NET", "CP", "PEP", "ES", "IPV", "OAUTH",
            "ECMA", "IEEE", "TS", "JS", "V", "RC", "ALPHA", "BETA", "GPT", "HS", "RS", "PKCS"}


def git(repo, *args, timeout=120) -> str:
    try:
        out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=timeout)
        return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def find_repos(roots, max_depth=4):
    found = []
    for root in roots:
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            continue
        stack = [(root, 0)]
        while stack:
            path, depth = stack.pop()
            try:
                names = [e.name for e in os.scandir(path) if e.is_dir(follow_symlinks=False) or e.name == ".git"]
            except OSError:
                continue
            if ".git" in names:
                found.append(path)
                continue  # do not descend into a repo
            if depth >= max_depth:
                continue
            for name in names:
                if name in SKIP or name.startswith("."):
                    continue
                stack.append((path / name, depth + 1))
    return sorted(set(found))


def parse_remote(url: str) -> dict:
    """Return {provider, ...ids} for a git remote URL."""
    url = url.strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(?:\.git)?/?$", url)
    if m:
        return {"provider": "github", "github": f"{m.group(1)}/{m.group(2)}"}
    m = re.search(r"dev\.azure\.com[:/](?:v3/)?([^/]+)/([^/]+)/(?:_git/)?([^/\s]+?)/?$", url)
    if m:
        return {"provider": "azure_devops",
                "azure": {"org": m.group(1), "project": m.group(2), "repo": m.group(3)}}
    m = re.search(r"([^/@.]+)\.visualstudio\.com(?::v3)?/(?:DefaultCollection/)?([^/]+)/_git/([^/\s]+?)/?$", url)
    if m:
        return {"provider": "azure_devops",
                "azure": {"org": m.group(1), "project": m.group(2), "repo": m.group(3)}}
    if "gitlab" in url:
        return {"provider": "gitlab"}
    if "bitbucket" in url:
        return {"provider": "bitbucket"}
    return {"provider": "git"}


def ticket_keys(repo, min_hits=3):
    text = git(repo, "log", "--all", "-n", "1500", "--pretty=%s%n%D") + git(repo, "branch", "-a")
    hits = Counter(k for k, _ in TICKET.findall(text) if k not in NOT_KEYS)
    return [k for k, n in hits.most_common(6) if n >= min_hits]


def identity(repos):
    names, emails = Counter(), Counter()
    for scope in ([None] + list(repos)):
        for key, bag in (("user.name", names), ("user.email", emails)):
            try:
                cmd = ["git", "config", "--global", key] if scope is None else ["git", "-C", str(scope), "config", key]
                val = subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                val = ""
            if val:
                bag[val] += 1
    return {"name": names.most_common(1)[0][0] if names else "",
            "emails": sorted({e.lower() for e in emails}), "aliases": sorted(names)}


USUAL = ("code", "Code", "src", "dev", "Dev", "projects", "Projects", "repos", "Repos", "work", "Work",
         "git", "workspace", "Workspace", "source/repos", "Documents/GitHub", "Developer")


def roots_for(paths, cwd=None):
    """Where to look, without asking. Returns (folders, guessed).

    Folders you name win. Otherwise the repo you are standing in, or the folder you are in if it
    holds repos, or the usual places people keep code. `guessed` is true only for the last case.
    """
    if paths:
        return [str(Path(p).expanduser()) for p in paths], False
    cwd = Path(cwd or os.getcwd())
    top = git(cwd, "rev-parse", "--show-toplevel").strip()
    if top:
        return [top], False
    if cwd != Path.home() and find_repos([cwd], max_depth=2):
        return [str(cwd)], False
    return [str(Path.home() / d) for d in USUAL if (Path.home() / d).is_dir()], True


def mine_only(repos, me, limit=20):
    """From a guessed folder, keep the repos you have committed to, most recently active first."""
    if not me["emails"]:
        return repos[:limit]
    kept = []
    for r in repos:
        who = [f"--author={e}" for e in me["emails"]]
        if git(r["repo"], "log", "--all", "-1", "--format=%H", *who).strip():
            kept.append(r)
    kept.sort(key=lambda r: git(r["repo"], "log", "--all", "-1", "--format=%cI").strip(), reverse=True)
    return kept[:limit]


def born(repo) -> str:
    """The date of the first commit: where the project's story starts."""
    days = git(repo, "log", "--all", "--max-parents=0", "--format=%cs").split()
    return min(days) if days else ""


def describe(repo) -> dict:
    remote = git(repo, "remote", "get-url", "origin").strip()
    info = {"name": Path(repo).name, "repo": str(repo), "remote": remote,
            "ticket_keys": ticket_keys(repo)}
    info.update(parse_remote(remote))
    count = git(repo, "rev-list", "--count", "--all").strip()
    info["commits"] = int(count) if count.isdigit() else 0
    info["born"] = born(repo)
    return info


def scan(roots):
    repos = [describe(r) for r in find_repos(roots)]
    repos = [r for r in repos if r["commits"]]
    seen = Counter(r["name"] for r in repos)
    for r in repos:  # two repos with the same folder name: disambiguate with the parent folder
        if seen[r["name"]] > 1:
            r["name"] = f"{Path(r['repo']).parent.name}/{r['name']}"
    return repos, identity([r["repo"] for r in repos])
