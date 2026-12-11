"""Token and memory guards for the multi-agent team.

Cloud engines run on the owner's own provider plans (ChatGPT/Codex, Claude,
xAI, ...), so "never run out of tokens" in practice means: count today's
cloud calls, and when the cap is spent - or RAM is too low for safe cloud
subprocesses alongside everything else - skip ahead to the local Ollama
engine instead of failing. Ollama is never blocked. Lessons are compacted
(their own file is capped, oldest lines archived) so the feedback loop that
feeds agent prompts cannot grow without bound. Jarvis's brain budget
(ADVANCED_DAILY, brain/advanced.py) still governs ordinary cloud turns;
this guard governs team calls, which bypass the brain by design.
"""
import json
from pathlib import Path

from ..core import config

CLOUD = ("hermes", "claude", "codex", "grok", "opencode")
LESSON_KEEP = 500


def free_mb():
    """Available RAM in MB from /proc/meminfo, or None when it cannot be read."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def low_memory():
    """True when free RAM is under TEAM_MIN_FREE_MB (default 700)."""
    avail = free_mb()
    if avail is None:
        return False
    return avail < config.safe_int("TEAM_MIN_FREE_MB", 700, 50, 4000)


def _usage_path():
    return Path(config.DATA) / "team" / "usage.json"


def cloud_today():
    """Cloud engine calls the team made today (data/team/usage.json counters)."""
    try:
        usage = json.loads(_usage_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    import time
    today = time.strftime("%Y-%m-%d")
    total = 0
    for name in CLOUD:
        row = usage.get(name) or {}
        if row.get("day") == today:
            total += int(row.get("today_calls", 0))
    return total


def allowed(engine):
    """(ok, reason): may this engine be called right now? Ollama always may."""
    if engine == "ollama":
        return True, ""
    if low_memory():
        return False, f"low memory ({free_mb()} MB free)"
    cap = config.safe_int("TEAM_DAILY_CLOUD", 200, 0, 100000)
    if cap and cloud_today() >= cap:
        return False, f"team cloud cap reached today ({cap} calls)"
    return True, ""


def compact_lessons(keep=LESSON_KEEP):
    """Cap lessons.jsonl at `keep` lines; older lines move to lessons.archive.jsonl.

    Returns the number of lines archived. Never raises.
    """
    folder = Path(config.DATA) / "team"
    p = folder / "lessons.jsonl"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    if len(lines) <= keep:
        return 0
    cut = len(lines) - keep
    try:
        with (folder / "lessons.archive.jsonl").open("a", encoding="utf-8") as f:
            f.write("\n".join(lines[:cut]) + "\n")
        tmp = p.with_suffix(".tmp")
        tmp.write_text("\n".join(lines[cut:]) + "\n", encoding="utf-8")
        tmp.replace(p)
    except OSError:
        return 0
    return cut
