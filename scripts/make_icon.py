"""Draws the app icon: a paper plane on a MausBot-black rounded square. Run: python scripts/make_icon.py"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PyQt6.QtCore import QRectF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap  # noqa: E402

from jarvis.ui.design import plane_pixmap  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "assets" / "jarvis.png"


def main():
    app = QGuiApplication(sys.argv)  # noqa: F841  (must stay alive while painting)
    size = 256
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(4.5, 4.5, size - 9, size - 9), 52, 52)
    p.fillPath(path, QColor("#121212"))
    edge = QColor("#ffffff")
    edge.setAlpha(31)
    p.setPen(QPen(edge, 2))
    p.drawPath(path)
    p.drawPixmap(24, 30, plane_pixmap(208))
    p.end()
    OUT.parent.mkdir(exist_ok=True)
    pm.save(str(OUT))
    print("icon saved")


if __name__ == "__main__":
    main()
