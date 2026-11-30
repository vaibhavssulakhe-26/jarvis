"""Hermes CLI fallback brain for Jarvis.

Phase 1 reliability: when Groq/OpenRouter are rate limited, Jarvis can ask the
local Hermes agent (one-shot) instead of falling straight to a small local LLM.
The Hermes CLI is called as a child process; no Jarvis code is imported into it.
"""
import json
import os
import re
import shutil
import subprocess

from ..core import config

_MARK = "☤ Hermes"
_BIN = shutil.which("hermes") or os.path.expanduser("~/.local/bin/hermes")


def enabled():
    return config.get("HERMES", "on").lower() not in ("off", "0", "false", "no")


def available():
    return bool(_BIN) and os.path.exists(_BIN)


def _timeout():
    try:
        return max(10, int(config.get("HERMES_TIMEOUT", "60") or 60))
    except ValueError:
        return 60


def _prompt(messages, want_json):
    lines = []
    for m in messages or []:
        role = str(m.get("role") or "user")
        content = str(m.get("content") or "")
        lines.append(f"{role}: {content}")
    text = "\n".join(lines)
    if want_json:
        text += "\n\nReturn ONLY a JSON object, with no prose and no markdown fences."
    return text


def _extract(stdout):
    lines = (stdout or "").splitlines()
    start = next((i for i, line in enumerate(lines) if _MARK in line), None)
    if start is None:
        return (stdout or "").strip()
    out = []
    for line in lines[start + 1:]:
        stripped = line.strip()
        if stripped.startswith("Resume this session") or (stripped and set(stripped) <= set("─- ")):
            break
        out.append(line)
    return "\n".join(out).strip()


def _json_only(text):
    t = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.I)
    t = re.sub(r"\s*```\s*$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        candidate = t[i:j + 1]
        try:
            json.loads(candidate)
            return candidate
        except ValueError:
            pass
    return None


def ask(messages, max_tokens=None, want_json=False):
    """Return reply text, or None. `max_tokens` is accepted for interface parity."""
    if not enabled() or not available():
        return None
    try:
        proc = subprocess.run(
            [_BIN, "chat", "-q", _prompt(messages, want_json), "--oneshot", "--format", "text"],
            capture_output=True, text=True, timeout=_timeout(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    text = _extract(proc.stdout)
    if not text:
        return None
    if want_json:
        text = _json_only(text) or text
    return text
