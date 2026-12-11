"""A tiny message bus so the window can show what Jarvis hears and says."""
from ..core.errors import swallowed

listeners = []
level = 0.0
out_level = 0.0
via = ["spoken"]
typed_turn = [False]
hearing = False
mic = {"floor": 0.0, "thr": 0.0, "mode": "normal", "vad": ""}


def emit(kind, text):
    if kind == "you":
        typed_turn[0] = via[0] == "typed"
    if kind in ("route", "provider"):
        from .. import traces
        traces.note(**{kind: str(text)})
    for fn in list(listeners):
        try:
            fn(kind, str(text))
        except Exception as exc:
            swallowed("actions.events.emit", exc)


def set_level(value):
    global level
    level = value


def set_out_level(value):
    global out_level
    out_level = value


busy = {}


def agent_start(group):
    busy[group] = busy.get(group, 0) + 1


def agent_end(group):
    busy[group] = max(0, busy.get(group, 0) - 1)
