"""Config and secrets. Everything lives in one folder (default ~/.myelint)."""
import copy
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

DEFAULT = {
    "version": 1,
    "me": {"name": "", "emails": [], "aliases": []},
    "since_days": 0,      # 0 = from the first commit; a number limits how far back the code history is read
    "remote_days": 365,   # pull requests and tickets: how far back the first run reads
    "projects": [],  # {name, repo, provider, github, azure, ticket_keys}
    "senses": {
        "git": {"enabled": True, "diff_chars": 700},  # 0 = commit messages only
        "github": {"enabled": False, "reviews_for": 150, "api": "https://api.github.com"},
        # via "api" needs a token. via "chrome" needs none: Claude Code reads the tickets in your own
        # logged-in Chrome (Claude in Chrome extension), read-only, at most once a day.
        "jira": {"enabled": False, "base_url": "", "email": "", "scope": "mine", "via": "api", "browse_max": 12},
        "azure_devops": {"enabled": False, "base_url": "https://dev.azure.com"},
        "screen": {"enabled": False, "url": "http://localhost:3030",
                   "ignore_apps": ["1Password", "Bitwarden", "KeePassXC", "Keychain Access"],
                   "retain_days": 14},
    },
    "engine": {
        # The browser reader (only for `connect jira --browser`): Claude Code driving your Chrome with
        # nothing but tools that look. It cannot click, type, submit or run scripts.
        "browse": ["claude", "-p", "--chrome", "--allowedTools",
                   "mcp__claude-in-chrome__tabs_context_mcp,mcp__claude-in-chrome__tabs_create_mcp,"
                   "mcp__claude-in-chrome__navigate,mcp__claude-in-chrome__get_page_text,"
                   "mcp__claude-in-chrome__read_page,mcp__claude-in-chrome__tabs_close_mcp",
                   "--output-format", "json", "--no-session-persistence"],
        # Claude Code, headless, with every tool switched off: it can only read
        # the prompt and answer. It cannot touch files, the shell or the network.
        "command": ["claude", "-p", "--tools", "", "--output-format", "json",
                    "--strict-mcp-config", "--no-session-persistence"],
        # The investigator: the same Claude Code, allowed to read (and only read) the repo it is
        # started in. Restricted mode removes the shell and network and confines file tools.
        "investigate": ["claude", "-p", "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob",
                        "--restricted", "--output-format", "json", "--strict-mcp-config",
                        "--no-session-persistence"],
        "model": "",
        "timeout": 900,
    },
    "sleep": {"time": "18:30", "deep_day": 4, "half_life_days": 30,
              "max_chars": 60000, "max_batches": 40, "on_pulse": "notify",
              "investigate": 2,   # open items checked against the code per night (0 = never)
              "recent_days": 90,  # work this recent is read first and tracked for open questions and promises
              "history": True},   # older history is read in the background, newest first, for facts and decisions
    "cortex": {"port": 4317},
    "paused": False,
}


def home() -> Path:
    p = Path(os.environ.get("MYELINT_HOME") or Path.home() / ".myelint")
    p.mkdir(parents=True, exist_ok=True)
    return p


class Busy(RuntimeError):
    pass


def busy() -> bool:
    """True while a sensing or sleeping run holds the lock (the view uses it to say 'still reading')."""
    path = home() / "run.lock"
    try:
        pid, started = (int(x) for x in path.read_text().split()[:2])
    except (OSError, ValueError):
        return False
    if time.time() - started > lock.STALE:
        return False
    if os.name == "posix":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
    return True


class lock:
    """Only one sensing/sleeping run at a time, so an hourly tick never overlaps a long first sleep."""

    STALE = 3 * 3600

    def __enter__(self):
        self.path = home() / "run.lock"
        for attempt in (1, 2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"{os.getpid()} {int(time.time())}".encode())
                os.close(fd)
                return self
            except FileExistsError:
                if attempt == 2 or not self._stale():
                    raise Busy("another Myelint run is in progress") from None
                self.path.unlink(missing_ok=True)
        return self

    def _stale(self):
        try:
            pid, started = (int(x) for x in self.path.read_text().split()[:2])
        except (OSError, ValueError):
            return True
        if time.time() - started > self.STALE:
            return True
        if os.name == "posix":  # the process that held it is gone (crash, reboot)
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
        return False

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)
        return False


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load() -> dict:
    cfg = copy.deepcopy(DEFAULT)
    f = home() / "config.json"
    if f.exists():
        _merge(cfg, json.loads(f.read_text(encoding="utf-8")))
    return cfg


def save(cfg: dict) -> None:
    (home() / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def exists() -> bool:
    return (home() / "config.json").exists()


# --- secrets: env var first, then ~/.myelint/secrets.json (chmod 600) ---------

ENV = {
    "github": ["MYELINT_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"],
    "jira": ["MYELINT_JIRA_TOKEN", "JIRA_TOKEN", "JIRA_API_TOKEN"],
    "azure_devops": ["MYELINT_AZURE_PAT", "AZURE_DEVOPS_PAT", "AZURE_DEVOPS_EXT_PAT"],
    "screen": ["SCREENPIPE_API_KEY", "SCREENPIPE_LOCAL_API_KEY"],
}


def secret(name: str) -> str:
    for var in ENV.get(name, []):
        if os.environ.get(var):
            return os.environ[var]
    f = home() / "secrets.json"
    if f.exists():
        val = json.loads(f.read_text(encoding="utf-8")).get(name)
        if val:
            return val
    if name == "github" and shutil.which("gh"):
        try:
            out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except Exception:
            pass
    return ""


def set_secret(name: str, value: str) -> None:
    f = home() / "secrets.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    data[name] = value
    f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
