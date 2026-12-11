"""A short "mm" or "okay" played during a call when the first sentence is not ready after FILLER_SECONDS (0.8). The clips are made once with Piper in
the runtime folder and reused; the same one never plays twice in a row. A reply that starts sooner cancels it."""
import random
import threading
import time
import wave
from pathlib import Path

from ..core import config
from . import call

FILLER_SECONDS = 0.8
WORDS = ("mm", "okay", "hmm")
_last = [""]


def path(word):
    return config.runtime_file(f"filler_{word}.wav")


def ensure(word, synth=None):
    """The wav for one filler word, made on first use. Returns its path, or None when it could not be made."""
    wav = Path(path(word))
    if wav.exists() and wav.stat().st_size > 1000:
        return str(wav)
    if synth is None:
        from . import voice
        synth = voice.piper_synth
    try:
        if synth(word + ".", str(wav)) and wav.exists():
            return str(wav)
    except Exception:
        pass
    return None


def pick():
    word = random.choice([w for w in WORDS if w != _last[0]])
    _last[0] = word
    return word


def length(wav):
    try:
        with wave.open(str(wav)) as w:
            return w.getnframes() / float(w.getframerate())
    except (OSError, EOFError, wave.Error):
        return 0.0


class Filler:
    """Started with the request; plays one clip when nothing has been spoken after `seconds`."""

    def __init__(self, seconds=FILLER_SECONDS, ready=lambda: False, play=None):
        self.ready = ready
        self.play = play
        self.played = ""
        self.timer = None
        if call.active() and call.filler_on():
            self.timer = threading.Timer(seconds, self.fire)
            self.timer.daemon = True
            self.timer.start()

    def fire(self):
        if self.ready() or not call.active():
            return
        word = pick()
        wav = ensure(word)
        if not wav or self.ready():
            return
        self.played = word
        if self.play:
            self.play(wav)
            return
        from . import voice
        voice.SPEAKING.set()
        try:
            voice.play(wav, voice.generation())
            time.sleep(0.15)
        finally:
            voice._refresh()

    def stop(self):
        if self.timer is not None:
            self.timer.cancel()


def warm():
    """At the start of a call: load the Piper voice and make the filler clips in the background, so the first turn pays no loading time."""
    def work():
        try:
            from . import voice, voices
            voice._load(voices.path_for("hello"))
            if call.filler_on():
                for w in WORDS:
                    ensure(w)
        except Exception as exc:
            from ..core.errors import swallowed
            swallowed("voice.filler.warm", exc)
    threading.Thread(target=work, daemon=True).start()
