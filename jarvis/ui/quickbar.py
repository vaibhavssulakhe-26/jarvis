"""The default window: a small bar with a text box, a mic button, a status line and the last reply. It runs inside the same process as the voice loop and
builds nothing else until Expand or Settings is used, which create the globe screen (`shell.Shell`) on first use. Closing the globe brings the bar back.
No always-on-top and no window placement: a normal window, dragged by its title strip (or by the system title bar)."""
import threading
import time
import traceback

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from .. import features
from ..actions import events
from ..core import config, state
from . import design, status

WIDTH, HEIGHT = 480, 150
MIN_WIDTH, MIN_HEIGHT = 420, 140
MAX_LINES = 4
POLL_MS, POLL_LOW_MS = 500, 1000
ERROR_WORDS = ("error", "stopped", "failed", "no answer", "could not")

# state name -> (shape, label); the shape differs per state so colour is never the only cue
STATES = {
    "idle": ("○", "Idle, mic off"),
    "waiting": ("◎", "Listening for wake word"),
    "listening": ("◉", "Listening to you"),
    "thinking": ("◐", "Thinking"),
    "speaking": ("▶", "Speaking"),
    "muted": ("⊘", "Muted"),
}


def resolve(snap):
    """One key of STATES from a status.Snapshot: muted and a switched-off mic outrank what Jarvis is doing."""
    if snap.paused:
        return "idle"
    if snap.muted:
        return "muted"
    if snap.speaking:
        return "speaking"
    if snap.thinking:
        return "thinking"
    return "listening" if snap.hearing else "waiting"


def current():
    """The live Snapshot, read from the state file, the voice and the ears (no provider calls)."""
    from ..voice import voice
    st = state.read()
    return status.Snapshot(
        paused=bool(st["paused"]), muted=bool(st["muted"]), speaking=voice.SPEAKING.is_set(), hearing=bool(getattr(events, "hearing", False)),
        thinking=st["activity"] == "thinking" and time.time() - float(st["activity_at"]) < status.THINK_SECONDS)


def first_run_problem():
    """One plain line when nothing can answer yet (no cloud key and no local model), else ''."""
    if not config.offline() and (config.get("GROQ_API_KEY") or config.get("OPENROUTER_API_KEY")):
        return ""
    from ..brain import registry
    if registry.installed_models():
        return ""
    return "No model is set up yet. Add GROQ_API_KEY to .env, or install Ollama and pull a small model."


class Bridge(QObject):
    event = pyqtSignal(str, str)
    notice = pyqtSignal(str)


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
        self.setAccessibleName("Ask Jarvis")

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
    """The title strip: dragging it asks the window system to move the window, which Wayland allows."""

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemMove()
        super().mousePressEvent(ev)


class QuickBar(QWidget):
    def __init__(self, listen=True, start_checks=True):
        super().__init__()
        self.setWindowTitle("JARVIS")
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.resize(WIDTH, HEIGHT)
        self.shell = None
        self.quitting = False
        self.sender = self._dispatch
        self.tier = ""
        self.reply = ""
        self.pending = ""
        self.streamed = False
        self.expanded = False
        self.state_key = ""
        self.modes = []
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self.bridge.notice.connect(self.show_notice)
        self._build()
        self._style()

        for keys, fn in (("Esc", self.clear), ("Ctrl+K", self.open_palette), ("Ctrl+Q", self.quit_all)):
            QShortcut(QKeySequence(keys), self).activated.connect(fn)
        self.listener = lambda kind, text: self.bridge.event.emit(kind, text)
        if listen:
            events.listeners.append(self.listener)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        self.poll()
        if start_checks:
            threading.Thread(target=self._first_run, daemon=True).start()

    # ---------- layout ----------
    def _build(self):
        root = QVBoxLayout(self)
        s = design.SPACE
        root.setContentsMargins(s["m"], s["s"], s["m"], s["s"])
        root.setSpacing(s["s"])

        top = QHBoxLayout()
        self.handle = Handle("JARVIS")
        self.handle.setObjectName("dim")
        self.handle.setToolTip("Drag to move")
        self.settings_btn = QPushButton("Settings")
        self.expand_btn = QPushButton("Expand")
        self.settings_btn.setToolTip("Open settings")
        self.expand_btn.setToolTip("Open the globe screen")
        top.addWidget(self.handle, 1)
        top.addWidget(self.settings_btn)
        top.addWidget(self.expand_btn)
        root.addLayout(top)

        row = QHBoxLayout()
        self.entry = Entry()
        self.mic = QPushButton("Mic")
        self.mic.setCheckable(True)
        self.mic.setAccessibleName("Microphone")
        self.send_btn = QPushButton("Send")
        row.addWidget(self.entry, 1)
        row.addWidget(self.mic)
        row.addWidget(self.send_btn)
        root.addLayout(row)

        self.picker = QListWidget()
        self.picker.setAccessibleName("Modes")
        self.picker.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.picker.hide()
        root.addWidget(self.picker)

        line = QHBoxLayout()
        self.dot = QLabel()
        self.status = QLabel()
        self.status.setAccessibleName("Status")
        line.addWidget(self.dot)
        line.addWidget(self.status, 1)
        self.badge = QLabel("ADVANCED")
        self.badge.hide()
        line.addWidget(self.badge)
        root.addLayout(line)

        self.area = QFrame()
        area = QHBoxLayout(self.area)
        area.setContentsMargins(0, 0, 0, 0)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text.setAccessibleName("Reply")
        self.arrow = QPushButton("▾")
        self.arrow.setAccessibleName("Show the whole reply")
        self.arrow.setFixedWidth(34)
        area.addWidget(self.text, 1, Qt.AlignmentFlag.AlignTop)
        area.addWidget(self.arrow, 0, Qt.AlignmentFlag.AlignTop)
        self.area.hide()
        root.addWidget(self.area)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setObjectName("problem")
        self.problem.hide()
        root.addWidget(self.problem)
        root.addStretch(1)

        self.entry.submitted.connect(self.send)
        self.entry.escaped.connect(self.clear)
        self.entry.step.connect(self.move_pick)
        self.entry.picked.connect(self.choose)
        self.entry.textChanged.connect(self.update_picker)
        self.picker.itemClicked.connect(lambda item: self.choose(item))
        self.send_btn.clicked.connect(self.send)
        self.mic.clicked.connect(self.toggle_mic)
        self.arrow.clicked.connect(self.toggle_reply)
        self.expand_btn.clicked.connect(lambda: self.open_shell())
        self.settings_btn.clicked.connect(lambda: self.open_shell("Settings", full=False))
        order = [self.entry, self.mic, self.send_btn, self.arrow, self.expand_btn, self.settings_btn]
        for a, b in zip(order, order[1:]):
            QWidget.setTabOrder(a, b)

    def _style(self):
        r = design.RADIUS
        self.setStyleSheet(design.qss() + f"""
        QuickBar {{ background: {design.BG}; }}
        QPlainTextEdit {{ background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.14); border-radius: {r['s']}px; padding: 6px 10px;
            color: {design.TEXT}; selection-background-color: {design.ACCENT}; selection-color: {design.ON_ACCENT}; }}
        QPlainTextEdit:focus {{ border: 2px solid {design.ACCENT}; padding: 5px 9px; }}
        QPushButton:checked {{ background: {design.ACCENT}; color: {design.ON_ACCENT}; }}
        QListWidget {{ background: {design.PANEL}; border-radius: {r['s']}px; }}
        QLabel#dim {{ color: {design.DIM}; }}
        QLabel#problem {{ color: {design.ERROR}; }}
        """)
        self.badge.setStyleSheet(f"color: {design.ON_ACCENT}; background: {design.ACCENT}; border-radius: {r['s']}px; padding: 1px 8px; font-weight: 600;")

    def fit(self):
        """Grow or shrink the height to what is showing; the width is the user's."""
        self.layout().activate()
        self.resize(self.width(), max(MIN_HEIGHT, self.sizeHint().height()))

    # ---------- status ----------
    def poll(self, snap=None):
        key = resolve(snap or current())
        self.set_state(key)
        self.timer.setInterval(POLL_LOW_MS if design.low_power() or design.reduced_motion() else POLL_MS)

    def set_state(self, key):
        shape, label = STATES[key]
        colour = {"idle": design.DIM, "waiting": design.OK, "listening": design.ACCENT, "thinking": design.WARN, "speaking": design.ACCENT, "muted": design.DIM}[key]
        self.state_key = key
        self.dot.setText(shape)
        self.dot.setStyleSheet(f"color: {colour}; font-size: 16px;")
        self.status.setText(label)
        self.mic.blockSignals(True)
        self.mic.setChecked(key != "idle")
        self.mic.blockSignals(False)
        self.mic.setText("Mic on" if key != "idle" else "Mic off")

    def toggle_mic(self):
        state.update(paused=self.state_key != "idle")
        self.poll()

    # ---------- sending ----------
    def send(self):
        text = features.expand_mode(self.entry.toPlainText().strip())
        self.entry.clear()
        if text.strip():
            self.sender(text)

    def _dispatch(self, text):
        events.emit("you", text)
        threading.Thread(target=self._run, args=(text,), daemon=True).start()

    @staticmethod
    def _run(text):
        from ..core import main as core
        try:
            core.handle(text)
        except Exception as e:
            events.emit("sys", f"error: {type(e).__name__}")
            traceback.print_exc()

    # ---------- the @ picker ----------
    def update_picker(self):
        text = self.entry.toPlainText()
        self.modes = []
        if text.startswith("@") and not any(c.isspace() for c in text):
            word = text[1:].lower()
            self.modes = [m for m in features.modes() if m[0].startswith(word)]
        self.picker.clear()
        for tag, title, _prefix, ok, why in self.modes:
            item = QListWidgetItem(f"@{tag}   {title}" + ("" if ok else f"   ({why})"))
            if not ok:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.picker.addItem(item)
        rows = len(self.modes)
        self.entry.picker_open = rows > 0
        self.picker.setVisible(rows > 0)
        if rows:
            self.picker.setFixedHeight(min(rows, 4) * 34 + 6)
            self.picker.setCurrentRow(next((i for i, m in enumerate(self.modes) if m[3]), 0))
        self.fit()

    def move_pick(self, delta):
        n = len(self.modes)
        row = self.picker.currentRow()
        for _ in range(n):
            row = (row + delta) % n
            if self.modes[row][3]:
                self.picker.setCurrentRow(row)
                return

    def choose(self, item=None):
        row = self.picker.row(item) if isinstance(item, QListWidgetItem) else self.picker.currentRow()
        if row < 0 or row >= len(self.modes) or not self.modes[row][3]:
            return
        self.entry.setPlainText(f"@{self.modes[row][0]} ")
        cursor = self.entry.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.entry.setTextCursor(cursor)
        self.entry.setFocus()

    # ---------- replies ----------
    def on_event(self, kind, text):
        if kind == "you":
            self.reply, self.pending, self.streamed, self.tier = "", "", False, ""
            self.problem.hide()
            self.badge.hide()
            self.area.hide()
            self.fit()
        elif kind == "tier":
            self.tier = text
        elif kind == "stream":
            self.streamed = True
            sentences, self.pending = _split(self.pending + text)
            if sentences:
                self.set_reply((self.reply + " " + sentences).strip())
        elif kind == "stream_end":
            if self.pending.strip():
                self.set_reply((self.reply + " " + self.pending).strip())
            self.pending = ""
        elif kind == "jarvis":
            self.set_reply(text)
        elif kind == "sys" and any(w in text.lower() for w in ERROR_WORDS):
            self.problem.setText(text)
            self.problem.show()
            self.fit()

    def set_reply(self, text):
        self.reply = text
        self.text.setText(text)
        self.badge.setVisible(self.tier == "advanced")
        self.area.show()
        self.layout_reply()

    def show_notice(self, text):
        if not self.reply:
            self.set_reply(text)

    def _lines_needed(self):
        fm = self.text.fontMetrics()
        width = max(120, self.text.width() or self.width() - 90)
        rect = fm.boundingRect(0, 0, width, 100000, int(Qt.TextFlag.TextWordWrap), self.reply)
        return max(1, round(rect.height() / max(1, fm.lineSpacing())))

    def layout_reply(self):
        line = self.text.fontMetrics().lineSpacing()
        long = self._lines_needed() > MAX_LINES
        self.arrow.setVisible(long)
        self.arrow.setText("▴" if self.expanded else "▾")
        self.arrow.setAccessibleName("Show less" if self.expanded else "Show the whole reply")
        self.text.setMaximumHeight(16777215 if self.expanded or not long else line * MAX_LINES + 2)
        self.text.setMinimumHeight(0 if not long or self.expanded else line * MAX_LINES + 2)
        self.fit()

    def toggle_reply(self):
        self.expanded = not self.expanded
        self.layout_reply()

    def clear(self):
        self.entry.clear()
        self.expanded = False
        if self.reply:
            self.layout_reply()
        self.entry.setFocus()

    def _first_run(self):
        try:
            line = first_run_problem()
        except Exception:
            return
        if line:
            self.bridge.notice.emit(line)

    # ---------- the globe screen and settings ----------
    def _globe(self):
        if self.shell is None:
            from .shell import Shell
            self.shell = Shell()
            self.shell.on_leave = self.return_here
        return self.shell

    def open_shell(self, page=None, full=True):
        shell = self._globe()
        self.hide()
        if page:
            shell.open_page(page)
        if full and not page:
            shell.present()
        else:
            shell.bring_up()
        return shell

    def return_here(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.entry.setFocus()

    def open_palette(self):
        self.open_shell().open_palette()

    # ---------- showing and quitting ----------
    def present(self):
        self.show()
        self.entry.setFocus()

    def bring_up(self):
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        if self.quitting:
            ev.accept()
        else:
            ev.ignore()
            self.quit_all()

    def quit_all(self, exit_process=True):
        self.quitting = True
        if self.listener in events.listeners:
            events.listeners.remove(self.listener)
        if self.shell is not None:
            self.shell.quit_all(exit_process=exit_process)
        else:
            import os
            from . import ui
            state.update(activity="idle")
            ui.shutdown_all()
            if exit_process:
                os._exit(0)
        self.close()


def _split(text):
    """(finished sentences, the unfinished rest) while text is still arriving."""
    from ..voice import speech
    done, rest = speech.split(text, final=False)
    return (" ".join(done) if isinstance(done, (list, tuple)) else done), rest


def run(with_core=True):
    from .dashboard import window
    window.run(with_core=with_core, make=QuickBar)
