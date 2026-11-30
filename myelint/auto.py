"""Autonomy: one hourly job ('myelint tick') registered with the OS scheduler.

tick = sense now; and once a day after sleep.time, sleep (deep sleep once a week).
An hourly tick instead of a fixed 18:30 job means a laptop that was closed at 18:30
simply catches up the next time it is awake.
"""
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "com.myelint.tick"
TASK = "Myelint tick"
MARK = "# myelint-tick"


SERVER = "myelint"


def _cmd():
    return [sys.executable, "-m", "myelint", "tick"]


def _env_path():
    return os.environ.get("PATH", "")


def run_env() -> dict:
    """Environment a background run needs to find this brain and this code."""
    env = {}
    if os.environ.get("MYELINT_HOME"):
        env["MYELINT_HOME"] = os.environ["MYELINT_HOME"]
    src = Path(__file__).resolve().parent.parent
    if (src / "pyproject.toml").exists():  # running from a source checkout, not pip-installed
        env["PYTHONPATH"] = str(src)
    return env


def claude_on() -> str:
    """Register the brain as an MCP server in Claude Code, for every project (user scope)."""
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("Claude Code not found on PATH")
    subprocess.run([exe, "mcp", "remove", "--scope", "user", SERVER], capture_output=True, timeout=60)
    env = [x for k, v in run_env().items() for x in ("-e", f"{k}={v}")]
    out = subprocess.run([exe, "mcp", "add", "--scope", "user", SERVER, *env, "--",
                          sys.executable, "-m", "myelint", "mcp"], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip()[:300])
    return "Claude Code can now ask the brain (MCP server registered for all your projects)"


def claude_off() -> str:
    exe = shutil.which("claude")
    if exe:
        subprocess.run([exe, "mcp", "remove", "--scope", "user", SERVER], capture_output=True, timeout=60)
    return "MCP server removed from Claude Code"


def claude_status() -> bool:
    exe = shutil.which("claude")
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "mcp", "get", SERVER], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0


def spawn_cortex(idle_minutes=30) -> None:
    """Open the view in the background; it shuts itself down after a quiet half hour."""
    kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL,
              "env": {**os.environ, **run_env()}}
    if platform.system() == "Windows":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([sys.executable, "-m", "myelint", "cortex", "--idle-minutes", str(idle_minutes)], **kwargs)


def on() -> str:
    system = platform.system()
    if system == "Darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        args = "".join(f"<string>{a}</string>" for a in _cmd())
        extra = "".join(f"<key>{k}</key><string>{v}</string>" for k, v in run_env().items())
        plist.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
            f"<key>Label</key><string>{LABEL}</string><key>ProgramArguments</key><array>{args}</array>"
            "<key>StartInterval</key><integer>3600</integer><key>RunAtLoad</key><true/>"
            f"<key>EnvironmentVariables</key><dict><key>PATH</key><string>{_env_path()}</string>{extra}</dict>"
            "<key>ProcessType</key><string>Background</string></dict></plist>\n", encoding="utf-8")
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        subprocess.run(["launchctl", "load", str(plist)], check=True, capture_output=True)
        return f"launchd agent installed ({plist})"
    if system == "Windows":
        pyw = Path(sys.executable).with_name("pythonw.exe")  # no console window popping up
        exe = str(pyw if pyw.exists() else sys.executable)
        subprocess.run(["schtasks", "/Create", "/F", "/SC", "HOURLY", "/TN", TASK,
                        "/TR", f'"{exe}" -m myelint tick'], check=True, capture_output=True)
        return f'Task Scheduler task "{TASK}" installed'
    if not shutil.which("crontab"):
        raise RuntimeError("crontab not found; run `myelint tick` hourly from your own scheduler")
    current = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
    lines = [l for l in current.splitlines() if MARK not in l]
    env = "".join(f"{k}={v} " for k, v in run_env().items())
    lines.append(f"7 * * * * {env}PATH={_env_path()} {' '.join(_cmd())} >/dev/null 2>&1 {MARK}")
    subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)
    return "cron entry installed (hourly)"


def off() -> str:
    system = platform.system()
    if system == "Darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        plist.unlink(missing_ok=True)
    elif system == "Windows":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True)
    elif shutil.which("crontab"):
        current = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        lines = [l for l in current.splitlines() if MARK not in l]
        subprocess.run(["crontab", "-"], input="\n".join(lines) + ("\n" if lines else ""), text=True)
    return "scheduler entry removed"


def status() -> bool:
    system = platform.system()
    if system == "Darwin":
        return (Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist").exists()
    if system == "Windows":
        return subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True).returncode == 0
    if shutil.which("crontab"):
        return MARK in subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
    return False


def notify(title: str, text: str) -> None:
    """Best-effort desktop notification; silently does nothing if the OS has no way."""
    system = platform.system()
    try:
        if system == "Darwin":
            esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
            subprocess.run(["osascript", "-e", f'display notification "{esc(text)}" with title "{esc(title)}"'],
                           capture_output=True, timeout=10)
        elif system == "Windows":
            ps = ("Add-Type -AssemblyName System.Windows.Forms;"
                  "$n=New-Object System.Windows.Forms.NotifyIcon;"
                  "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
                  "$n.ShowBalloonTip(8000,$env:MYELINT_T,$env:MYELINT_B,'Info');Start-Sleep 9;$n.Dispose()")
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                             env={**os.environ, "MYELINT_T": title, "MYELINT_B": text})
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", title, text], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass
