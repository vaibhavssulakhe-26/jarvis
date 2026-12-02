import threading
import time


class ToolError(Exception):
    """An error with a message that is safe to speak."""


class Ask(ToolError):
    """A question for the user because a detail is missing. It is not a failure and is never reported as one."""


QUIET_SECONDS = 60
_lock = threading.Lock()
_swallowed = {}
_swallowed_at = {}


def swallowed(where, exc, every=QUIET_SECONDS):
    """For a handler that carries on on purpose: count it and print one short line with the exception type (never its text, which can hold a path or a
    key), at most once every `every` seconds for each place. `counts()` says how often each place has been hit."""
    now = time.time()
    with _lock:
        _swallowed[where] = _swallowed.get(where, 0) + 1
        due = now - _swallowed_at.get(where, 0.0) >= every
        if due:
            _swallowed_at[where] = now
        n = _swallowed[where]
    if due:
        print(f"  ({where}: {type(exc).__name__}, carried on; {n} so far)")
    return n


def counts():
    with _lock:
        return dict(_swallowed)
