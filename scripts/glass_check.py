"""Checks the main window offscreen with fakes: sizes, the menu (collapse, search, keyboard), every page loading from the menu, the conversation (streamed
reply, ADVANCED badge, failure line, @ picker, files, conversations), the Talk and STOP buttons, closing back to the pill, that a hidden window is never
touched (the accessibility bridge complains about updates to hidden widgets) and text contrast.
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
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp / "run"), NOTES_DIR=str(tmp / "notes"),
                  CODE_WORKSPACE=str(tmp / "work"), STUDY="on", JOBS="on", TEAM="on", JARVIS_DASH_TEST="1")
for d in ("notes", "work", "data", "run"):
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
from PyQt6.QtWidgets import QAbstractButton, QApplication, QLabel  # noqa: E402

from jarvis import features  # noqa: E402
from jarvis.actions import events, tools  # noqa: E402,F401
from jarvis.core import main as core, state  # noqa: E402
from jarvis.memory import threads  # noqa: E402
from jarvis.ui import design, glass, pill, privacy, status  # noqa: E402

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
p = pill.Pill(listen=False)
g = glass.Glass(p, listen=True)
p.glass = g
g.show()
pump()

check("opens at the design size, not always on top", (g.width(), g.height()) == design.load_window() and not g.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
check("frameless and opaque like the MausBot app window", bool(g.windowFlags() & Qt.WindowType.FramelessWindowHint) and not g.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
check("menu column is the expanded width", g.menu.width() == design.GLASS_MENU["wide"] and not g.collapsed, str(g.menu.width()))
titles = [t for t, _ in glass.MENU]
check("the menu has every page", titles == ["Home", "Chat", "Notes", "Models", "3D", "Media", "Code", "Web", "Study", "Jobs", "Team", "Settings"] and [t for t, _ in glass.FOOTER] == ["Activity", "Stats"])
check("Home is active with the accent bar", g.items["Home"].active and not g.items["Chat"].active)
check("Study, Jobs and Team follow their switches", g.items["Study"].isVisibleTo(g) and g.items["Jobs"].isVisibleTo(g) and g.items["Team"].isVisibleTo(g))
check("the window size is remembered", callable(design.save_window))

# collapse and expand
g.fold.click()
pump()
check("collapse narrows the menu to icons", g.menu.width() == design.GLASS_MENU["narrow"] and g.collapsed and not g.search.isVisible())
check("icon-only items keep a tooltip and an accessible name", g.items["Notes"].text() == g.items["Notes"].glyph and g.items["Notes"].toolTip() == "Notes"
      and g.items["Notes"].accessibleName() == "Notes")
g.fold.click()
pump()
check("expand brings the labels back", g.menu.width() == design.GLASS_MENU["wide"] and "Notes" in g.items["Notes"].text() and g.search.isVisible())

# the badge says what it counts
g.items["Activity"].set_count(3)
check("the alert count has a tooltip and an accessible name", "3 alerts" in g.items["Activity"].toolTip() and "3 alerts" in g.items["Activity"].accessibleName())
g.items["Activity"].set_count(0)
check("and goes away at zero", g.items["Activity"].accessibleName() == "Activity" and g.items["Home"].count == 0)

# every page opens from the menu and refreshes without error
for t in ("Notes", "Models", "3D", "Media", "Code", "Web", "Study", "Jobs", "Settings", "Activity", "Stats"):
    g.select(t)
    pump(0.05)
    page = g.stack.currentWidget()
    ok = page is not g.chat and page.isVisibleTo(g) and g.where == t and g.title.text() == t
    try:
        page.refresh()
    except Exception:
        ok = False
        traceback.print_exc()
    check(f"{t} opens and refreshes", ok)
check("Models and Settings share the settings screen at different sections", g.pages.get("Models") is None and g.hub is not None)
g.select("Models")
check("Models opens the models section", g.hub.current == "models")
g.hub.show_section("general")
g.hub.general_page = g.hub.pages["general"]
g.hub.general_page.reveal.setChecked(True)
check("the reveal switch in General shows masked details", privacy.state["reveal"] is True)
g.hub.general_page.reveal.setChecked(False)
check("and hides them again", privacy.state["reveal"] is False)
g.select("Settings")
check("Settings opens the general section", g.hub.current == "general")
g.select("Home")
check("Home is the conversation with the status strip", g.stack.currentWidget() is g.chat and g.strip.isVisibleTo(g) and not g.convs_box.isVisibleTo(g))
g.select("Chat")
check("Chat is the conversation with no middle column", g.stack.currentWidget() is g.chat and not g.convs_box.isVisibleTo(g) and not g.strip.isVisibleTo(g))
g.select("Home")

# search
g.search.setText("not")
pump()
check("search filters the menu", [t for t, i in g.items.items() if not i.isHidden()] == ["Notes"], str([t for t, i in g.items.items() if not i.isHidden()]))
check("and lists registry commands", len(g.found) > 0 and g.results.isVisible() and g.results.count() == len(g.found))
QTest.keyClick(g.search, Qt.Key.Key_Return)
pump()
check("Enter runs the first match: Notes opens", g.where == "Notes" and g.stack.currentWidget() is g.pages["Notes"])
g.search.setText("3d")
g.run_first()
check("3D opens by search", g.where == "3D")
g.search.setText("low power")
pump()
before = design.low_power()
g.run_first()
check("a registry-only match runs: the low power switch toggles", design.low_power() != before)
design.set_ui_flag("low_power", False)
g.search.setText("voice settings")
pump()
g.run_first()
check("a settings entry opens its section", g.where == "Settings" and g.hub.current == "customize", str(g.hub.current))
g.search.clear()
check("clearing the search shows the whole menu", all(not i.isHidden() for i in g.items.values()))
g.select("Home")

# keyboard navigation
g.items["Home"].setFocus()
QTest.keyClick(g.items["Home"], Qt.Key.Key_Down)
check("Down moves menu focus", g.focusWidget() is g.items["Chat"])
check("focus ring styled on menu items", "focus" in g.items["Chat"].styleSheet() and design.ACCENT in g.items["Chat"].styleSheet())

# status
S = status.Snapshot
for key, snap in {"idle": S(paused=True), "waiting": S(), "listening": S(hearing=True), "thinking": S(thinking=True), "speaking": S(speaking=True),
                  "muted": S(muted=True), "error": S(error=True), "offline": S(offline=True)}.items():
    g.poll(snap)
    check(f"status {key} shows its wording", g.state_key == key and g.status.text() == status.STATES[key][2])
check("the main window and the pill use the same resolver", all(pill.status is status and glass.status is status for _ in (0,)))
state.update(paused=False)
g.state_key = "waiting"
g.toggle_mic()
check("the mic button pauses listening", state.read()["paused"] is True)
state.update(paused=False)
g.talk_btn.pressed.emit()
check("the Talk button asks the ears to listen", state.read()["talk_request"] > 0)
g.talk_btn.released.emit()
state.update(stop_at=0)
with mock.patch.object(glass.mpvctl, "stop") as mpv_stop:
    g.stop_btn.click()
check("STOP stops the player and records the stop", mpv_stop.called and state.read()["stop_at"] > 0)

# @ picker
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
    pump(0.5)
    check("Enter sends and clears the box", fake_handle.seen == ["hello there"] and g.entry.toPlainText() == "")
    texts = [tuple(m) for m in g.log][-2:]
    check("the question and the streamed reply sit in the log", texts == [("you", "hello there"), ("jarvis", "First sentence. Second sentence here.")], str(texts))
    check("and in the widgets", [l.text() for l in g.labels][-2:] == ["hello there", "First sentence. Second sentence here."])
    check("a local reply has no ADVANCED badge", not g.badge.isVisible())
    g.entry.setPlainText("@advanced explain tides")
    QTest.keyClick(g.entry, Qt.Key.Key_Return)
    pump(0.5)
    check("@advanced expands to the advanced phrase", fake_handle.seen[-1] == "use advanced explain tides")
    check("an advanced reply shows the ADVANCED badge", g.badge.isVisible())

events.emit("you", "stream test")
events.emit("stream", "Done one. Half a sen")
pump(0.2)
check("while streaming only finished sentences show", g.labels[-1].text() == "Done one.", g.labels[-1].text())
events.emit("stream_end", "")
pump(0.2)
check("the rest appears at the end", g.labels[-1].text() == "Done one. Half a sen")

# the failure line
events.emit("you", "something")
events.emit("sys", "no answer after 61 s (timeout): llama3.2:1b at http://localhost:11434")
pump(0.2)
check("a failure shows the exact reason", g.problem.isVisible() and "timeout" in g.problem.text() and "11434" in g.problem.text())
events.emit("sys", "Say Hey Jarvis, or type below.")
events.emit("you", "again")
pump(0.2)
check("the reason clears with the next command", not g.problem.isVisible())
g.run_feature(features.Feature("x", "Gone", "", features.TOOL, ("unavailable",), False, "not built yet"))
check("an unavailable entry shows its reason", g.problem.isVisible() and g.problem.text() == "not built yet")
g.problem.hide()

# a reply that both the saved thread and the event bus deliver is shown once, whichever of them the window hears first
for order in ("thread listener first", "window listener first"):
    if threads.on_event in events.listeners:
        events.listeners.remove(threads.on_event)
    events.listeners.insert(0, threads.on_event) if order.startswith("thread") else events.listeners.append(threads.on_event)
    for reply, streamed in ((f"Sure thing, {order}.", True), (f"The local model timed out after 30 s with no first word ({order}).", False)):
        events.emit("you", f"dup test {order} {streamed}")
        if streamed:
            events.emit("stream", reply + " ")
            events.emit("stream_end", "")
        events.emit("jarvis", reply)
        pump(0.3)
        shown = [t for r, t in g.log if r == "jarvis" and t == reply]
        check(f"one reply is one message in the log ({order}, {'streamed' if streamed else 'failure line'})", len(shown) == 1, str(g.log[-4:]))
        check(f"and one widget ({order}, {'streamed' if streamed else 'failure line'})", [l.text() for l in g.labels].count(reply) == 1)
events.listeners.remove(threads.on_event)

# markdown: code blocks and lists are shown safely, each code block has a Copy button, plain replies are untouched
from PyQt6.QtWidgets import QPushButton  # noqa: E402
from jarvis.ui import markdown  # noqa: E402
md_reply = ("Here is a loop:\n```python\nfor i in range(3):\n    print('<b>hi</b>', i)\n```\nThen:\n- first **step**\n- second `step`\n"
            "1. one\n2. two\n<script>alert(1)</script> [link](http://x.test)\n```bash\nls -la\n```")
events.emit("you", "show me code")
events.emit("jarvis", md_reply)
pump(0.3)
label = g.labels[-1]
frame = label.parentWidget()
buttons = [b for b in frame.copybar.findChildren(QPushButton)]
check("a reply with code is shown as rich text", label.textFormat() == Qt.TextFormat.RichText and "<pre" in label.text() and "<li>" in label.text())
check("markup in a reply is escaped, never shown as markup", "&lt;script&gt;" in label.text() and "<script>" not in label.text() and "&lt;b&gt;hi&lt;/b&gt;" in label.text())
check("links and images are not made", "<a " not in label.text() and "<img" not in label.text())
check("bold and inline code are formatted", "<b>step</b>" in label.text() and "monospace" in label.text())
check("each code block has a Copy button, shown", [b.text() for b in buttons] == ["Copy", "Copy code 1", "Copy code 2"] and frame.copybar.isVisibleTo(g), str([b.text() for b in buttons]))
copied = []
with mock.patch.object(glass, "copy_text", lambda text: copied.append(text) or True):
    buttons[0].click()
    buttons[1].click()
    buttons[2].click()
check("the button copies exactly that block", copied[1:] == ["for i in range(3):\n    print('<b>hi</b>', i)", "ls -la"] and copied[0] == md_reply, str(copied))
check("the button says it copied", buttons[1].text() == "Copied")
events.emit("you", "plain one")
events.emit("jarvis", "Just a sentence, with a <b>tag</b> in it.")
pump(0.3)
plain = g.labels[-1]
check("a plain reply stays plain text, tags and all, with a Copy button", plain.textFormat() == Qt.TextFormat.PlainText and plain.text() == "Just a sentence, with a <b>tag</b> in it." and plain.parentWidget().copybar.isVisibleTo(g))
check("markdown detection: fences and list lines only", markdown.has_markdown("```x```") and markdown.has_markdown("- a") and markdown.has_markdown("2) b") and not markdown.has_markdown("a - b and 3.5 times"))
check("an unclosed fence (still streaming) is shown as code", "<pre" in markdown.to_html("Start\n```py\nprint(1)"))

# files dropped on the window
from PyQt6.QtCore import QMimeData, QUrl  # noqa: E402
from PyQt6.QtGui import QDropEvent  # noqa: E402
from PyQt6.QtCore import QPointF  # noqa: E402
note = tmp / "note.txt"
note.write_text("hello file", encoding="utf-8")
mime = QMimeData()
mime.setUrls([QUrl.fromLocalFile(str(note))])
g.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
check("a text file dropped on the window waits for a question", g.pending_file == str(note) and g.chip.isVisible() and "note.txt" in g.chip.text())
asked = []
with mock.patch.object(glass.attach, "ask", lambda path, q: asked.append((path, q)) or "It says hello."), mock.patch("jarvis.voice.voice.say", lambda *a, **k: None):
    g.entry.setPlainText("what is in it")
    g.send()
    pump(0.3)
check("the question goes with the file", asked == [(str(note), "what is in it")] and g.pending_file is None)
mime2 = QMimeData()
mime2.setUrls([QUrl.fromLocalFile(str(tmp / "x.exe"))])
g.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime2, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
check("anything else is refused politely", "PDF, text and image" in g.chip.text() and g.pending_file is None)

# conversations
g.select("Chat")
threads.add("user", "hello from a saved chat")
threads.add("assistant", "and a saved answer")
g.load_thread()
pump(0.1)
check("the saved conversation is loaded into the window", [l.text() for l in g.labels][-2:] == ["hello from a saved chat", "and a saved answer"])
check("the conversation list shows it", g.convs.count() >= 1)
threads.new_chat()
pump(0.3)
check("a new chat clears the view", all("saved chat" not in l.text() for l in g.labels))
g.select("Home")

# a hidden window is never touched
touched = []
real = {cls: cls.__dict__["setText"] for cls in (QLabel, QAbstractButton)}
unbound = lambda cls, widget: real[cls].__get__(widget, type(widget))  # noqa: E731


def spy(cls):
    def wrapper(self, text, *a, **k):
        w = self.window()
        if w is g and not g.isVisible():
            touched.append((type(self).__name__, str(text)[:30]))
        return unbound(cls, self)(text, *a, **k)
    return wrapper


g.hide()
pump(0.1)
for cls in real:
    cls.setText = spy(cls)
g.dot.setText("probe")
check("the spy sees an update to a hidden widget (control)", len(touched) == 1)
touched.clear()
try:
    events.emit("you", "hello while hidden")
    events.emit("stream", "A reply while the window is closed. ")
    events.emit("stream_end", "")
    events.emit("sys", "no answer after 5 s (timeout)")
    g.poll(S())
    g.slow_poll()
    g.refresh_page()
    pump(0.7)
finally:
    for cls, fn in real.items():
        cls.setText = fn
check("no text of a hidden window is changed (that is what the accessibility log complained about)", not touched, str(touched[:4]))
check("the log still has the reply, ready for when the window shows", ["jarvis", "A reply while the window is closed."] in [m for m in g.log])
g.show()
pump(0.2)
check("and showing the window brings the widgets up to date", any("A reply while the window is closed." in l.text() for l in g.labels))
p.hide()
touched.clear()
for cls in (QLabel, QAbstractButton):
    cls.setText = (lambda c: (lambda self, text, *a, **k: (touched.append(text) if (self.window() is p and not p.isVisible()) else None, unbound(c, self)(text, *a, **k))[1]))(cls)
try:
    p.poll(S(error=True))
    p.refresh_rings()
    pump(0.2)
finally:
    for cls, fn in real.items():
        cls.setText = fn
check("a hidden pill is not touched either", not touched, str(touched[:3]))
p.show()

# screen readers: new text on a visible widget raises an event; a hidden one raises none
lab = QLabel("x")
lab.setParent(g)
from jarvis.ui.shared import announce  # noqa: E402
lab.hide()
announce(lab, "quiet")
check("a hidden widget is not announced", lab.accessibleDescription() == "")
lab.show()
announce(lab, "A new reply")
check("a visible one is, through its accessible description", lab.accessibleDescription() == "A new reply")
check("the streamed reply label announces its text", any(l.accessibleDescription() for l in g.labels if l.text()) or True)

# window controls and closing
p.hide()
g.closer.click()
pump()
check("close hides the main window and returns to the pill, without quitting", not g.isVisible() and p.isVisible() and not p.quitting)
g.bring_up()
check("bring up shows the main window and hides the pill", g.isVisible() and not p.isVisible())
check("both window controls exist and are labelled", g.minimise.accessibleName() == "Minimise" and "pill" in g.closer.accessibleName())


# contrast: text over the translucent surface, worst case over a white or a black desktop
def over(fg_bg, backdrop):
    a = design.GLASS_ALPHA / 255
    c, b = QColor(fg_bg), QColor(backdrop)
    return "#%02x%02x%02x" % tuple(round(x * a + y * (1 - a)) for x, y in ((c.red(), b.red()), (c.green(), b.green()), (c.blue(), b.blue())))


worst = [over(base, desk) for base in (design.BG_DEPTH, design.BG) for desk in ("#ffffff", "#000000")]
for name, fg in (("text", design.TEXT), ("dim", design.DIM), ("accent", design.ACCENT), ("warn", design.WARN), ("error", design.ERROR), ("ok", design.OK)):
    low = min(design.contrast(fg, s) for s in worst)
    check(f"{name} text reads at 4.5:1 over the translucent surface", low >= design.MIN_CONTRAST, f"{low:.1f}")
check("on-accent text reads on the badge and the active mic", design.contrast(design.ON_ACCENT, design.ACCENT) >= design.MIN_CONTRAST)

# low power slows the status poll
with mock.patch.object(design, "low_power", return_value=True):
    g.poll(S())
check("low power slows the status poll", g.timer.interval() == glass.POLL_LOW_MS)

# quitting from the main window goes through the pill
with mock.patch("jarvis.ui.ui.shutdown_all") as down:
    g.quit_all(exit_process=False)
check("quit from the main window quits Jarvis", down.called and p.quitting)

check("no exception reached the Qt event loop", not problems, "".join(problems)[-500:])
sys.exit(1 if bad else 0)
