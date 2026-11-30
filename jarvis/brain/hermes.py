"""Hermes CLI fallback brain. When the cloud brains are limited, the local `hermes` command can answer one request instead of going straight to the
small local model. It is a child process that gets only redacted, bounded text; no Jarvis code runs inside it. Off unless HERMES is on."""
import json
import os
import re
import shutil
import signal
import subprocess
import time

from .. import redact
from ..core import config

_MARK = "☤ Hermes"
_BIN = shutil.which("hermes") or os.path.expanduser("~/.local/bin/hermes")
DEFAULT_TIMEOUT, MIN_TIMEOUT, MAX_TIMEOUT = 12, 2, 60
DEFAULT_CHARS = 6000


def enabled():
    return config.get("HERMES", "off").lower() in ("on", "1", "true", "yes")


def available():
    return bool(_BIN) and os.path.exists(_BIN)


def _timeout(deadline=None):
    """Seconds this call may take: the setting, cut to what is left of the request's monotonic deadline."""
    limit = float(config.safe_int("HERMES_TIMEOUT", DEFAULT_TIMEOUT, MIN_TIMEOUT, MAX_TIMEOUT))
    if deadline is not None:
        limit = min(limit, deadline - time.monotonic())
    return limit


def bound(messages):
    """The messages with addresses, numbers and keys masked, and the total length cut to HERMES_MAX_CHARS (the newest text is kept)."""
    cap = config.safe_int("HERMES_MAX_CHARS", DEFAULT_CHARS, 500, 50000)
    out = [{"role": str(m.get("role") or "user"), "content": redact.mask(m.get("content") if isinstance(m.get("content"), str) else "")} for m in messages or []]
    total = sum(len(m["content"]) for m in out)
    for m in out:
        if total <= cap:
            break
        cut = min(len(m["content"]), total - cap)
        m["content"] = m["content"][cut:]
        total -= cut
    return out


def _prompt(messages, want_json):
    text = "\n".join(f"{m.get('role') or 'user'}: {m.get('content') or ''}" for m in messages or [])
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


def _run(argv, timeout):
    """Run the command in its own process group and kill the whole group when the time is up. Returns (returncode, stdout) or None on timeout."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.communicate()
        return None
    return proc.returncode, out


def ask(messages, max_tokens=None, want_json=False, deadline=None):
    """Reply text, or None. `max_tokens` is accepted for interface parity; the prompt is expected to be bound() already."""
    if not enabled() or not available():
        return None
    timeout = _timeout(deadline)
    if timeout <= 0:
        return None
    try:
        result = _run([_BIN, "chat", "-q", _prompt(messages, want_json), "--oneshot", "--format", "text"], timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if result is None or result[0] != 0:
        return None
    text = _extract(result[1])
    if not text:
        return None
    if want_json:
        text = _json_only(text) or text
    return text
