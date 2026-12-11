"""Hands-free call mode ("Jarvis call").

A call starts only from an explicit action: the Call button or a spoken or typed "start a call". While it runs the ears take each utterance
without the wake word, replies are one to three short conversational sentences, speaking over Jarvis cuts it off (the echo gate's barge-in), and the
call ends by itself after CALL_SILENCE_SECONDS (20) with nothing said by either side. Ending releases everything the call changed: it stops the
speech, clears the listening state, restores the mic pause it found, and turns the forced captions off. Nothing here writes audio anywhere; the
recording buffers live in memory and are dropped after each turn.
"""
import difflib
import re
import threading
import time
from collections import deque

from ..actions import events
from ..core import config, lang, state
from . import captions

EXPLICIT = ("button", "voice", "typed")
SENTENCES = 3
TURNS = 3
TURN_CHARS = 100
TOKENS = 140
PROMPT_TOKENS = 380
SPOKEN_KEEP = 6
ECHO_RATIO = 0.72
PHANTOMS = {"hello", "hello there", "hi", "hi there", "hey", "you", "thank you", "thanks", "bye", "oh", "okay thank you"}
SHORT_OK = {"yes", "yeah", "yep", "no", "nope", "okay", "ok", "sure", "right", "wow", "really", "why", "what", "stop", "continue", "go on", "more", "again"}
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
_spoken = deque(maxlen=SPOKEN_KEEP)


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
        _spoken.clear()
        _watch["stop"] = threading.Event()
        thread = threading.Thread(target=_loop, args=(_watch["stop"],), daemon=True)
        _watch["thread"] = thread
        thread.start()
    from . import filler
    filler.warm()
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
        _spoken.clear()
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
    """The whole system text of a call turn: the call persona, the scenario line and the language line."""
    _, line = SCENARIOS[_state["scenario"]]
    name = f" Call them {config.PET_NAME}." if config.PET_NAME else ""
    return " ".join(p for p in (VOICE_PERSONA.format(n=SENTENCES) + name, line, lang.reply_hint(text)) if p)


VOICE_PERSONA = ("You are Jarvis on a live voice call, talking like a quick-witted friend, not a help desk. React to how they sound first (pleased, "
                 "annoyed, tired) in a few words, then answer in one to {n} short spoken sentences with a dry joke when it fits. "
                 "Often end with one small follow-up question about them. Never say I'm listening, How can I help, As an AI or Certainly. "
                 "Gentle, no jokes, when they are stressed or it is about health, family or money; teasing is fine, never an insult. "
                 "No lists, markdown, tool talk or symbols.")

COMMAND = re.compile(
    r"^(?:(?:hey |ok |okay |so |and |then |please |jarvis |can you |could you |would you |will you |i want you to |go ahead and )*)"
    r"(?:end (?:the |this )?call|hang up|play|pause|resume|stop|next|skip|open|close|launch|set|remind|cancel|delete|search|google|look up|find|turn|switch|toggle|mute|unmute|"
    r"volume|louder|quieter|brightness|send|text|message|email|call|create|make|build|write|draft|start|add|save|take|screenshot|schedule|show|read|"
    r"translate|summari[sz]e|what(?:'s| is) (?:my|the) (?:battery|time|date|volume|weather|temperature|schedule|agenda)|"
    r"battery (?:status|level)|how(?:'s| is) my (?:system|battery)|what time|what(?:'s| is) on my (?:calendar|screen)|"
    r"(?:is|will) it (?:going to )?rain)\b", re.I)


def is_command(text):
    """True when the utterance clearly starts with a request to do something. Everything else in a call is conversation, so a sentence that only
    mentions the battery never reaches the tool router."""
    return bool(COMMAND.match(" ".join(str(text).lower().split())))


def cloud_ok():
    """The fast cloud model can take a call turn right now: a Groq key, not offline, under its caps, not rate limited."""
    from ..brain import brain
    return not config.offline() and not brain._unusable("groq", time.time())


def said(sentence):
    """Remember a sentence Jarvis just spoke, so the ears can recognise it when the microphone hears it back."""
    clean = _norm(sentence)
    if clean:
        _spoken.append(clean)


def _norm(text):
    return " ".join(re.findall(r"[\w']+", str(text).lower()))


def echo_of_self(text):
    """True when the transcript is (part of) one of Jarvis's last spoken sentences: a close fuzzy match, or every word of a longer clip found in it."""
    mine = _norm(text)
    if not mine:
        return False
    words = mine.split()
    for said_ in _spoken:
        if difflib.SequenceMatcher(None, mine, said_).ratio() >= ECHO_RATIO:
            return True
        if len(words) >= 3 and mine in said_:
            return True
        if len(words) >= 4 and sum(w in said_.split() for w in words) / len(words) >= 0.85:
            return True
    return False


def reject(text):
    """Why a call transcript is not taken, or '': Jarvis's own voice, a known silence phantom, or too short to be a real turn."""
    mine = _norm(text)
    if mine in PHANTOMS:
        return "silence phantom"
    if echo_of_self(text):
        return "echo of Jarvis"
    if len(mine.split()) < 2 and mine not in SHORT_OK:
        return "too short to trust"
    return ""


def filler_on():
    from . import voices
    return bool(voices.read_settings().get("call_filler", True))


def set_filler(on):
    from . import voices
    data = voices.read_settings()
    data["call_filler"] = bool(on)
    voices.write_settings(data)
