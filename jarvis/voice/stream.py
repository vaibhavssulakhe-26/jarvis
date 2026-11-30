"""Speaks a streamed reply sentence by sentence as each one is complete, while the rest keeps arriving. The voice queue makes the next sentence's audio while the
current one plays, and stays 'speaking' (so the microphone ignores it) until the reply ends. Text goes to the window as "stream" events; the finished reply goes
through voice.say with `skip` set to the number of sentences already spoken."""
import re

from ..actions import events
from . import speech, voice

# code and table rows are never read aloud: they end the spoken part and stay on screen. A line break, a bullet or a heading marker is only formatting,
# so it is dropped and the sentence is spoken.
STRUCTURE = re.compile(r"```|^\s*\|", re.M)
FORMATTING = re.compile(r"^\s*(?:[-*#>]+|\d+[.)])\s+|\*\*|__|`|\n+", re.M)
MIN_CHARS = 12
GIVE_UP = 240


class Streamer:
    def __init__(self, limit=None, cloud=False):
        self.limit = limit or speech.SHORT_SENTENCES
        self.cloud = cloud
        self.gen = voice.generation()
        self.text = ""
        self.fed = 0
        self.spoken = 0
        self.closed = False
        self.held = False

    @property
    def cut(self):
        """True after a barge-in: the rest of this reply is shown but not spoken."""
        return self.gen != voice.generation()

    def feed(self, delta):
        self.text += delta
        events.emit("stream", delta)
        if self.closed or self.cut:
            return
        done, _ = speech.split(self.text[self.fed:], final=False)
        pending = ""
        for sentence in done:
            if STRUCTURE.search(sentence):
                self.close()
                return
            plain = FORMATTING.sub(" ", sentence).strip()
            pending = (pending + " " + (plain or "")).strip()
            if len(pending) < MIN_CHARS:
                continue
            if not self.speak(pending):
                return
            self.fed += self.text[self.fed:].find(sentence) + len(sentence)
            pending = ""
        if not done and len(self.text) - self.fed > GIVE_UP and not self.spoken:
            self.close()

    def speak(self, unit):
        """Queue one run of complete sentences; False once the sentence limit is reached or nothing could be said."""
        count = len(speech.sentences(unit))
        if self.spoken + count > self.limit:
            self.close()
            return False
        cleaned = speech.clean(unit)
        if not cleaned or not voice.speak_part(cleaned, cloud=self.cloud() if callable(self.cloud) else self.cloud, gen=self.gen):
            self.close()
            return False
        if not self.held:
            self.held = True
            voice.hold()
        self.spoken += count
        if self.spoken >= self.limit:
            self.close()
        return True

    def close(self):
        self.closed = True

    def finish(self):
        """The reply is complete: speak a last sentence that had no closing stop yet, then let the voice go idle once the queue empties."""
        if not self.closed and not self.cut:
            tail = self.text[self.fed:].strip()
            if tail and not STRUCTURE.search(tail):
                tail = FORMATTING.sub(" ", tail).strip()
                sentences = speech.sentences(tail)
                unit = " ".join(sentences[: max(0, self.limit - self.spoken)])
                if unit and len(unit) >= MIN_CHARS or (unit and self.spoken):
                    count = len(speech.sentences(unit))
                    cleaned = speech.clean(unit)
                    if cleaned and voice.speak_part(cleaned, cloud=self.cloud() if callable(self.cloud) else self.cloud, gen=self.gen):
                        self.spoken += count
        if self.held:
            self.held = False
            voice.release()
        events.emit("stream_end", "")
