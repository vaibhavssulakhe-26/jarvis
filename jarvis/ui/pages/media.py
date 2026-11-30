"""Media: what mpv is playing, the controls, volume and the queue."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QListWidget, QPushButton, QSlider

from ...actions import mpvctl, play
from .common import Page, Panel, cap, title, value_label


class Media(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Media"))
        now = Panel("Now playing")
        self.now_title = value_label("nothing playing", big=True)
        self.pos = value_label("")
        now.box.addWidget(self.now_title)
        now.box.addWidget(self.pos)
        controls = QHBoxLayout()
        for text, fn in (("Pause / resume", lambda: mpvctl.send("cycle", "pause")), ("Next", lambda: ctx.run("next")),
                         ("Back 10s", lambda: mpvctl.seek(-10)), ("Forward 10s", lambda: mpvctl.seek(10)), ("Stop", mpvctl.stop)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, f=fn: f())
            controls.addWidget(b)
        now.box.addLayout(controls)
        vol = QHBoxLayout()
        vol.addWidget(cap("Volume"))
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setAccessibleName("Player volume")
        self.vol.valueChanged.connect(lambda v: mpvctl.send("set_property", "volume", v))
        vol.addWidget(self.vol, 1)
        now.box.addLayout(vol)
        queue = Panel("Queue")
        self.queue = QListWidget()
        self.queue.setAccessibleName("Queue")
        queue.box.addWidget(self.queue)
        self.root.addWidget(now)
        self.root.addWidget(queue, 1)

    def refresh(self):
        current = play.now()
        if current is None:
            self.now_title.setText("nothing playing")
            self.pos.setText("")
            index = -1
        else:
            item, index = current
            name = item.get("title") or (mpvctl.send("get_property", "media-title") or {}).get("data") or "playing"
            p = (mpvctl.send("get_property", "time-pos") or {}).get("data")
            d = (mpvctl.send("get_property", "duration") or {}).get("data")
            paused = (mpvctl.send("get_property", "pause") or {}).get("data")
            self.now_title.setText(str(name)[:80])
            if isinstance(p, (int, float)) and isinstance(d, (int, float)):
                self.pos.setText(f"{int(p) // 60}:{int(p) % 60:02d} / {int(d) // 60}:{int(d) % 60:02d}" + ("  paused" if paused else ""))
            v = (mpvctl.send("get_property", "volume") or {}).get("data")
            if isinstance(v, (int, float)) and not self.vol.isSliderDown():
                self.vol.blockSignals(True)
                self.vol.setValue(int(min(100, v)))
                self.vol.blockSignals(False)
        self.queue.clear()
        for i, item in enumerate(play._state.get("results") or []):
            self.queue.addItem(f"{'>' if i == index else ' '} {str(item.get('title', item))[:90]}")
