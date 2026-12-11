"""The full-window call view: the orb, live captions, a visible mic indicator, mic mute, a text button and End call. Nothing else.

It is only a view: starting, muting and ending go through voice/call.py, so the same rules (explicit start, silence timeout, mic released on
end) hold whether the call was started here or by voice."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..actions import events
from ..voice import call
from . import design
from .captions import CaptionBar
from .orb import OrbWidget


ORB_MAX = 220
ORB_MIN = 96


class CallView(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setObjectName("callView")
        self.setAutoFillBackground(True)
        self.setStyleSheet(f"#callView {{ background: {design.BG}; }}")
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 28)
        box.setSpacing(design.SPACE["m"])
        top = QHBoxLayout()
        self.scenario = QLabel("")
        self.scenario.setObjectName("dim")
        self.scenario.setAccessibleName("Call type")
        self.mic = QLabel("")
        self.mic.setAccessibleName("Microphone state")
        top.addWidget(self.scenario)
        top.addStretch(1)
        top.addWidget(self.mic)
        box.addLayout(top)
        box.addStretch(1)
        self.orb = OrbWidget(ORB_MAX)
        box.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignHCenter)
        self.caption = CaptionBar(size=22)
        self.holder = QWidget()
        self.holder.setMinimumHeight(72)
        held = QVBoxLayout(self.holder)
        held.setContentsMargins(0, 0, 0, 0)
        held.addWidget(self.caption)
        box.addWidget(self.holder)
        box.addStretch(1)
        self.typing = QLineEdit()
        self.typing.setPlaceholderText("Type to Jarvis and press Enter")
        self.typing.setAccessibleName("Type during the call")
        self.typing.returnPressed.connect(self.send_text)
        self.typing.hide()
        box.addWidget(self.typing)
        row = QHBoxLayout()
        row.addStretch(1)
        self.mute = QPushButton("Mute mic")
        self.mute.setCheckable(True)
        self.mute.setAccessibleName("Mute the microphone")
        self.mute.toggled.connect(self.on_mute)
        self.type_btn = QPushButton("Type")
        self.type_btn.setAccessibleName("Type a message")
        self.type_btn.clicked.connect(self.toggle_typing)
        self.end_btn = QPushButton("End call")
        self.end_btn.setAccessibleName("End the call")
        self.end_btn.setStyleSheet(f"QPushButton {{ background: {design.ERROR}; color: #121212; font-weight: 600; padding: 10px 22px; border-radius: 20px; }}")
        self.end_btn.clicked.connect(lambda: call.end("ended"))
        for b in (self.mute, self.type_btn):
            b.setStyleSheet("QPushButton { padding: 10px 22px; border-radius: 20px; background: #1f1f1f; border: 1px solid rgba(245,245,245,0.1); }"
                            "QPushButton:checked { background: #3a2a2a; }")
            row.addWidget(b)
        row.addWidget(self.end_btn)
        row.addStretch(1)
        box.addLayout(row)
        self.hide()

    def fit(self):
        """The orb is at most ORB_MAX px and shrinks on a short window so the caption and the control row always stay on screen."""
        size = max(ORB_MIN, min(ORB_MAX, self.height() - 330))
        self.orb.setFixedSize(size, size)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def open(self):
        self.setGeometry(self.window_.rect())
        self.fit()
        self.mute.blockSignals(True)
        self.mute.setChecked(False)
        self.mute.blockSignals(False)
        self.typing.hide()
        self.caption.clear()
        self.raise_()
        self.show()
        self.refresh()
        self.end_btn.setFocus()

    def close_view(self):
        self.caption.clear()
        self.hide()

    def on_mute(self, on):
        call.set_muted(on)
        self.refresh()

    def toggle_typing(self):
        self.typing.setVisible(not self.typing.isVisible())
        if self.typing.isVisible():
            self.typing.setFocus()

    def send_text(self):
        text = self.typing.text().strip()
        self.typing.clear()
        if text and call.active():
            call.touch()
            events.via[0] = "typed"
            self.window_.sender(text)

    def refresh(self, snap=None, key=None):
        """Called from the window's poll while the view is visible."""
        if not self.isVisible():
            return
        if call.mic_muted():
            self.mic.setText("○ Mic muted")
            self.mic.setStyleSheet(f"color: {design.DIM}; font-weight: 600;")
        else:
            self.mic.setText("● Mic live")
            self.mic.setStyleSheet(f"color: {design.ERROR}; font-weight: 600;")
        self.scenario.setText(call.SCENARIOS[call.scenario()][0])
        if key is not None:
            self.orb.set_state(key)
        if snap is not None:
            self.orb.set_level(snap.out_level)
