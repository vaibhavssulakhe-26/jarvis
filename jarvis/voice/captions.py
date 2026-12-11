"""Live captions for spoken replies: which words are being spoken right now, estimated from the length of the sentence's audio.

Piper gives no word timings, so each word gets a share of the audio duration weighted by its length, with a longer share after a comma or a full
stop (the voice pauses there). The shares always add up to the duration. The setting is "captions" in settings.json: auto (voice turns only, the
default), on or off. A typed request never gets captions in auto mode.
"""
import json
import re
import wave

from ..actions import events
from . import voices

WORD = re.compile(r"\S+")
MODES = ("auto", "on", "off")
PAUSE = {",": 2.5, ";": 3.0, ":": 3.0, ".": 5.0, "!": 5.0, "?": 5.0, "…": 5.0}
BASE = 1.5
forced = [False]


def mode():
    value = str(voices.read_settings().get("captions") or "auto").lower()
    return value if value in MODES else "auto"


def set_mode(value):
    value = str(value).lower()
    if value not in MODES:
        raise ValueError(value)
    data = voices.read_settings()
    data["captions"] = value
    voices.write_settings(data)
    return value


def wanted(force=False):
    """Show captions for the reply being spoken? `force` is the call view, which always shows them."""
    if force:
        return True
    choice = mode()
    if choice == "auto":
        return not events.typed_turn[0]
    return choice == "on"


def word_times(sentence, duration):
    """[(word, start, end)] in order, covering 0..duration with no gaps. Empty for a sentence with no words or no duration."""
    words = WORD.findall(str(sentence or ""))
    duration = float(duration or 0.0)
    if not words or duration <= 0:
        return []
    weights = [BASE + len(re.sub(r"\W", "", w)) + PAUSE.get(w[-1], 0.0) for w in words]
    total = sum(weights)
    out, at = [], 0.0
    for w, weight in zip(words, weights):
        end = at + duration * weight / total
        out.append((w, at, end))
        at = end
    out[-1] = (out[-1][0], out[-1][1], duration)
    return out


def wav_seconds(path):
    try:
        with wave.open(str(path), "rb") as f:
            return f.getnframes() / float(f.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 0.0


def begin(sentence, wav, force=False):
    """Tell the window that a sentence just started playing. Returns True when something was announced."""
    if not wanted(force):
        return False
    times = word_times(sentence, wav_seconds(wav))
    if not times:
        return False
    events.emit("caption", json.dumps({"sentence": str(sentence), "words": [[w, round(a, 3), round(b, 3)] for w, a, b in times]}, ensure_ascii=False))
    return True


def end():
    events.emit("caption", "")
