"""Hands-free call mode ("Jarvis call").

A call starts only from an explicit action: the Call button or a spoken or typed "start a call". While it runs the ears take each utterance
without the wake word, replies are one to three short conversational sentences, speaking over Jarvis cuts it off (the echo gate's barge-in), and the
call ends by itself after CALL_SILENCE_SECONDS (20) with nothing said by either side. Ending releases everything the call changed: it stops the
speech, clears the listening state, restores the mic pause it found, and turns the forced captions off. Nothing here writes audio anywhere; the
recording buffers live in memory and are dropped after each turn.
"""
import threading
import time

from ..actions import events
from ..core import config, lang, persona, state
from . import captions

EXPLICIT = ("button", "voice", "typed")
SENTENCES = 3
TURNS = 3
TURN_CHARS = 100
TOKENS = 140
PROMPT_TOKENS = 380
LOW_RAM_GB = 4
SCENARIOS = {
    "casual": ("Casual chat", "This is a relaxed voice call between friends. Keep it light and natural, and ask a short follow-up now and then."),
    "english": ("English practice", "This is a spoken English practice call. Answer the topic briefly, then if the user's English had a clear mistake, "
                                    "give one gentle correction in a friendly way, with the corrected sentence. Never lecture."),
    "character": ("Playful character", "This is a playful call. Stay in a light, cheeky character, funny but never mean, and never insult the user."),
}
DEFAULT_SCENARIO = "casual"
_state = {"active": False, "muted": False, "scenario": DEFAULT_SCENARIO, "last": 0.0, "started": 0.0, "was_paused": False, "reason": "", "turns": 0}
_lock = threading.RLock()
_watch = {"thread": None, "stop": threading.Event()}
hooks = []


def active():
    return _state["active"]


def mic_muted():
    return _state["active"] and _state["muted"]


def listening():
    """True while a call is taking utterances without the wake word."""
    return _state["active"] and not _state["muted"]


def scenario():
    return _state["scenario"]


def silence_seconds():
    return config.safe_int("CALL_SILENCE_SECONDS", 20, 5, 600)


def touch(now=None):
    _state["last"] = now if now is not None else time.time()


def start(source, scenario_key=None):
    """Begin a call. `source` must name an explicit action (button, voice or typed); anything else is refused, so nothing ambient can open the mic."""
    if source not in EXPLICIT:
        raise ValueError("a call starts only from the Call button or a request to start one")
    with _lock:
        if _state["active"]:
            return False
        key = scenario_key if scenario_key in SCENARIOS else DEFAULT_SCENARIO
        _state.update(active=True, muted=False, scenario=key, started=time.time(), last=time.time(), reason="", turns=0,
                      was_paused=bool(state.read()["paused"]))
        state.update(paused=False)
        captions.forced[0] = True
        _watch["stop"] = threading.Event()
        thread = threading.Thread(target=_loop, args=(_watch["stop"],), daemon=True)
        _watch["thread"] = thread
        thread.start()
    events.emit("call", "start")
    return True


def set_scenario(key):
    if key not in SCENARIOS:
        raise ValueError(key)
    _state["scenario"] = key
    return SCENARIOS[key][0]


def set_muted(on):
    if not _state["active"]:
        return False
    _state["muted"] = bool(on)
    touch()
    events.emit("call", "mute" if on else "unmute")
    return _state["muted"]


def end(reason="ended"):
    """Hang up. Safe to call twice. Returns True when a call was running."""
    with _lock:
        if not _state["active"]:
            return False
        _state.update(active=False, muted=False, reason=reason)
        _watch["stop"].set()
        captions.forced[0] = False
        was_paused = _state["was_paused"]
    try:
        from . import voice
        voice.stop()
    except Exception as exc:
        from ..core.errors import swallowed
        swallowed("voice.call.end", exc)
    if was_paused:
        state.update(paused=True)
    for fn in list(hooks):
        try:
            fn(reason)
        except Exception as exc:
            from ..core.errors import swallowed
            swallowed("voice.call.hook", exc)
    events.emit("call", "end:" + reason)
    return True


def check(now=None, busy=False):
    """The silence rule: true (and the call ends) when nothing has happened for CALL_SILENCE_SECONDS. `busy` means Jarvis is speaking or the user is
    mid-sentence, which counts as activity."""
    if not _state["active"]:
        return False
    now = now if now is not None else time.time()
    if busy:
        touch(now)
        return False
    if now - _state["last"] >= silence_seconds():
        end("silence")
        return True
    return False


def _busy():
    try:
        from . import voice
        return voice.SPEAKING.is_set() or bool(events.hearing)
    except Exception:
        return False


def _loop(stop):
    while not stop.wait(1.0):
        if check(busy=_busy()):
            return


def note_turn():
    _state["turns"] += 1
    touch()


def remaining(now=None):
    """Seconds until the silence timeout, for the call view."""
    if not _state["active"]:
        return 0.0
    now = now if now is not None else time.time()
    return max(0.0, silence_seconds() - (now - _state["last"]))


def system_prompt(text=""):
    """The whole system text of a call turn: the short persona, the scenario, the reply rule and the language line. Kept near 150 tokens."""
    label, line = SCENARIOS[_state["scenario"]]
    rule = (f"This is a live voice call. Answer in one to {SENTENCES} short spoken sentences, plain words, no lists, no markdown. "
            "Light humour is fine at the level above, never rude, never an insult.")
    return " ".join(p for p in (persona.prompt(text, "short"), line, rule, lang.reply_hint(text)) if p)


def prefers_local():
    """In cloud-first mode, a low-memory laptop answers call turns with the small local model; local-first already does."""
    from ..brain import brain
    free = brain._free_gb()
    return free is not None and free < config.safe_int("CALL_LOW_RAM_GB", LOW_RAM_GB, 1, 64)
