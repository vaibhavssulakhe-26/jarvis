"""Checks the edge pill offscreen with fakes: size, the six status labels, the usage rings and their 80 and 100 percent colours from a fake usage store,
the gear, closing, the reply popover and the startup flags. Run: QT_QPA_PLATFORM=offscreen python scripts/pill_check.py"""
import io
import json
import os
import sys
import tempfile
import time
import traceback
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="jarvis-pill-"))
os.environ["JARVIS_DATA"] = str(tmp / "data")
os.environ["XDG_STATE_HOME"] = str(tmp / "state")
(tmp / "run").mkdir()
os.environ["XDG_RUNTIME_DIR"] = str(tmp / "run")
os.environ["NOTES_DIR"] = str(tmp / "notes")
os.environ["CODE_WORKSPACE"] = str(tmp / "work")
os.environ["JARVIS_DASH_TEST"] = "1"
os.environ["ADVANCED_DAILY"] = "40"
os.environ["GROQ_DAILY_TOKENS"] = "1000"
os.environ["OPENROUTER_DAILY_CALLS"] = ""
for d in ("notes", "work", "data"):
    (tmp / d).mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

problems = []


def _hook(t, v, tb):
    problems.append("".join(traceback.format_exception(t, v, tb)))
    traceback.print_exception(t, v, tb)


sys.excepthook = _hook

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from jarvis.actions import events  # noqa: E402
from jarvis.core import config, main as core, state  # noqa: E402
from jarvis.ui import design, pill, status  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


def pump(seconds=0.1):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def usage(**rows):
    (config.DATA / "usage.json").write_text(json.dumps({datetime.now().strftime("%Y-%m-%d"): rows}), encoding="utf-8")


class FakeGlass(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner, self.quitting = owner, False
        self.listener = lambda *a: None
        self.shown = 0

    def bring_up(self):
        self.shown += 1
        self.show()

    def closeEvent(self, ev):
        if self.quitting:
            ev.accept()
        else:
            ev.ignore()
            self.hide()
            self.owner.return_here()


app = QApplication.instance() or QApplication([])
usage(advanced={"calls": 10, "tokens": 0}, groq={"calls": 3, "tokens": 500})
p = pill.Pill(listen=True, glass_factory=FakeGlass)
p.show()
pump()

# the pill is 84 px wide now: it holds the three usage rings, the gear and the avatar slot side by side; 96 stops it growing past a bar
check("pill is a slim vertical bar", (p.width(), p.height()) == design.PILL_SIZE and 56 <= p.width() <= 96 and 260 <= p.height() <= 300, f"{p.width()}x{p.height()}")
check("frameless and not always on top", bool(p.windowFlags() & Qt.WindowType.FramelessWindowHint) and not p.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

S = status.Snapshot
cases = {"idle": S(paused=True), "waiting": S(), "listening": S(hearing=True), "thinking": S(thinking=True), "speaking": S(speaking=True), "muted": S(muted=True),
         "error": S(error=True), "offline": S(offline=True)}
seen = {}
for key, snap in cases.items():
    p.poll(snap)
    short = status.STATES[key][1]
    seen[key] = p.status.text()
    check(f"state {key} reads '{short}'", p.state_key == key and short in p.status.text())
check("every state has its own label and shape", len(set(seen.values())) == 8 and len({t.split("\n")[0] for t in seen.values()}) == 8)
check("the six main labels are Idle, Wake word, Listening, Thinking, Speaking, Muted", [status.STATES[k][1] for k in ("idle", "waiting", "listening", "thinking", "speaking", "muted")]
      == ["Idle", "Wake word", "Listening", "Thinking", "Speaking", "Muted"])
fm = p.status.fontMetrics()
widest = max(max(fm.horizontalAdvance(line) for line in t.split("\n")) for t in seen.values())
check("no label is wider than the status button", widest <= p.status.width() - 6, f"{widest} px in {p.status.width()} px")
check("the status button spans the pill", p.status.width() >= p.width() - 6, f"{p.status.width()} of {p.width()}")

state.update(paused=False)
p.state_key = "waiting"
p.status.click()
check("clicking the status pauses the mic", state.read()["paused"] is True)
p.state_key = "idle"
p.status.click()
check("and a second click switches it on", state.read()["paused"] is False)

# rings from a fake usage store
rows = {r["key"]: r for r in pill.ring_data()}
check("three rings: advanced, groq, openrouter", list(rows) == ["advanced", "groq", "openrouter"])
check("advanced ring is 25 percent of 40 calls and says so", round(rows["advanced"]["percent"]) == 25 and rows["advanced"]["text"] == "25%" and "30 left" in rows["advanced"]["tip"], str(rows["advanced"]))
check("groq ring is 50 percent of its token cap", round(rows["groq"]["percent"]) == 50 and "500 of 1,000 tokens" in rows["groq"]["tip"], rows["groq"]["tip"])
check("a provider with no cap shows an empty ring and 'no cap'", rows["openrouter"]["text"] == "no cap" and not rows["openrouter"]["capped"] and "no daily cap" in rows["openrouter"]["tip"])
check("below 80 percent the ring is the accent", rows["groq"]["colour"] == design.ACCENT)
usage(advanced={"calls": 32, "tokens": 0}, groq={"calls": 1, "tokens": 1000})
rows = {r["key"]: r for r in pill.ring_data()}
check("80 percent turns the ring amber", rows["advanced"]["colour"] == design.WARN and rows["advanced"]["text"] == "80%")
check("100 percent turns the ring red", rows["groq"]["colour"] == design.ERROR and rows["groq"]["text"] == "100%")
check("the warning colours read on the pill", all(design.contrast(c, design.PANEL) >= design.MIN_CONTRAST for c in (design.WARN, design.ERROR, design.ACCENT, design.DIM)))
p.refresh_rings()
check("the rings carry the exact numbers in their tooltips", p.rings[0].toolTip() == rows["advanced"]["tip"] and "32 of 40" in p.rings[0].toolTip())
usage()
check("an empty store gives zero percent, not an error", pill.ring_data()[0]["percent"] == 0)

# gear, glass and closing
check("the main window is not built yet", p.glass is None)
p.gear.click()
pump()
check("the gear opens the glass window and the pill steps aside", p.glass is not None and p.glass.shown == 1 and p.glass.isVisible() and not p.isVisible())
p.glass.close()
pump()
check("closing the glass window returns to the pill", p.isVisible() and not p.glass.isVisible())
p.status.click()
check("clicking the pill body does nothing else", p.glass.shown == 1)

# the reply popover
events.emit("you", "hi")
pump(0.05)
p.on_event("jarvis", "Hello, this is a reply.")
pump(0.05)
check("a reply shows in the popover while the glass window is closed", p.popover.isVisible() and p.popover.label.text() == "Hello, this is a reply.")
check("the popover hides itself after a few seconds", p.popover.timer.isActive() and 4000 <= p.popover.timer.interval() <= 9000, str(p.popover.timer.interval()))
p.popover.hide()
p.glass.show()
p.on_event("jarvis", "Not shown while the window is open")
check("no popover while the main window is open", not p.popover.isVisible())
p.glass.hide()
p.on_event("sys", "no answer after 61 s (timeout): llama3.2:1b")
check("a failure reason shows in the popover", p.popover.isVisible() and "timeout" in p.popover.label.text())

# quitting
with mock.patch("jarvis.ui.ui.shutdown_all") as down, mock.patch.object(p.popover, "hide"):
    p.quit_all(exit_process=False)
check("closing the pill quits Jarvis", down.called and p.quitting)

# the one resolver
check("the resolver orders a fault above muted and speaking", status.resolve(S(error=True, speaking=True, muted=True)) == "error"
      and status.resolve(S(muted=True, speaking=True)) == "muted" and status.resolve(S(paused=True, error=True)) == "idle")
check("offline shows only when nothing else is going on", status.resolve(S(offline=True, thinking=True)) == "thinking" and status.resolve(S(offline=True)) == "offline")

# flags
with mock.patch("jarvis.ui.app.run") as pl, mock.patch.object(sys, "argv", ["jarvis"]):
    core.main()
check("no flag opens the main window", pl.called)
out = io.StringIO()
with mock.patch("jarvis.ui.pill.run") as pl, mock.patch.object(core, "start") as start, mock.patch.object(core, "listen") as listen, \
        mock.patch.object(sys, "argv", ["jarvis", "--help"]), redirect_stdout(out):
    core.main()
text = out.getvalue()
check("--help lists every flag and starts nothing", all(f in text for f in ("--text", "--no-ui", "--help")) and "--full" not in text and "--quickbar" not in text
      and not (pl.called or start.called or listen.called))

check("no exception reached the Qt event loop", not problems, "".join(problems)[-500:])
sys.exit(1 if bad else 0)
