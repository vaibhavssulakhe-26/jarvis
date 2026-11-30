"""The default window: a small bar with a text box, a mic button, a status line and the last reply. It runs inside the same process as the voice loop and
builds nothing else until Expand or Settings is used, which create the globe screen (`shell.Shell`) on first use. Closing the globe brings the bar back.
No always-on-top and no window placement: a normal window, dragged by its title strip (or by the system title bar)."""
import threading

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from .. import features
from ..actions import events
from ..core import config, state
from . import design
from .shared import (STATES, Bridge, Entry, Handle, ReplyState, current, dispatch, first_available, mode_label, mode_text, modes_for, resolve,  # noqa: F401
                     step_mode)

WIDTH, HEIGHT = 480, 150
MIN_WIDTH, MIN_HEIGHT = 420, 140
MAX_LINES = 4
POLL_MS, POLL_LOW_MS = 500, 1000

def first_run_problem():
    """One plain line when nothing can answer yet (no cloud key and no local model), else ''."""
    if not config.offline() and (config.get("GROQ_API_KEY") or config.get("OPENROUTER_API_KEY")):
        return ""
    from ..brain import registry
    if registry.installed_models():
        return ""
    return "No model is set up yet. Add GROQ_API_KEY to .env, or install Ollama and pull a small model."


class QuickBar(QWidget):
    def __init__(self, listen=True, start_checks=True):
        super().__init__()
        self.setWindowTitle("JARVIS")
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.resize(WIDTH, HEIGHT)
        self.shell = None
        self.quitting = False
        self.sender = dispatch
        self.rs = ReplyState()
        self.reply = ""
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

    # ---------- the @ picker ----------
    def update_picker(self):
        text = self.entry.toPlainText()
        self.modes = modes_for(text)
        self.picker.clear()
        for mode in self.modes:
            item = QListWidgetItem(mode_label(mode))
            if not mode[3]:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.picker.addItem(item)
        rows = len(self.modes)
        self.entry.picker_open = rows > 0
        self.picker.setVisible(rows > 0)
        if rows:
            self.picker.setFixedHeight(min(rows, 4) * 34 + 6)
            self.picker.setCurrentRow(first_available(self.modes))
        self.fit()

    def move_pick(self, delta):
        self.picker.setCurrentRow(step_mode(self.modes, self.picker.currentRow(), delta))

    def choose(self, item=None):
        row = self.picker.row(item) if isinstance(item, QListWidgetItem) else self.picker.currentRow()
        text = mode_text(self.modes, row)
        if not text:
            return
        self.entry.setPlainText(text)
        cursor = self.entry.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.entry.setTextCursor(cursor)
        self.entry.setFocus()

    # ---------- replies ----------
    def on_event(self, kind, text):
        changed = self.rs.feed(kind, text)
        if kind == "you":
            self.reply = ""
            self.problem.hide()
            self.badge.hide()
            self.area.hide()
            self.fit()
        elif changed:
            self.set_reply(self.rs.reply)
        elif self.rs.problem and kind == "sys" and text == self.rs.problem:
            self.problem.setText(text)
            self.problem.show()
            self.fit()

    def set_reply(self, text):
        self.reply = text
        self.text.setText(text)
        self.badge.setVisible(self.rs.tier == "advanced")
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


def run(with_core=True):
    from .dashboard import window
    window.run(with_core=with_core, make=QuickBar)
