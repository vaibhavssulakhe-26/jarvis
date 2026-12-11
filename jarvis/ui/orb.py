"""The expressive orb: a round face with eyes whose look follows the one status resolver (`status.resolve`), drawn with QPainter only.

`look()` is plain arithmetic with no Qt, so a check can feed it any state, level and time. The widget draws it at most 30 times a second,
stops its timer while hidden, draws one still frame when reduced motion is on, and never lets a paint error escape.
"""
import math
from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QWidget

from ..core.errors import swallowed
from . import design, status

FPS = 30
FRAME_MS = 1000 // FPS
LOW_POWER_MS = 100
BLINK_EVERY = 4.3
BLINK_LENGTH = 0.16
PULSE_HZ = 2.6
STILL_LEVEL = 0.02


@dataclass
class Look:
    eyes: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    glow: float = 0.3
    mouth: float = 0.0
    tone: str = "accent"
    tilt: float = 0.0
    sad: float = 0.0


def blink(t):
    """0 for open eyes, 1 for closed, a short dip every few seconds."""
    phase = t % BLINK_EVERY
    if phase > BLINK_LENGTH:
        return 0.0
    return math.sin(math.pi * phase / BLINK_LENGTH)


def pulse(t):
    """A gentle 0..1 beat used for speech when no real output level is available."""
    return 0.35 + 0.35 * (0.5 + 0.5 * math.sin(2 * math.pi * PULSE_HZ * t)) * (0.6 + 0.4 * math.sin(2 * math.pi * 0.7 * t))


def look(state, level=0.0, t=0.0, animate=True):
    """How the face looks for a state at time t. `level` is the speech loudness (0..1); a level of nothing while speaking uses the beat.
    With animate off (reduced motion) nothing depends on t: no blinks, no wandering eyes, no beat."""
    t = t if animate else 0.0
    level = max(0.0, min(1.0, float(level or 0.0)))
    b = blink(t) if animate else 0.0
    breathe = 0.5 + 0.5 * math.sin(t * 1.3) if animate else 0.5
    if state == "idle":
        return Look(eyes=0.3, glow=0.12, tone="dim")
    if state == "muted":
        return Look(eyes=0.12, glow=0.1, tone="dim", sad=0.2)
    if state == "error":
        flicker = 0.5 + 0.5 * math.sin(t * 9) if animate else 1.0
        return Look(eyes=0.55, dy=0.15, glow=0.45 + 0.25 * flicker, tone="error", sad=1.0)
    if state == "offline":
        return Look(eyes=0.7 * (1 - b), glow=0.18, tone="warn", tilt=-0.12)
    if state == "listening":
        return Look(eyes=1.15 * (1 - 0.9 * b), dy=-0.05, glow=0.65 + 0.25 * level, tone="ok")
    if state == "thinking":
        sway = math.sin(t * 1.6) if animate else 0.0
        return Look(eyes=0.9 * (1 - b), dx=0.55 * sway, dy=-0.35, glow=0.4 + 0.2 * breathe, tone="accent")
    if state == "speaking":
        mouth = level if level > STILL_LEVEL or not animate else pulse(t)
        return Look(eyes=1.0 * (1 - b), glow=0.35 + 0.6 * mouth, mouth=mouth, tone="accent")
    return Look(eyes=1.0 * (1 - b), glow=0.25 + 0.15 * breathe, tone="accent")


def tone_colour(tone):
    return QColor({"accent": design.ACCENT, "ok": design.OK, "warn": design.WARN, "error": design.ERROR, "dim": design.DIM}.get(tone, design.ACCENT))


def describe(state):
    return "Jarvis, " + status.STATES.get(state, status.STATES["waiting"])[2].lower()


class OrbWidget(QWidget):
    """The orb. Call `set_state(key)` and `set_level(x)` from the window's poll; everything else is internal."""

    def __init__(self, size=160, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.state = "waiting"
        self.level = 0.0
        self.clock = 0.0
        self.motion = True
        self.errors = 0
        self.setAccessibleName("Jarvis")
        self.setAccessibleDescription(describe(self.state))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        design.listeners.append(self.on_look)
        self.on_look()

    def on_look(self):
        try:
            flags = design.ui_flags()
            self.motion = not flags["reduced_motion"]
            self.timer.setInterval(LOW_POWER_MS if flags["low_power"] else FRAME_MS)
        except Exception as exc:
            swallowed("ui.orb.on_look", exc)
        self.sync_timer()

    def sync_timer(self):
        if self.isVisible() and self.motion:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def set_state(self, key):
        if key == self.state:
            return
        self.state = key
        self.setAccessibleDescription(describe(key))
        self.update()

    def set_level(self, value):
        self.level = max(0.0, min(1.0, float(value or 0.0)))

    def step(self):
        self.clock += self.timer.interval() / 1000.0
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_timer()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def paintEvent(self, event):
        try:
            p = QPainter(self)
            try:
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                self.draw(p, look(self.state, self.level, self.clock, self.motion))
            finally:
                p.end()
        except Exception as exc:
            self.errors += 1
            swallowed("ui.orb.paint", exc)

    def draw(self, p, lk):
        w, h = self.width(), self.height()
        side = min(w, h)
        c = QPointF(w / 2, h / 2)
        colour = tone_colour(lk.tone)
        r = side * 0.34 * (1.0 + 0.05 * lk.glow)
        glow = QRadialGradient(c, side * 0.5)
        halo = QColor(colour)
        halo.setAlphaF(0.55 * lk.glow)
        glow.setColorAt(0.55, halo)
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(c, side * 0.5, side * 0.5)
        body = QRadialGradient(QPointF(c.x() - r * 0.3, c.y() - r * 0.35), r * 1.5)
        body.setColorAt(0.0, colour.lighter(150))
        body.setColorAt(1.0, colour.darker(210))
        p.setBrush(QBrush(body))
        p.drawEllipse(c, r, r)
        p.save()
        p.translate(c)
        p.rotate(math.degrees(lk.tilt))
        eye_w, eye_h = r * 0.2, r * 0.3 * max(0.06, lk.eyes)
        for sign in (-1, 1):
            cx = sign * r * 0.38
            cy = -r * 0.1 + lk.sad * r * 0.05
            p.setBrush(QColor("#f5f5f5"))
            p.drawEllipse(QRectF(cx - eye_w, cy - eye_h, 2 * eye_w, 2 * eye_h))
            if lk.eyes > 0.25:
                pr = min(eye_w, eye_h) * 0.55
                p.setBrush(QColor("#121212"))
                p.drawEllipse(QPointF(cx + lk.dx * eye_w * 0.5, cy + lk.dy * eye_h * 0.5), pr, pr)
        mouth_w = r * 0.5
        my = r * 0.42
        pen = QPen(QColor("#121212"), max(1.5, side * 0.018))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if lk.mouth > 0.05:
            p.setBrush(QColor("#121212"))
            p.drawEllipse(QRectF(-mouth_w / 2, my - r * 0.04, mouth_w, r * (0.05 + 0.3 * lk.mouth)))
        elif lk.sad > 0.5:
            p.drawArc(QRectF(-mouth_w / 2, my, mouth_w, r * 0.2), 30 * 16, 120 * 16)
        else:
            p.drawArc(QRectF(-mouth_w / 2, my - r * 0.1, mouth_w, r * 0.2), 210 * 16, 120 * 16)
        p.restore()
