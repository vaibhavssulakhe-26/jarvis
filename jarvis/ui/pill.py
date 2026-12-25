"""The default window: a slim MausBot-card edge pill. A status shape and word at the top (a click toggles the microphone), three usage rings from the real
daily counters, and a gear that opens the main window. It runs in the voice process and builds the main
window only when asked. Closing the pill quits Jarvis. No always-on-top and no window placement: on X11 the last position is restored, on Wayland the
window system decides."""
from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QFont, QGuiApplication, QIcon, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import QFrame, QLabel, QMenu, QPushButton, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget

from ..actions import events
from .. import platform
from ..core import config, state
from ..voice import voices
from . import design, status
from .shared import Bridge, ReplyState, announce

POLL_MS, POLL_LOW_MS = 500, 1000
RING_EVERY = 10
POPOVER_MS = (4000, 9000)
POPOVER_CHARS = 220

def ring_data():
    """The three usage rings from today's counters: [{key, caption, percent, text, tip, capped, colour}]. Counts only, never text."""
    from ..brain import advanced
    out = []
    limit = advanced.daily()
    used = advanced.used()
    if limit > 0:
        pct = 100 * used / limit
        tip = f"Advanced calls today: {used} of {limit} used, {max(0, limit - used)} left"
    else:
        pct, tip = 0.0, "Advanced calls: no daily cap"
    out.append(_ring("advanced", "Advanced", pct, limit > 0, tip))
    for name, caption, title in (("groq", "Groq", "Groq"), ("openrouter", "OpenRtr", "OpenRouter")):
        row = advanced.spent(name)
        parts = [f"{row[k]:,} of {advanced.cap(name, k):,} {k}" for k in ("tokens", "calls") if advanced.cap(name, k)]
        capped = bool(parts)
        tip = f"{title} today: " + ", ".join(parts) if capped else f"{title}: no daily cap ({row['calls']:,} calls, {row['tokens']:,} tokens today)"
        out.append(_ring(name, caption, advanced.percent(name), capped, tip))
    return out


def status_qss(colour):
    return (f"QPushButton {{ border: none; background: transparent; padding: 2px 0; font-size: 10px; font-weight: 600; color: {colour}; }}"
            f"QPushButton:hover {{ background: rgba(233,237,245,0.06); border-radius: {design.RADIUS['s']}px; }}"
            f"QPushButton:focus {{ border: 2px solid {design.ACCENT}; border-radius: {design.RADIUS['s']}px; }}")


def _ring(key, caption, pct, capped, tip):
    pct = max(0.0, float(pct))
    return {"key": key, "caption": caption, "percent": pct, "capped": capped, "colour": design.ring_colour(pct, capped),
            "text": f"{round(pct)}%" if capped else "no cap", "tip": tip}


class Ring(QWidget):
    """A small gauge: the arc is the share of the daily limit used, the percent (or 'no cap') is written under it so colour is never the only cue."""

    def __init__(self):
        super().__init__()
        self.data = _ring("", "", 0, False, "")
        self.setFixedSize(52, 60)
        self.setAccessibleName("Usage")

    def set_data(self, data):
        self.data = data
        self.setToolTip(data["tip"])
        self.setAccessibleName(data["tip"])
        self.update()

    def paintEvent(self, ev):
        d = self.data
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(6, 3, 40, 40)
        track = QColor(design.CONTROL)
        p.setPen(QPen(track, 3))
        p.drawEllipse(box)
        if d["capped"] and d["percent"] > 0:
            p.setPen(QPen(QColor(d["colour"]), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(box, 90 * 16, -int(min(100.0, d["percent"]) / 100 * 360 * 16))
        small = QFont(self.font())
        small.setPixelSize(10)
        small.setWeight(QFont.Weight.DemiBold)
        p.setFont(small)
        p.setPen(QColor(design.TEXT))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, d["caption"])
        small.setWeight(QFont.Weight.Normal)
        p.setFont(small)
        p.setPen(QColor(d["colour"] if d["capped"] else design.DIM))
        p.drawText(QRectF(0, 44, 52, 15), Qt.AlignmentFlag.AlignCenter, d["text"])
        p.end()


class Popover(QFrame):
    """The latest reply, shown beside the pill for a few seconds while the main window is closed. It never takes focus."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setWindowTitle("JARVIS reply")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMaximumWidth(340)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setAccessibleName("Latest reply")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.addWidget(self.label)
        self.setStyleSheet(f"QLabel {{ color: {design.TEXT}; font-size: 13px; }}")
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.drawPixmap(0, 0, design.glass(self.width(), self.height(), design.RADIUS["m"]))
        p.end()

    def _place_niri(self, beside):
        """Niri composites windows: float the popover and put it just left of the pill."""
        if not platform.niri_ok():
            return

        def place(attempt=0):
            pos = getattr(beside, "_niri_pos", None)
            if pos is None:
                screen = QGuiApplication.primaryScreen()
                if screen is not None:
                    geo = screen.availableGeometry()
                    pos = (geo.x() + geo.width() - beside.WIDTH - 12,
                           geo.y() + max(0, (geo.height() - beside.HEIGHT) // 2))
            if pos is not None:
                x = pos[0] - self.width() - 8
                y = pos[1] + max(0, (beside.HEIGHT - self.height()) // 2)
                if platform.niri_place_widget(self, x, y, self.width(), self.height(), title="JARVIS reply"):
                    return
            if attempt < 20:
                QTimer.singleShot(100, lambda: place(attempt + 1))

        QTimer.singleShot(120, lambda: place(0))

    def say(self, text, beside):
        text = " ".join(str(text).split())
        if len(text) > POPOVER_CHARS:
            text = text[:POPOVER_CHARS].rsplit(" ", 1)[0] + "..."
        self.setFixedWidth(320)
        if QGuiApplication.platformName() == "xcb" and beside is not None:
            self.move(beside.x() + beside.width() + 8, beside.y())
        self.show()  # the text is set once the window is on screen: a hidden widget has no accessible interface to update
        self.label.setText(text)
        self.adjustSize()
        announce(self.label, text)
        self._place_niri(beside)
        lo, hi = POPOVER_MS
        self.timer.start(max(lo, min(hi, 2500 + 45 * len(text))))


class Pill(QWidget):
    WIDTH, HEIGHT = design.PILL_SIZE

    def __init__(self, listen=True, glass_factory=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("JARVIS")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.quitting = False
        self.glass = None
        self.glass_factory = glass_factory
        self.state_key = ""
        self.ticks = 0
        self.rs = ReplyState()
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self.popover = Popover()
        self._build()

        QShortcut(QKeySequence("Ctrl+Q"), self).activated.connect(self.quit_all)
        self.listener = lambda kind, text: self.bridge.event.emit(kind, text)
        if listen:
            events.listeners.append(self.listener)
        self.saver = QTimer(self)
        self.saver.setSingleShot(True)
        self.saver.timeout.connect(self.save_position)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        self.make_tray()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 8, 2, 8)
        lay.setSpacing(4)
        self.status = QPushButton()
        self.status.setFlat(True)
        self.status.setFixedHeight(46)
        self.status.setMinimumWidth(self.WIDTH - 4)
        self.status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status.clicked.connect(self.toggle_mic)
        self.status.setStyleSheet(status_qss(design.DIM))
        lay.addWidget(self.status)
        self.rings = []
        for _ in range(3):
            ring = Ring()
            self.rings.append(ring)
            lay.addWidget(ring, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(1)
        self.gear = QToolButton()
        self.gear.setText("⚙")
        self.gear.setFixedSize(40, 40)
        self.gear.setToolTip("Open the main window")
        self.gear.setAccessibleName("Open the main window")
        self.gear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gear.setStyleSheet(design.qss() + f"QToolButton {{ background: {design.SURFACE_2}; border: none; border-radius: 18px; font-size: 18px; padding: 0; }}"
                                f"QToolButton:hover {{ background: #2b3446; }}"
                                f"QToolButton:focus {{ border: 2px solid {design.ACCENT}; padding: 0; }}")
        self.gear.clicked.connect(self.open_glass)
        lay.addWidget(self.gear, 0, Qt.AlignmentFlag.AlignHCenter)
        QWidget.setTabOrder(self.status, self.gear)

    def paintEvent(self, ev):
        p = QPainter(self)
        hot = self.state_key in ("listening", "thinking", "speaking")
        p.drawPixmap(0, 0, design.pill_surface(self.width(), self.height(), 24, hot))
        p.end()

    # ---------- status ----------
    def poll(self, snap=None):
        """The status shape and the rings. A hidden pill (the main window is open) is left alone: updating a hidden widget makes the accessibility
        bridge complain about an invalid interface."""
        if not self.isVisible():
            return
        self.set_state(status.resolve(snap or status.current()))
        self.ticks += 1
        if self.ticks % RING_EVERY == 0:
            self.refresh_rings()
        self.timer.setInterval(POLL_LOW_MS if design.low_power() or design.reduced_motion() else POLL_MS)

    def set_state(self, key):
        shape, short, long = status.STATES[key]
        colour = {"idle": design.DIM, "waiting": design.OK, "listening": design.ACCENT, "thinking": design.WARN, "speaking": design.ACCENT, "muted": design.DIM,
                  "error": design.ERROR, "offline": design.WARN}[key]
        self.state_key = key
        self.status.setText(f"{shape}\n{short}")
        self.status.setToolTip(f"{long}. Click to turn the microphone {'on' if key == 'idle' else 'off'}.")
        self.status.setAccessibleName(f"{long}. Click to turn the microphone {'on' if key == 'idle' else 'off'}.")
        self.status.setStyleSheet(status_qss(colour))

    def toggle_mic(self):
        state.update(paused=self.state_key != "idle")
        self.poll()

    def refresh_rings(self):
        try:
            data = ring_data()
        except Exception:
            return
        for ring, d in zip(self.rings, data):
            ring.set_data(d)

    # ---------- replies ----------
    def on_event(self, kind, text):
        changed = self.rs.feed(kind, text)
        if self.glass is not None and self.glass.isVisible():
            return
        if changed:
            self.popover.say(self.rs.reply, self)
        elif kind == "sys" and self.rs.problem and text == self.rs.problem:
            self.popover.say(text, self)

    # ---------- the glass window ----------
    def _glass(self):
        if self.glass is None:
            if self.glass_factory is not None:
                self.glass = self.glass_factory(self)
            else:
                from .glass import Glass
                self.glass = Glass(self)
        return self.glass

    def open_glass(self):
        glass = self._glass()
        self.popover.hide()
        self.hide()
        glass.bring_up()

    def return_here(self):
        self.show()
        self.raise_()

    # ---------- moving ----------
    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            handle = self.windowHandle()
            if handle is not None:
                handle.startSystemMove()
        super().mousePressEvent(ev)

    def contextMenuEvent(self, ev):
        menu = QMenu(self)
        menu.addAction("Open main window", self.open_glass)
        menu.addAction("Quit Jarvis", self.quit_all)
        menu.exec(ev.globalPos())

    def moveEvent(self, ev):
        super().moveEvent(ev)
        if QGuiApplication.platformName() == "xcb":
            self.saver.start(800)

    def save_position(self):
        data = voices.read_settings()
        data["pill"] = [self.x(), self.y()]
        voices.write_settings(data)

    def restore_position(self):
        saved = voices.read_settings().get("pill")
        if QGuiApplication.platformName() == "xcb" and isinstance(saved, list) and len(saved) == 2:
            screen = QGuiApplication.primaryScreen()
            x, y = int(saved[0]), int(saved[1])
            if screen is None or screen.availableGeometry().adjusted(-20, -20, 20, 20).contains(x, y):
                self.move(x, y)

    # ---------- showing and quitting ----------
    def present(self):
        self.restore_position()
        self.show()
        self._place_niri()

    def showEvent(self, ev):
        super().showEvent(ev)
        self.poll()
        self.refresh_rings()

    def _place_niri(self):
        """Niri composites windows, so the pill is a floating window pinned to the right edge instead of a tiled column."""
        if not platform.niri_ok():
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.x() + geo.width() - self.WIDTH - 12
        y = geo.y() + max(0, (geo.height() - self.HEIGHT) // 2)
        self._niri_pos = (x, y)

        def place(attempt=0):
            if platform.niri_place_widget(self, x, y, self.WIDTH, self.HEIGHT, title="JARVIS"):
                return
            if attempt < 25:
                QTimer.singleShot(100, lambda: place(attempt + 1))

        QTimer.singleShot(120, lambda: place(0))

    def bring_up(self):
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    # ---------- the tray icon: open and quit without the pill ----------
    def make_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        icon_file = config.ROOT / "assets" / "jarvis.png"
        if icon_file.exists():
            icon = QIcon(str(icon_file))
        else:
            icon = QIcon(design.plane_pixmap(64))
        self.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        for text, fn in (("Show the pill", self.return_here), ("Open the main window", self.open_glass), ("Quit Jarvis", self.quit_all)):
            act = QAction(text, menu)
            act.triggered.connect(lambda _=False, f=fn: f())
            menu.addAction(act)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.show()

    def closeEvent(self, ev):
        if self.quitting:
            ev.accept()
        else:
            ev.ignore()
            self.quit_all()

    def quit_all(self, exit_process=True):
        """Quit Jarvis: stop the player, the browser and every child process, then leave."""
        import os
        from . import ui
        self.quitting = True
        if self.listener in events.listeners:
            events.listeners.remove(self.listener)
        self.popover.hide()
        if self.tray is not None:
            self.tray.hide()
        state.update(activity="idle")
        ui.shutdown_all()
        if self.glass is not None:
            for hooks, fn in ((events.listeners, self.glass.listener),):
                if fn in hooks:
                    hooks.remove(fn)
            self.glass.quitting = True
            self.glass.close()
        if exit_process:
            os._exit(0)
        self.close()


def run(with_core=True):
    from . import app
    app.run(Pill, with_core=with_core)
