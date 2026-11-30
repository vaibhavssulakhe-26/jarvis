"""Checks the quick-bar offscreen with fakes: size, the status label for each state, the @ picker, sending, long replies, the ADVANCED badge, error lines,
the startup flags and --help. Run: QT_QPA_PLATFORM=offscreen python scripts/quickbar_check.py"""
import io
import os
import sys
import tempfile
import time
import traceback
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="jarvis-quickbar-"))
os.environ["JARVIS_DATA"] = str(tmp / "data")
os.environ["XDG_STATE_HOME"] = str(tmp / "state")
(tmp / "run").mkdir()
os.environ["XDG_RUNTIME_DIR"] = str(tmp / "run")
os.environ["NOTES_DIR"] = str(tmp / "notes")
os.environ["CODE_WORKSPACE"] = str(tmp / "work")
os.environ["JARVIS_DASH_TEST"] = "1"
os.environ["GROQ_API_KEY"] = "gsk_quickbar_check_value_123456"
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
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from jarvis import features  # noqa: E402
from jarvis.actions import events, tools  # noqa: E402,F401
from jarvis.core import main as core, state  # noqa: E402
from jarvis.ui import quickbar, status  # noqa: E402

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


app = QApplication.instance() or QApplication([])
q = quickbar.QuickBar(listen=True, start_checks=False)
q.show()
pump()

check("opens with the quick-bar size", q.width() == quickbar.WIDTH and q.height() == quickbar.HEIGHT, f"{q.width()}x{q.height()}")
check("size stays within limits", 400 <= q.width() <= 560 and 120 <= q.height() <= 200)
check("placeholder names the @ modes", "@" in q.entry.placeholderText())
check("no always-on-top flag", not q.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
check("the globe screen is not built yet", q.shell is None)

# status label for each state
S = status.Snapshot
cases = {
    "idle": S(paused=True), "waiting": S(), "listening": S(hearing=True), "thinking": S(thinking=True), "speaking": S(speaking=True),
    "muted": S(muted=True),
}
labels = {}
for key, snap in cases.items():
    q.poll(snap)
    labels[key] = q.status.text()
    check(f"state {key} shows '{quickbar.STATES[key][1]}'", q.state_key == key and q.status.text() == quickbar.STATES[key][1])
check("every state has its own label and shape", len(set(labels.values())) == 6 and len({v[0] for v in quickbar.STATES.values()}) == 6)
check("wake word and talking to you read differently", labels["waiting"] != labels["listening"] and "wake word" in labels["waiting"])
q.poll(cases["waiting"])
check("mic reads on when waiting for the wake word", q.mic.text() == "Mic on" and q.mic.isChecked())
q.poll(cases["idle"])
check("mic reads off when idle", q.mic.text() == "Mic off" and not q.mic.isChecked())
state.update(paused=False)
q.state_key = "waiting"
q.toggle_mic()
check("the mic button pauses listening", state.read()["paused"] is True)
q.state_key = "idle"
q.toggle_mic()
check("and switches it on again", state.read()["paused"] is False)

# the @ picker
q.entry.setPlainText("@")
pump()
tags = [m[0] for m in q.modes]
check("@ lists the registry modes", tags == [m[0] for m in features.MODES] and q.picker.isVisible() and q.picker.count() == len(features.MODES), str(tags))
check("modes follow the tool table", dict((m[0], m[3]) for m in features.modes())["model"] == ("make_model" in tools.TOOLS))
q.entry.setPlainText("@no")
pump()
check("the picker filters by what is typed", [m[0] for m in q.modes] == ["notes"])
q.picker.setCurrentRow(0)
q.choose()
check("choosing inserts the tag", q.entry.toPlainText() == "@notes " and not q.picker.isVisible())
check("tags become the words the router knows", features.expand_mode("@advanced explain tides") == "use advanced explain tides"
      and features.expand_mode("@notes physics") == "search my notes for physics" and features.expand_mode("hello @x") == "hello @x")
with mock.patch("jarvis.core.config.offline", return_value=True):
    check("advanced is marked unavailable offline", not dict((m[0], m[3]) for m in features.modes())["advanced"])
q.entry.clear()
pump()


# sending: the fake brain answers through the event bus
def fake_handle(text):
    fake_handle.seen.append(text)
    events.emit("tier", "advanced" if text.startswith("use advanced") else "local model")
    events.emit("jarvis", "Fake reply to " + text)


fake_handle.seen = []
with mock.patch.object(core, "handle", fake_handle):
    q.entry.setPlainText("hello there")
    QTest.keyClick(q.entry, Qt.Key.Key_Return)
    pump(0.4)
    check("Enter sends and clears the box", fake_handle.seen == ["hello there"] and q.entry.toPlainText() == "")
    check("the reply appears", q.area.isVisible() and q.text.text() == "Fake reply to hello there")
    check("a local reply has no ADVANCED badge", not q.badge.isVisible())
    q.entry.setPlainText("one")
    QTest.keyClick(q.entry, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    check("Shift+Enter adds a line and does not send", "\n" in q.entry.toPlainText() and fake_handle.seen == ["hello there"])
    q.entry.clear()
    q.entry.setPlainText("@advanced why is the sky blue")
    QTest.keyClick(q.entry, Qt.Key.Key_Return)
    pump(0.4)
    check("@advanced goes through the advanced words", fake_handle.seen[-1] == "use advanced why is the sky blue", str(fake_handle.seen))
    check("the ADVANCED badge appears for a cloud reply", q.badge.isVisible() and q.badge.text() == "ADVANCED")

# a streamed reply shows sentence by sentence
events.emit("you", "stream test")
pump(0.1)
events.emit("stream", "First sentence. Second sen")
pump(0.1)
check("a streamed reply shows finished sentences only", q.text.text() == "First sentence.", q.text.text())
events.emit("stream", "tence here.")
events.emit("stream_end", "")
pump(0.1)
check("the rest appears when the stream ends", q.text.text() == "First sentence. Second sentence here.", q.text.text())

# long replies collapse and expand
long = " ".join(f"This is sentence number {i} of a long answer." for i in range(30))
events.emit("jarvis", long)
pump(0.1)
line = q.text.fontMetrics().lineSpacing()
check("a long reply shows an expand arrow", q.arrow.isVisible())
check("collapsed to about four lines", q.text.maximumHeight() <= line * quickbar.MAX_LINES + 4, str(q.text.maximumHeight()))
small = q.height()
q.arrow.click()
pump(0.1)
check("the arrow expands the whole reply", q.expanded and q.text.maximumHeight() > line * 10 and q.height() > small)
q.arrow.click()
pump(0.1)
check("and collapses it again", not q.expanded and q.text.maximumHeight() <= line * quickbar.MAX_LINES + 4)
q.arrow.click()
QTest.keyClick(q.entry, Qt.Key.Key_Escape)
pump(0.1)
check("Esc clears and collapses", not q.expanded and q.entry.toPlainText() == "")
events.emit("jarvis", "Short.")
pump(0.1)
check("a short reply has no arrow", not q.arrow.isVisible())

# failures show the reason
events.emit("you", "something")
events.emit("sys", "no answer after 61 s (timeout): llama3.2:1b at http://localhost:11434")
pump(0.1)
check("a failure shows the exact reason", q.problem.isVisible() and "timeout" in q.problem.text() and "11434" in q.problem.text())
events.emit("sys", "Say Hey Jarvis, or type below.")
pump(0.05)
events.emit("you", "again")
pump(0.1)
check("the reason clears with the next command", not q.problem.isVisible())

# first run
with mock.patch.object(quickbar.config, "get", return_value=""), mock.patch("jarvis.brain.registry.installed_models", return_value=[]):
    line = quickbar.first_run_problem()
check("no key and no model gives one plain line", line.startswith("No model is set up") and "Traceback" not in line)
check("a key present gives no line", quickbar.first_run_problem() == "")
events.emit("you", "x")
pump(0.05)
q.bridge.notice.emit(line)
pump(0.05)
check("the line is shown in the reply area", q.text.text() == line)

# keyboard
order = []
w = q.entry
for _ in range(30):
    w = w.nextInFocusChain()
    order.append(w)
check("tab reaches mic, send and the buttons", all(b in order for b in (q.mic, q.send_btn, q.expand_btn, q.settings_btn)))
check("tab leaves the box instead of typing a tab", q.entry.tabChangesFocus())

# contrast of what the bar draws
from jarvis.ui import design  # noqa: E402
check("text, accent and status colours read at 4.5:1", all(design.contrast(fg, bg) >= 4.5 for fg, bg in (
    (design.TEXT, design.BG), (design.DIM, design.BG), (design.ACCENT, design.BG), (design.OK, design.BG), (design.WARN, design.BG),
    (design.ERROR, design.BG), (design.ON_ACCENT, design.ACCENT))))

# Expand opens the globe screen in this process; closing it returns here
fake = mock.MagicMock()
with mock.patch("jarvis.ui.shell.Shell", return_value=fake):
    q.open_shell()
    check("Expand builds the globe screen once", q.shell is fake and not q.isVisible() and fake.present.called)
    q.open_shell("Settings", full=False)
    check("Settings opens the settings page", fake.open_page.call_args.args == ("Settings",))
    check("the globe's close hook returns to the bar", fake.on_leave == q.return_here)
q.return_here()
pump(0.05)
check("closing the globe shows the bar again", q.isVisible())
q.shell = None

# startup flags and help
with mock.patch("jarvis.ui.quickbar.run") as quick, mock.patch("jarvis.ui.shell.run") as full, mock.patch.object(sys, "argv", ["jarvis", "--quickbar"]):
    core.main()
check("--quickbar opens the quick-bar", quick.called and not full.called)
with mock.patch("jarvis.ui.quickbar.run") as quick, mock.patch("jarvis.ui.shell.run") as full, mock.patch.object(sys, "argv", ["jarvis", "--full"]):
    core.main()
check("--full opens the globe screen", full.called and not quick.called)
out = io.StringIO()
with mock.patch("jarvis.ui.quickbar.run") as quick, mock.patch("jarvis.ui.shell.run") as full, mock.patch.object(core, "start") as start, \
        mock.patch.object(core, "listen") as listen, mock.patch.object(sys, "argv", ["jarvis", "--help"]), redirect_stdout(out):
    core.main()
check("--help prints the options and starts nothing", "--full" in out.getvalue() and "--text" in out.getvalue()
      and not (quick.called or full.called or start.called or listen.called))
check("--classic is gone", "--classic" not in out.getvalue() and "classic" not in open(root / "jarvis/core/main.py", encoding="utf-8").read().lower())

q.quitting = True
q.close()
check("no exception reached the Qt event loop", not problems, "".join(problems)[-500:])
sys.exit(1 if bad else 0)
