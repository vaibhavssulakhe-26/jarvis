"""Call quality: conversation-first routing, echo guard, stricter barge-in, filler clips, layout at two window sizes. Fakes only.
Run: python scripts/call_quality_check.py"""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-callq-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp / "run"), NOTES_DIR=str(tmp / "notes"),
                  CODE_WORKSPACE=str(tmp / "work"), QT_QPA_PLATFORM="offscreen", BRAIN_MODE="local_first", JARVIS_DASH_TEST="1")
for d in ("notes", "work", "data", "run", "state"):
    (tmp / d).mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from jarvis.actions import tools  # noqa: E402
from jarvis.brain import brain  # noqa: E402
from jarvis.core import main as core  # noqa: E402
from jarvis.ui import call_view as cv_mod  # noqa: E402
from jarvis.voice import call, echo, filler, gate, voice  # noqa: E402

app = QApplication.instance() or QApplication([])
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:200] if detail and not ok else ""))
    if not ok:
        bad.append(name)


# ---- conversation-first routing
for text in ("what's my battery", "play some jazz", "open the browser", "remind me at five", "turn off the lights", "send a message to mum", "create a note"):
    check(f"command: {text}", call.is_command(text))
for text in ("then Moir was saying battery is 100% full", "my battery joke was funny", "I opened a cafe once", "I think that is a great idea", "tell me about octopuses"):
    check(f"conversation: {text}", not call.is_command(text))

with mock.patch.object(voice, "stop"), mock.patch.object(voice, "say"):
    call.start("button")
    battery = []
    real = tools.TOOLS["battery"]["fn"]
    tools.TOOLS["battery"]["fn"] = lambda args: battery.append(1) or "ok"
    chats, turns = [], []
    try:
        with mock.patch.object(brain, "chat", lambda t, on_delta=None: chats.append(t) or {"action": "chat", "say": "Ha, a full battery is a rare thing."}), \
                mock.patch.object(core.agent, "turn", lambda t, n: turns.append(t) or ""), \
                mock.patch.object(core.agent, "pick", lambda t: ["battery"]):
            core._handle("then Moir was saying battery is 100% full")
            check("a sentence that only mentions the battery never calls the battery tool", not battery and not turns, str(battery))
            check("it is answered as plain chat", len(chats) == 1)
            core._handle("what's my battery")
            check("a clear request still reaches the router", len(turns) == 1 or battery, str((turns, battery)))
    finally:
        tools.TOOLS["battery"]["fn"] = real
    call.end("test")

# ---- echo guard and silence phantoms
with mock.patch.object(voice, "stop"):
    call.start("button")
    call.said("Octopuses have three hearts and blue blood.")
    call.said("That sounds like a long day, did you eat anything?")
    def judged(t):
        return gate.judge(t, "followup", calling=True)
    check("an exact echo of Jarvis is dropped", judged("Octopuses have three hearts and blue blood.") == (False, "echo of Jarvis"))
    check("a partial echo is dropped", not judged("three hearts and blue blood")[0])
    check("a slightly garbled echo is dropped", not judged("that sounds like a long day did you eat any thing")[0])
    check("a real question is taken", judged("do volcanoes make their own weather")[0])
    check("a reply that reuses one word is taken", judged("no I did not eat yet")[0])
    check("Hello. alone is dropped", not judged("Hello.")[0])
    check("Thank you. alone is dropped", not judged("Thank you.")[0])
    check("one uncertain word is dropped", not judged("mm")[0] and not judged("banana")[0])
    check("a short real answer is taken", judged("yes")[0] and judged("go on")[0])
    call.end("test")
check("the echo memory is cleared when the call ends", not call.echo_of_self("octopuses have three hearts"))

# ---- stricter barge-in while a call runs
def barge(strict, level, blocks):
    g = echo.EchoGate()
    g.strict = strict
    t = 100.0
    for _ in range(echo.LEARN_BLOCKS + 3):
        g.feed(0.05, True, t)
        t += 0.05
    hit = False
    for _ in range(blocks):
        hit = g.feed(level, True, t) or hit
        t += 0.05
    return hit
check("normal barge-in triggers on a clear voice", barge(False, 0.12, 3))
check("call barge-in ignores the same level for 3 blocks", not barge(True, 0.12, 3))
check("call barge-in ignores a moderate bump even for 6 blocks", not barge(True, 0.12, 6))
check("call barge-in still takes a real voice", barge(True, 0.4, 6))

# ---- filler clips
picks = [filler.pick() for _ in range(60)]
check("the same filler never plays twice in a row", all(a != b for a, b in zip(picks, picks[1:])) and len(set(picks)) == 3)
made = []
def fake_synth(text, wav):
    Path(wav).write_bytes(b"RIFF" + b"0" * 2000)
    made.append(text)
    return True
check("a filler is synthesised once and reused", filler.ensure("mm", fake_synth) and filler.ensure("mm", fake_synth) and made.count("mm.") == 1)
played = []
with mock.patch.object(voice, "stop"), mock.patch.object(filler, "ensure", lambda w, synth=None: str(filler.path(w))):
    call.start("button")
    f = filler.Filler(seconds=0.05, ready=lambda: False, play=played.append)
    time.sleep(0.4)
    check("a filler plays when nothing is ready after the delay", len(played) == 1)
    f.stop()
    played.clear()
    f = filler.Filler(seconds=0.2, ready=lambda: True, play=played.append)
    time.sleep(0.5)
    check("no filler when the first sentence is ready", not played)
    played.clear()
    call.set_filler(False)
    f = filler.Filler(seconds=0.05, ready=lambda: False, play=played.append)
    time.sleep(0.3)
    check("the setting turns the filler off", not played and f.timer is None)
    call.set_filler(True)
    call.end("test")
f = filler.Filler(seconds=0.05, ready=lambda: False, play=played.append)
time.sleep(0.2)
check("no filler outside a call", not played and f.timer is None)

# ---- cloud choice
with mock.patch.object(brain, "_unusable", lambda n, now: ""), mock.patch("jarvis.core.config.offline", lambda: False):
    check("cloud_ok when Groq has no problem", call.cloud_ok())
with mock.patch.object(brain, "_unusable", lambda n, now: "has no key set"):
    check("cloud_ok is false with no key or when capped", not call.cloud_ok())

# ---- persona
call.start("button")
text = call.system_prompt("hi")
check("the call persona forbids canned listening lines", "I'm listening" in text and "Never say" in text)
check("the call persona asks a follow-up and reacts", "follow-up" in text and "React" in text)
check("the call persona carries no tool talk", "tool tasks" not in text)
call.end("test")

# ---- layout
class Host(QWidget):
    def sender(self, t):
        pass
for w, h in ((1180, 760), (520, 420), (360, 340)):
    host = Host()
    host.resize(w, h)
    host.show()
    view = cv_mod.CallView(host)
    with mock.patch.object(voice, "stop"):
        call.start("button")
        view.open()
        app.processEvents()
        orb, cap, row = view.orb, view.holder, view.end_btn
        size = orb.width()
        check(f"{w}x{h}: orb at most 220 and centered", size <= 220 and abs(orb.geometry().center().x() - view.width() // 2) <= 2, str(size))
        check(f"{w}x{h}: orb, caption and buttons are in order and inside the window",
              orb.geometry().bottom() <= cap.geometry().top() + 2 and cap.geometry().bottom() <= row.geometry().top() + 2 and row.geometry().bottom() <= view.height(),
              f"{orb.geometry()} {cap.geometry()} {row.geometry()}")
        check(f"{w}x{h}: the three controls and Mic live are visible", all(b.isVisible() for b in (view.mute, view.type_btn, view.end_btn)) and "Mic live" in view.mic.text())
        view.toggle_typing()
        app.processEvents()
        check(f"{w}x{h}: view covers the chat", view.geometry() == host.rect())
        call.end("test")
    host.close()
print(f"{len(bad)} failure(s)" if bad else "all call quality checks passed")
sys.stdout.flush()
os._exit(1 if bad else 0)
