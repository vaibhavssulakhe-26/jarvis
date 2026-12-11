"""The note graph: notes as nodes, joined when they share keywords. Click a node to open it; a search term lights up the matches."""
import math
import random
import re

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from .. import design
from .common import mono

STOPWORDS = {"the", "and", "for", "that", "this", "with", "have", "from", "are", "was", "were", "you", "your", "not", "but", "can", "will",
             "all", "has", "had", "its", "our", "out", "into", "about", "what", "when", "which", "their", "they", "them", "then", "than"}


def keywords(text, n=8):
    counts = {}
    for w in re.findall(r"[a-z]{4,}", text.lower()):
        if w not in STOPWORDS:
            counts[w] = counts.get(w, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


class MemoryGraph(QWidget):
    opened = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nodes, self.edges, self.match, self.selected = [], [], set(), None
        self.setMinimumSize(320, 240)
        self.setAccessibleName("Note graph")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def load(self, notes, limit=60):
        """notes: list of (name, text). Builds the keyword links and a settled layout."""
        notes = notes[:limit]
        self.nodes = [dict(name=n, words=set(keywords(t)), text=t.lower(), x=0.0, y=0.0) for n, t in notes]
        self.edges = [(i, j) for i in range(len(self.nodes)) for j in range(i + 1, len(self.nodes))
                      if len(self.nodes[i]["words"] & self.nodes[j]["words"]) >= 2]
        rng = random.Random(7)
        for k, n in enumerate(self.nodes):
            ang = k / max(1, len(self.nodes)) * 6.283
            n["x"], n["y"] = math.cos(ang) * 0.5 + rng.uniform(-.05, .05), math.sin(ang) * 0.5 + rng.uniform(-.05, .05)
        for _ in range(80):
            for a in self.nodes:
                fx = fy = 0.0
                for b in self.nodes:
                    if a is b:
                        continue
                    dx, dy = a["x"] - b["x"], a["y"] - b["y"]
                    d2 = dx * dx + dy * dy + 0.01
                    fx += dx / d2 * 0.002
                    fy += dy / d2 * 0.002
                a["x"] += fx - a["x"] * 0.02
                a["y"] += fy - a["y"] * 0.02
            for i, j in self.edges:
                a, b = self.nodes[i], self.nodes[j]
                dx, dy = b["x"] - a["x"], b["y"] - a["y"]
                a["x"] += dx * 0.03
                a["y"] += dy * 0.03
                b["x"] -= dx * 0.03
                b["y"] -= dy * 0.03
        self.update()

    def highlight(self, query):
        words = [w for w in re.findall(r"[a-z0-9]+", str(query).lower()) if len(w) > 1]
        self.match = {i for i, n in enumerate(self.nodes) if words and all(w in n["text"] or w in n["name"].lower() for w in words)}
        self.update()

    def _pos(self, n):
        xs = [m["x"] for m in self.nodes] or [0]
        ys = [m["y"] for m in self.nodes] or [0]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 0.1)
        s = (min(self.width(), self.height()) - 50) / span
        return (self.width() / 2 + (n["x"] - (max(xs) + min(xs)) / 2) * s, self.height() / 2 + (n["y"] - (max(ys) + min(ys)) / 2) * s)

    def mousePressEvent(self, ev):
        for i, n in enumerate(self.nodes):
            x, y = self._pos(n)
            if (ev.position().x() - x) ** 2 + (ev.position().y() - y) ** 2 < 400:
                self.selected = i
                self.update()
                self.opened.emit(n["name"])
                return

    def paintEvent(self, ev):
        try:
            self._paint(ev)
        except Exception:
            pass  # a paint failure must never take the whole app down

    def _paint(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(design.ACCENT)
        if not self.nodes:
            p.setPen(QColor(design.DIM))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "no notes yet")
            return
        pos = [self._pos(n) for n in self.nodes]
        line = QColor(accent)
        line.setAlpha(70)
        p.setPen(QPen(line, 1))
        for i, j in self.edges:
            p.drawLine(QPointF(*pos[i]), QPointF(*pos[j]))
        for i, (x, y) in enumerate(pos):
            hot = i in self.match
            halo = QColor(design.WARN if hot else accent)
            halo.setAlpha(60 if hot or i == self.selected else 30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(x, y), 15 if hot else 11, 15 if hot else 11)
            p.setBrush(QColor(design.WARN if hot else accent))
            p.drawEllipse(QPointF(x, y), 5, 5)
            if hot or i == self.selected or len(self.nodes) <= 14:
                p.setPen(QColor(design.TEXT))
                p.setFont(mono(10))
                p.drawText(QPointF(x + 7, y - 6), self.nodes[i]["name"][:22])
        p.setPen(QColor(design.DIM))
        p.setFont(mono(9))
        p.drawText(QRectF(self.rect()).adjusted(8, -26, -8, -6), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                   "Click a dot to open that note · lines join notes that share topics")
