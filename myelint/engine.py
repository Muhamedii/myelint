"""The thinking engine: Claude Code in headless mode with every tool disabled.

Myelint pipes a prompt in and reads JSON out. Claude cannot read files, run commands
or reach the network during a sleep cycle; the only thing it can do is answer.
"""
import json
import os
import re
import shutil
import subprocess
import time

from . import config


class EngineError(RuntimeError):
    pass


def command(cfg):
    cmd = list(cfg["engine"]["command"])
    if cfg["engine"].get("model"):
        cmd += ["--model", cfg["engine"]["model"]]
    return cmd


def available(cfg) -> bool:
    if os.environ.get("MYELINT_ENGINE") == "offline":
        return False
    exe = command(cfg)[0]
    return bool(shutil.which(exe) or os.path.isfile(exe))


def investigator(cfg):
    cmd = list(cfg["engine"]["investigate"])
    if cfg["engine"].get("model"):
        cmd += ["--model", cfg["engine"]["model"]]
    return cmd


def browser(cfg):
    cmd = list(cfg["engine"]["browse"])
    if cfg["engine"].get("model"):
        cmd += ["--model", cfg["engine"]["model"]]
    return cmd


def record(prompt: str) -> None:
    """Keep a copy of what was sent, in ~/.myelint/outbox (newest 60)."""
    try:
        box = config.home() / "outbox"
        box.mkdir(exist_ok=True)
        m = re.match(r"TASK: (\w+)", prompt)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        (box / f"{stamp}-{m.group(1) if m else 'prompt'}.txt").write_text(prompt, encoding="utf-8")
        for old in sorted(box.glob("*.txt"))[:-60]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def ask(cfg, prompt: str, use=None, cwd=None) -> str:
    record(prompt)
    cmd = list(use) if use else command(cfg)
    cmd[0] = shutil.which(cmd[0]) or cmd[0]
    try:
        # cwd is the brain folder, so no project's CLAUDE.md is pulled into the run
        out = subprocess.run(cmd, input=prompt.encode("utf-8"), capture_output=True,
                             timeout=cfg["engine"]["timeout"], cwd=str(cwd or config.home()))
    except subprocess.TimeoutExpired as e:
        raise EngineError("engine timed out") from e
    except OSError as e:
        raise EngineError(f"could not start engine: {e}") from e
    text = out.stdout.decode("utf-8", "replace").strip()
    if out.returncode != 0 and not text:
        raise EngineError(out.stderr.decode("utf-8", "replace").strip()[:400] or f"engine exit {out.returncode}")
    try:  # --output-format json wraps the answer: {"result": "...", "is_error": false, ...}
        env = json.loads(text)
        if isinstance(env, dict) and "result" in env:
            if env.get("is_error"):
                raise EngineError(str(env["result"])[:400])
            return str(env["result"])
    except json.JSONDecodeError:
        pass
    return text


def extract_json(text: str) -> dict:
    """Pull the JSON object out of an answer, tolerating code fences and stray prose."""
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start:i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        pass
                    break
        start = text.find("{", start + 1)
    raise EngineError("engine did not return JSON")


def ask_json(cfg, prompt: str) -> dict:
    return extract_json(ask(cfg, prompt))
