"""Pieces the edge pill and the glass window have in common: the Enter-to-send text box, the @ mode helpers
and the tracker that turns event-bus lines into one reply, its tier and an exact failure line."""
import threading
import traceback

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QLabel, QPlainTextEdit

from .. import features
from ..actions import events

ERROR_WORDS = ("error", "stopped", "failed", "no answer", "could not")


def split_stream(text):
    """(finished sentences, the unfinished rest) while text is still arriving."""
    from ..voice import speech
    done, rest = speech.split(text, final=False)
    return (" ".join(done) if isinstance(done, (list, tuple)) else done), rest


class Bridge(QObject):
    event = pyqtSignal(str, str)
    notice = pyqtSignal(str)
    changed = pyqtSignal()


def announce(widget, text):
    """Tell a screen reader about new text in a widget that is on screen: setting the accessible description makes Qt raise a description-changed
    event for it (PyQt has no direct way to post other accessibility events). Nothing is sent for a hidden widget: it has no accessible interface
    yet, and the bridge would complain about an invalid one."""
    if widget.isVisible():
        widget.setAccessibleDescription(str(text)[:300])


class Entry(QPlainTextEdit):
    """Enter sends, Shift+Enter adds a line, Up and Down move through the picker while it is open."""
    submitted = pyqtSignal()
    escaped = pyqtSignal()
    step = pyqtSignal(int)
    picked = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.picker_open = False
        self.setTabChangesFocus(True)
        self.setPlaceholderText("Ask Jarvis, or type @ for modes")
        self.setFixedHeight(40)
        self.textChanged.connect(self._fit)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("Ask Jarvis")

    def _fit(self):
        """Grow with the text (40 to 120px), shrink back when it clears - like a chat compose box."""
        try:
            lines = max(1, self.document().lineCount())
        except Exception:
            lines = max(1, self.document().blockCount())
        height = min(120, max(40, lines * self.fontMetrics().lineSpacing() + 30))
        if height != self.height():
            self.setFixedHeight(height)

    def keyPressEvent(self, ev):
        key, mods = ev.key(), ev.modifiers()
        if key == Qt.Key.Key_Escape:
            self.escaped.emit()
        elif self.picker_open and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.step.emit(-1 if key == Qt.Key.Key_Up else 1)
        elif self.picker_open and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
            self.picked.emit()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not mods & Qt.KeyboardModifier.ShiftModifier:
            self.submitted.emit()
        else:
            super().keyPressEvent(ev)


class Handle(QLabel):
    """A strip that moves its window when dragged: the window system does the moving, which Wayland allows."""

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemMove()
        super().mousePressEvent(ev)


def dispatch(text):
    """Show the line as said by the user and run it on a background thread, as the voice loop would."""
    events.emit("you", text)
    threading.Thread(target=_run, args=(text,), daemon=True).start()


def _run(text):
    from ..core import main as core
    try:
        core.handle(text)
    except Exception as e:
        events.emit("sys", f"error: {type(e).__name__}")
        traceback.print_exc()


def modes_for(text):
    """The @ modes that match what is typed, or [] when the text is not a lone @word."""
    if text.startswith("@") and not any(c.isspace() for c in text):
        word = text[1:].lower()
        return [m for m in features.modes() if m[0].startswith(word)]
    return []


def mode_label(mode):
    tag, title, _prefix, ok, why = mode
    return f"@{tag}   {title}" + ("" if ok else f"   ({why})")


def first_available(modes):
    return next((i for i, m in enumerate(modes) if m[3]), 0)


def step_mode(modes, row, delta):
    """The next available row in the given direction, or the same row when none is."""
    n = len(modes)
    for _ in range(n):
        row = (row + delta) % n
        if modes[row][3]:
            return row
    return row


def mode_text(modes, row):
    """The text that replaces the typed '@...' for a row, or '' when the row cannot be used."""
    if row < 0 or row >= len(modes) or not modes[row][3]:
        return ""
    return f"@{modes[row][0]} "


class ReplyState:
    """Follows the event bus for one conversation turn: the reply so far (finished sentences only while streaming), the answering tier and the failure line."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.reply = ""
        self.pending = ""
        self.streamed = False
        self.tier = ""
        self.problem = ""

    def feed(self, kind, text):
        """Apply one event; returns True when the reply text changed."""
        if kind == "you":
            self.reset()
        elif kind == "tier":
            self.tier = text
        elif kind == "stream":
            self.streamed = True
            sentences, self.pending = split_stream(self.pending + text)
            if sentences:
                self.reply = (self.reply + " " + sentences).strip()
                return True
        elif kind == "stream_end":
            if self.pending.strip():
                self.reply = (self.reply + " " + self.pending).strip()
                self.pending = ""
                return True
            self.pending = ""
        elif kind == "jarvis":
            self.reply = text
            return True
        elif kind == "sys" and any(w in text.lower() for w in ERROR_WORDS):
            self.problem = text
        return False
