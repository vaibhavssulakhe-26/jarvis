"""Checks the glass window offscreen with fakes: sizes, menu collapse and expand, search, Enter, the streamed reply, the @ picker, the ADVANCED badge,
the failure line, pages that open in the globe screen, closing back to the pill and text contrast.
Run: QT_QPA_PLATFORM=offscreen python scripts/glass_check.py"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="jarvis-glass-"))
os.environ["JARVIS_DATA"] = str(tmp / "data")
os.environ["XDG_STATE_HOME"] = str(tmp / "state")
(tmp / "run").mkdir()
os.environ["XDG_RUNTIME_DIR"] = str(tmp / "run")
os.environ["NOTES_DIR"] = str(tmp / "notes")
os.environ["CODE_WORKSPACE"] = str(tmp / "work")
os.environ["JARVIS_DASH_TEST"] = "1"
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
from PyQt6.QtGui import QColor  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from jarvis import features  # noqa: E402
from jarvis.actions import events, tools  # noqa: E402,F401
from jarvis.core import main as core, state  # noqa: E402
from jarvis.ui import design, glass, pill, status  # noqa: E402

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


class FakeShell:
    def __init__(self):
        self.opened, self.sections, self.features, self.on_leave = [], [], [], None
        self.hub = mock.Mock(show_section=lambda s: self.sections.append(s))
        self.up = 0

    def open_page(self, key):
        self.opened.append(key)

    def bring_up(self):
        self.up += 1

    def run_feature(self, f):
        self.features.append(f.id)


app = QApplication.instance() or QApplication([])
p = pill.Pill(listen=False)
g = glass.Glass(p, listen=True)
p.glass = g
g.show()
pump()

check("opens at the design size, not always on top", (g.width(), g.height()) == design.GLASS_SIZE and not g.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
check("frameless and translucent", bool(g.windowFlags() & Qt.WindowType.FramelessWindowHint) and g.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
check("menu column is the expanded width", g.menu.width() == design.GLASS_MENU["wide"] and not g.collapsed, str(g.menu.width()))
check("menu lists Home, Chat, Notes, Models, 3D, Settings", [t for t, _ in glass.MENU] == ["Home", "Chat", "Notes", "Models", "3D", "Settings"])
check("Home is active with the accent bar", g.items["Home"].active and not g.items["Chat"].active)
check("two footer items sit below a divider", len(glass.FOOTER) == 2 and g.rule.isVisible())

# collapse and expand
g.fold.click()
pump()
check("collapse narrows the menu to icons", g.menu.width() == design.GLASS_MENU["narrow"] and g.collapsed and not g.search.isVisible())
check("icon-only items keep a tooltip and an accessible name", g.items["Notes"].text() == g.items["Notes"].glyph and g.items["Notes"].toolTip() == "Notes"
      and g.items["Notes"].accessibleName() == "Notes")
g.fold.click()
pump()
check("expand brings the labels back", g.menu.width() == design.GLASS_MENU["wide"] and "Notes" in g.items["Notes"].text() and g.search.isVisible())

# search
g.search.setText("not")
pump()
check("search filters the menu", [t for t, i in g.items.items() if not i.isHidden()] == ["Notes"], str([t for t, i in g.items.items() if not i.isHidden()]))
check("and lists registry commands", len(g.found) > 0 and g.results.isVisible() and g.results.count() == len(g.found))
shell = FakeShell()
with mock.patch.object(g, "_shell", return_value=shell):
    QTest.keyClick(g.search, Qt.Key.Key_Return)
    pump()
check("Enter runs the first match: Notes opens in the globe screen", shell.opened == ["Notes"] and shell.up == 1 and g.where == "Notes", str(shell.opened))
g.show()
g.select("Home")
g.search.setText("models")
with mock.patch.object(g, "_shell", return_value=shell):
    g.run_first()
check("Models opens the Settings models section", shell.opened[-1] == "Settings" and shell.sections[-1] == "models")
g.show()
g.search.setText("low power")
pump()
check("a registry-only match is offered", any(f.id and "power" in f.title.lower() for f in g.found))
with mock.patch.object(g, "_shell", return_value=shell):
    g.run_first()
check("Enter runs the first registry entry", len(shell.features) == 1)
g.show()
g.search.clear()
check("clearing the search shows the whole menu", all(not i.isHidden() for i in g.items.values()))
g.select("3D")
check("a page that does not exist yet says so", "next phase" in g.soon.text() and g.stack.currentWidget() is g.soon)
with mock.patch.object(g, "_shell", return_value=shell):
    g.select("Settings")
check("Settings opens in the globe screen", shell.opened == ["Notes", "Settings", "Settings"], str(shell.opened))
g.show()
g.select("Chat")
check("Chat shows the built-in page", g.stack.currentWidget() is g.chat and g.where == "Chat")

# keyboard navigation
g.items["Home"].setFocus()
QTest.keyClick(g.items["Home"], Qt.Key.Key_Down)
check("Down moves menu focus", g.items["Chat"].hasFocus() or g.focusWidget() is g.items["Chat"])
check("focus ring styled on menu items", "focus" in g.items["Chat"].styleSheet() and design.ACCENT in g.items["Chat"].styleSheet())

# status
S = status.Snapshot
for key, snap in {"idle": S(paused=True), "waiting": S(), "listening": S(hearing=True), "thinking": S(thinking=True), "speaking": S(speaking=True), "muted": S(muted=True)}.items():
    g.poll(snap)
    check(f"status {key} shows its label", g.state_key == key and g.status.text() == glass.STATES[key][1])
state.update(paused=False)
g.state_key = "waiting"
g.toggle_mic()
check("the mic button pauses listening", state.read()["paused"] is True)
state.update(paused=False)

# @ picker
g.select("Home")
g.entry.setPlainText("@")
pump()
check("@ lists the registry modes", [m[0] for m in g.modes] == [m[0] for m in features.MODES] and g.picker.isVisible())
g.entry.setPlainText("@no")
pump()
g.picker.setCurrentRow(0)
g.choose()
check("choosing a mode inserts its tag", g.entry.toPlainText() == "@notes " and not g.picker.isVisible())
g.entry.clear()


# sending and streaming
def fake_handle(text):
    fake_handle.seen.append(text)
    events.emit("tier", "advanced" if text.startswith("use advanced") else "local model")
    events.emit("stream", "First sentence. Second sen")
    events.emit("stream", "tence here.")
    events.emit("stream_end", "")


fake_handle.seen = []
with mock.patch.object(core, "handle", fake_handle):
    g.entry.setPlainText("hello there")
    QTest.keyClick(g.entry, Qt.Key.Key_Return)
    pump(0.4)
    check("Enter sends and clears the box", fake_handle.seen == ["hello there"] and g.entry.toPlainText() == "")
    texts = [(r, l.text()) for r, l in g.messages]
    check("the question and the streamed reply sit in the history", texts == [("you", "hello there"), ("jarvis", "First sentence. Second sentence here.")], str(texts))
    check("a local reply has no ADVANCED badge", not g.badge.isVisible())
    g.entry.setPlainText("@advanced explain tides")
    QTest.keyClick(g.entry, Qt.Key.Key_Return)
    pump(0.4)
    check("@advanced expands to the advanced phrase", fake_handle.seen[-1] == "use advanced explain tides")
    check("an advanced reply shows the ADVANCED badge", g.badge.isVisible())
check("history keeps the whole session", len(g.messages) == 4)

# streaming shows finished sentences only
events.emit("you", "stream test")
events.emit("stream", "Done one. Half a sen")
pump(0.1)
check("while streaming only finished sentences show", g.messages[-1][1].text() == "Done one.", g.messages[-1][1].text())
events.emit("stream_end", "")
pump(0.1)
check("the rest appears at the end", g.messages[-1][1].text() == "Done one. Half a sen")

# the failure line
events.emit("you", "something")
events.emit("sys", "no answer after 61 s (timeout): llama3.2:1b at http://localhost:11434")
pump(0.1)
check("a failure shows the exact reason", g.problem.isVisible() and "timeout" in g.problem.text() and "11434" in g.problem.text())
events.emit("sys", "Say Hey Jarvis, or type below.")
events.emit("you", "again")
pump(0.1)
check("the reason clears with the next command", not g.problem.isVisible())
g.run_feature(features.Feature("x", "Gone", "", features.TOOL, ("unavailable",), False, "not built yet"))
check("an unavailable entry shows its reason", g.problem.isVisible() and g.problem.text() == "not built yet")

# window controls and closing
p.hide()
g.closer.click()
pump()
check("close hides the glass window and returns to the pill, without quitting", not g.isVisible() and p.isVisible() and not p.quitting)
g.bring_up()
check("bring up shows the glass window and hides the pill", g.isVisible() and not p.isVisible())
g.minimise.click()
pump()
check("minimise does not hide the pill or quit", p.quitting is False)
g.showNormal()
check("both window controls exist and are labelled", g.minimise.accessibleName() == "Minimise" and "pill" in g.closer.accessibleName())

# contrast: text over the translucent surface, worst case over a white or a black desktop
def over(fg_bg, backdrop):
    a = design.GLASS_ALPHA / 255
    c, b = QColor(fg_bg), QColor(backdrop)
    return "#%02x%02x%02x" % tuple(round(x * a + y * (1 - a)) for x, y in ((c.red(), b.red()), (c.green(), b.green()), (c.blue(), b.blue())))


worst = [over(base, desk) for base in (design.BG_DEPTH, design.BG) for desk in ("#ffffff", "#000000")]
for name, fg in (("text", design.TEXT), ("dim", design.DIM), ("accent", design.ACCENT), ("warn", design.WARN), ("error", design.ERROR)):
    low = min(design.contrast(fg, s) for s in worst)
    check(f"{name} text reads at 4.5:1 over the translucent surface", low >= design.MIN_CONTRAST, f"{low:.1f}")
check("on-accent text reads on the badge and the active mic", design.contrast(design.ON_ACCENT, design.ACCENT) >= design.MIN_CONTRAST)

# low power and reduced motion slow the poll
with mock.patch.object(design, "low_power", return_value=True):
    g.poll(S())
check("low power slows the status poll", g.timer.interval() == glass.POLL_LOW_MS)

# quitting from the glass window goes through the pill
with mock.patch("jarvis.ui.ui.shutdown_all") as down:
    g.quit_all(exit_process=False)
check("quit from the glass window quits Jarvis", down.called and p.quitting)

check("no exception reached the Qt event loop", not problems, "".join(problems)[-500:])
sys.exit(1 if bad else 0)
