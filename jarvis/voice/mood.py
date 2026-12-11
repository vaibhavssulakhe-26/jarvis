"""Optional mood voices: calm, upbeat, stern or playful delivery. Off unless MOOD_VOICE is on (or the Settings switch is). A mood only changes how
a sentence is delivered, never its words: Piper gets small bounded changes to speed and noise, the cloud voice gets a style phrase through
`tts.style`. Nothing here can add words, so no mood can add profanity or an insult, and error text is never read out because the spoken part of
a failure is a separate short line (`brain.notice`).

The mood comes from, in this order: what the owner asked for this session ("talk excited", "be stern"), a rule on the sentence (an error line
is stern), then the persona preset's default.
"""
import re

from ..core import config, presets
from . import voices

MOODS = ("calm", "upbeat", "stern", "playful")
# length factor (above 1 is slower), Piper noise scale, Piper noise width. Piper's own defaults are about 0.667 and 0.8.
PIPER = {
    "calm": (1.08, 0.55, 0.70),
    "upbeat": (0.94, 0.78, 0.90),
    "stern": (1.03, 0.45, 0.50),
    "playful": (0.96, 0.80, 1.00),
}
BOUNDS = {"length": (0.85, 1.15), "noise": (0.30, 0.90), "noise_w": (0.30, 1.00)}
STYLE = {
    "calm": "calm and unhurried",
    "upbeat": "upbeat and energetic, but natural",
    "stern": "serious and firm, never harsh or angry",
    "playful": "playful and teasing, light and warm",
}
WORDS = {"calm": "calm", "relaxed": "calm", "upbeat": "upbeat", "excited": "upbeat", "happy": "upbeat", "cheerful": "upbeat",
         "stern": "stern", "serious": "stern", "strict": "stern", "playful": "playful", "cheeky": "playful", "fun": "playful"}
RESET_WORDS = ("normal", "default", "neutral", "regular")
ERROR_LINE = re.compile(r"\b(could not|couldn't|can't|cannot|failed|failure|error|went wrong|unable to|not working)\b", re.I)
_session = {"mood": ""}
_active = {"mood": ""}   # one sentence is made at a time, so one slot is enough (the cloud call runs on another thread)


def enabled():
    from ..voice import voices as _v
    saved = _v.read_settings().get("mood_voice")
    if isinstance(saved, bool):
        return saved
    return config.flag("MOOD_VOICE", False)


def set_enabled(on):
    data = voices.read_settings()
    data["mood_voice"] = bool(on)
    voices.write_settings(data)
    return enabled()


def parse(text):
    """The mood named in a request such as 'talk excited' or 'be stern', 'normal' for a reset, or None."""
    t = str(text or "").lower()
    if not re.search(r"\b(talk|speak|sound|be|get|go|voice)\b", t):
        return None
    for word in re.findall(r"[a-z]+", t):
        if word in WORDS:
            return WORDS[word]
        if word in RESET_WORDS:
            return "normal"
    return None


def set_session(mood):
    mood = "" if mood in ("", "normal", None) else mood
    if mood and mood not in MOODS:
        raise ValueError(mood)
    _session["mood"] = mood
    return mood


def session():
    return _session["mood"]


def rule(text):
    return "stern" if ERROR_LINE.search(str(text or "")) else ""


def preset_default():
    return str(presets.get().get("mood") or "")


def for_text(text):
    """The mood for one sentence, or '' for the ordinary voice (always '' while the feature is off)."""
    if not enabled():
        return ""
    return session() or rule(text) or preset_default()


def piper_values(mood):
    """(length factor, noise scale, noise width) for a mood, clamped to the bounds, or None for no change."""
    if mood not in PIPER:
        return None
    length, noise, noise_w = PIPER[mood]
    clamp = lambda v, key: round(max(BOUNDS[key][0], min(BOUNDS[key][1], v)), 3)  # noqa: E731
    return clamp(length, "length"), clamp(noise, "noise"), clamp(noise_w, "noise_w")


def style_phrase(mood):
    return STYLE.get(mood, "")


def use(text):
    """Pick the mood for the sentence about to be made and remember it for this thread (the cloud style reads it). Returns the mood."""
    _active["mood"] = for_text(text)
    return _active["mood"]


def active():
    return _active["mood"] if enabled() else ""
