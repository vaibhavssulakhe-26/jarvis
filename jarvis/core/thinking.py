"""The optional spoken acknowledgement while an answer takes a while ("One moment."). Off unless "ack" is on in the persona settings. It starts a timer for
each request and speaks one short line, in the preset's own words, only if nothing has been streamed or spoken after THINK_SECONDS; any reply cancels it."""
import threading

from ..actions import events
from . import persona, presets

THINK_SECONDS = 1.5


class Ack:
    def __init__(self, say, seconds=THINK_SECONDS, busy=lambda: False):
        self.say, self.busy = say, busy
        self.seen = threading.Event()
        self.timer = None
        self.spoken = False
        self.seconds = seconds
        if persona.load()["ack"]:
            events.listeners.append(self.on_event)
            self.timer = threading.Timer(seconds, self.fire)
            self.timer.daemon = True
            self.timer.start()

    def on_event(self, kind, text):
        if kind in ("stream", "jarvis"):
            self.seen.set()

    def fire(self):
        if not self.seen.is_set() and not self.busy():
            self.spoken = True
            self.say(presets.get()["ack"])

    def stop(self):
        self.seen.set()
        if self.timer is not None:
            self.timer.cancel()
        if self.on_event in events.listeners:
            events.listeners.remove(self.on_event)
