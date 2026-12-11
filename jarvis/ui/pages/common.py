"""What every page of the main window shares: the small widgets (labels, cards, panels), the base page, and the context that records what the voice loop
did (routing lines, the activity log, the build log) so a page that is opened later can show it."""
import time
from datetime import datetime
from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .. import design

ERROR_WORDS = ("error", "stopped", "failed")


def mono(size=10, bold=False):
    f = QFont()
    f.setFamilies(["JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono", "monospace"])
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSize(size)
    f.setBold(bold)
    return f


def label(text="", dim=False, size=13, wrap=True):
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setFont(design.font(size))
    if dim:
        lab.setObjectName("dim")
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lab


def title(text):
    lab = QLabel(text)
    lab.setFont(design.font(18))
    return lab


def cap(text):
    """A small dim caption."""
    lab = QLabel(text)
    lab.setObjectName("dim")
    lab.setFont(design.font(11))
    return lab


def value_label(text="", big=False, rich=False):
    lab = QLabel(text)
    lab.setFont(mono(12 if big else 10))
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if rich:
        lab.setTextFormat(Qt.TextFormat.RichText)
    return lab


def card():
    frame = QFrame()
    frame.setObjectName("card")
    frame.setStyleSheet(f"QFrame#card {{ background: {design.CARD}; border: 1px solid rgba(245,245,245,0.08); border-radius: {design.RADIUS['m']}px; }}")
    box = QVBoxLayout(frame)
    box.setContentsMargins(design.SPACE["m"], design.SPACE["m"], design.SPACE["m"], design.SPACE["m"])
    box.setSpacing(design.SPACE["s"])
    return frame, box


class Panel(QFrame):
    """A card with a small heading; put things in `.box`."""

    def __init__(self, heading=""):
        super().__init__()
        frame, self.box = card()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        if heading:
            self.heading = cap(heading.upper())
            self.box.addWidget(self.heading)


def row(*widgets, stretch=None):
    r = QHBoxLayout()
    r.setSpacing(design.SPACE["s"])
    for i, w in enumerate(widgets):
        r.addWidget(w, 1 if (stretch == i) else 0)
    return r


def button(text, fn):
    b = QPushButton(text)
    b.clicked.connect(lambda _=False: fn())
    return b


def pad(text, width):
    """A label for rich text, followed by non-breaking spaces so a value never touches it (plain spaces collapse in a QLabel)."""
    return escape(str(text)) + "&nbsp;" * max(2, width - len(str(text)))


class Page(QScrollArea):
    """A page of the main window: a column of panels inside a scroll area, so a tall page scrolls with
    the mouse wheel instead of clipping. refresh() runs when the page is shown and every couple of
    seconds while it is. `root` is the layout inside the scroll viewport."""
    heading = ""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        self.root = QVBoxLayout(inner)
        self.root.setContentsMargins(0, 0, design.SPACE["s"], 0)
        self.root.setSpacing(design.SPACE["m"])
        self.setWidget(inner)

    def refresh(self):
        pass


class Ctx:
    """What the pages share: a way to run a typed command, and the records the voice loop leaves (routing lines, the activity log, the build log)."""

    def __init__(self, run):
        self.run = run
        self.feed, self.activity, self.build = [], [], []

    def on_event(self, kind, text):
        stamp = datetime.now().strftime("%H:%M")
        if kind == "you":
            self.feed.append(dict(time=stamp, heard=text, route="", provider="", tier=""))
            del self.feed[:-30]
        elif kind in ("route", "provider", "tier") and self.feed:
            self.feed[-1][kind] = text
        if kind in ("sys", "route", "tool", "alert", "provider", "hear"):
            self.activity.append(f"{stamp} {kind.upper():<9}{text[:300]}")
            del self.activity[:-300]
        elif kind == "build":
            self.build.append(f"{stamp}  {text[:2000]}")
            del self.build[:-100]


def confirm_text():
    """The waiting yes or no question, or ''."""
    from ...core import main as core
    from ...voice import voice
    waiting = bool(core.PENDING) and time.time() < core.PENDING.get("until", 0)
    return voice.LAST[0][:300] if waiting else ""


class ConfirmBar(QFrame):
    """A waiting yes or no question (a risky click, a download, an install) with Yes and No buttons."""

    def __init__(self, ctx):
        super().__init__()
        self.setObjectName("confirm")
        self.setStyleSheet(f"QFrame#confirm {{ background: rgba(255,152,0,0.12); border: 1px solid {design.WARN}; border-radius: {design.RADIUS['m']}px; }}")
        lay = QHBoxLayout(self)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setAccessibleName("Waiting question")
        self.yes, self.no = QPushButton("Yes"), QPushButton("No")
        self.yes.clicked.connect(lambda: ctx.run("yes"))
        self.no.clicked.connect(lambda: ctx.run("no"))
        for w, s in ((self.text, 1), (self.yes, 0), (self.no, 0)):
            lay.addWidget(w, s)
        self.setVisible(False)

    def refresh(self):
        text = confirm_text()
        if text:
            self.text.setText(text)
        self.setVisible(bool(text))
        return bool(text)
