"""The live caption line: the sentence being spoken, with the words already said bright and the rest dim. It follows the `caption` events from
voice/captions.py and the clock only; nothing here touches audio. A screen reader hears the sentence once, when it starts, never word by word."""
import html
import json
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QLabel

from ..core.errors import swallowed
from . import design
from .shared import announce

TICK_MS = 80
SLOW_MS = 250


class CaptionBar(QLabel):
    def __init__(self, parent=None, size=16):
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName("Live caption")
        self.setStyleSheet(f"font-size: {size}px;")
        self.words = []
        self.started = 0.0
        self.sentence = ""
        self.spoken_to = -1
        self.announced = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.hide()

    def feed(self, payload):
        """One `caption` event: a sentence with its word timings, or an empty payload for the end of the speech."""
        try:
            data = json.loads(payload) if payload else {}
        except ValueError:
            data = {}
        words = [(str(w), float(a), float(b)) for w, a, b in data.get("words", [])]
        if not words:
            self.clear()
            return
        self.words, self.started, self.sentence, self.spoken_to = words, time.monotonic(), str(data.get("sentence", "")), -2
        self.announced += 1
        if self.isVisibleTo(self.window()) or self.isVisible():
            announce(self, self.sentence)
        self.timer.start(SLOW_MS if design.reduced_motion() else TICK_MS)
        self.tick()

    def clear(self):
        self.timer.stop()
        self.words, self.spoken_to = [], -1
        self.setText("")
        self.hide()

    def position(self, now=None):
        """Index of the word being spoken: -1 before the first word, len-1 when the sentence is over."""
        if not self.words:
            return -1
        t = (now if now is not None else time.monotonic()) - self.started
        index = -1
        for i, (_, start, _end) in enumerate(self.words):
            if t >= start:
                index = i
        return index

    def render(self, index):
        bright, dim = design.TEXT, design.DIM
        parts = []
        for i, (word, _a, _b) in enumerate(self.words):
            colour = bright if i <= index else dim
            weight = "600" if i == index else "400"
            parts.append(f'<span style="color:{colour}; font-weight:{weight}">{html.escape(word)}</span>')
        return " ".join(parts)

    def tick(self):
        try:
            if not self.words:
                return
            index = self.position()
            if index != self.spoken_to:
                self.spoken_to = index
                self.setText(self.render(index))
                self.setVisible(True)
        except Exception as exc:
            swallowed("ui.captions.tick", exc)
