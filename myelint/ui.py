"""Small terminal helpers: colour when it is a real terminal, plain text otherwise (and with NO_COLOR)."""
import os
import sys


def _on():
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def _wrap(code):
    return lambda text: f"\033[{code}m{text}\033[0m" if _on() else str(text)


bold, dim = _wrap("1"), _wrap("2")
red, green, yellow, cyan = _wrap("31"), _wrap("32"), _wrap("33"), _wrap("36")


def bar(score, width=10):
    """62 -> '██████░░░░' so a score reads at a glance."""
    full = max(0, min(width, round((score or 0) / 100 * width)))
    return "█" * full + "░" * (width - full)
