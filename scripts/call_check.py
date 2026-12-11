"""Call mode: it starts only from an explicit action, takes utterances without the wake word, ends on the silence timeout, the End button, a goodbye
or a closed window, releases the listening state, writes no audio, and keeps its prompt inside the budget. No microphone, speaker or network.
Run: python scripts/call_check.py"""
import os
import queue
import re
import sys
import tempfile
import time
from collections import deque
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-call-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp / "run"), NOTES_DIR=str(tmp / "notes"),
                  CODE_WORKSPACE=str(tmp / "work"), QT_QPA_PLATFORM="offscreen", BRAIN_MODE="hybrid", JARVIS_DASH_TEST="1")
for d in ("notes", "work", "data", "run", "state"):
    (tmp / d).mkdir()
os.environ.pop("CALL_SILENCE_SECONDS", None)
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

import numpy as np  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from jarvis.actions import tools  # noqa: E402
from jarvis.brain import brain  # noqa: E402
from jarvis.core import main as core, state  # noqa: E402
from jarvis.memory import threads  # noqa: E402
from jarvis.ui import call_view as cv_mod  # noqa: E402
from jarvis.voice import call, captions, ears, gate, voice  # noqa: E402

app = QApplication.instance() or QApplication([])
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:200] if detail and not ok else ""))
    if not ok:
        bad.append(name)


def files():
    return {str(p.relative_to(tmp)): p.stat().st_size for p in tmp.rglob("*") if p.is_file()}


# ---- explicit start only
for source in ("wake", "ambient", "", "followup", "timer"):
    try:
        call.start(source)
        check(f"a call does not start from {source or 'nothing'}", False)
        call.end("test")
    except ValueError:
        check(f"a call does not start from {source or 'nothing'}", not call.active())
src_hits = [(p.name, m.group(1)) for p in (root / "jarvis").rglob("*.py") for m in re.finditer(r"call\.start\(([^,)]*)", p.read_text(encoding="utf-8")) if p.name != "call.py"]
check("only the button and the spoken request call start()", {a for _, a in src_hits} <= {'"button"', '"typed" if events.typed_turn[0] else "voice"'}, str(src_hits))

before = files()
hooks = []
call.hooks.append(hooks.append)
state.update(paused=True)
captions.forced[0] = False
with mock.patch.object(voice, "stop") as stop:
    check("the Call button starts a call", call.start("button", "english") and call.active() and call.scenario() == "english")
    check("a second start does nothing", call.start("button") is False)
    time.sleep(0.35)
    check("the call unpauses the mic while it runs", state.read()["paused"] is False)
    check("captions are forced on in a call", captions.forced[0] is True and captions.wanted())
    check("a call listens without the wake word", call.listening() and not call.mic_muted())
    call.set_muted(True)
    check("mute stops listening", call.mic_muted() and not call.listening())
    call.set_muted(False)
    # silence timeout on a fake clock
    t0 = call._state["last"]
    check("not over before the timeout", call.check(t0 + 19) is False and call.active())
    check("speaking counts as activity", call.check(t0 + 30, busy=True) is False and call.active())
    t1 = call._state["last"]
    check("the call ends after 20 silent seconds", call.check(t1 + 21) is True and not call.active() and call._state["reason"] == "silence")
    check("ending releases the mic and the forced captions", not call.listening() and not call.mic_muted() and captions.forced[0] is False)
    check("ending stops any speech", stop.called)
    check("ending tells the window", hooks == ["silence"])
    time.sleep(0.35)
    check("ending puts the mic pause back as it was", state.read()["paused"] is True)
state.update(paused=False)
os.environ["CALL_SILENCE_SECONDS"] = "8"
with mock.patch.object(voice, "stop"):
    call.start("voice")
    t = call._state["last"]
    check("the timeout is configurable", call.check(t + 7) is False and call.check(t + 9) is True)
os.environ.pop("CALL_SILENCE_SECONDS")
check("a call that starts and ends writes no files but the state file", {k for k in files() if k not in before and not k.startswith("state/")} == set())
check("ending twice is harmless", call.end("again") is False)

# ---- gate
check("in a call a short reply is taken without the wake word", gate.judge("sounds good", "followup", calling=True) == (True, "call"))
check("outside a call that same reply is dropped", gate.judge("sounds good", "followup")[0] is False)
check("a call still drops room noise", gate.judge("da da da da", "followup", calling=True)[0] is False)
check("a call still drops known phantoms", gate.judge("Thanks for watching!", "followup", calling=True)[0] is False)

# ---- the ears
e = ears.Ears.__new__(ears.Ears)
e._init_echo()
e.q, e.posted, e.sync = queue.Queue(), deque(), True
e.noise, e.pre, e.roll = deque(maxlen=600), deque(maxlen=3), deque(maxlen=60)
e.n, e.floor, e.thr, e.reported, e.loud, e.quiet = 0, 0.0, 0.05, True, 0, 0
e.awake_until, e.cool_until, e.deaf_until, e.followup, e.wake_thr, e.barge_thr = 0.0, 0.0, 0.0, 6.0, 0.4, 0.7
e.debug, e.debug_at, e.phase, e.via_wake, e.source, e.barge_rec, e.output_seen, e.expect = False, 0.0, None, True, "wake", False, False, False
e._predict = lambda block: {}
e._media_fresh = lambda now: False
e._reset_wake = lambda: None
e._drain = lambda: None
begun = []
e._begin = lambda now, phase, preroll=None, source=None: begun.append((phase, source))
loud = np.full(1280, 3000, dtype=np.int16)
rms = 0.2
with mock.patch.object(ears.mpvctl, "ducked", lambda: False), mock.patch.object(ears.listen, "crowd", lambda: False), mock.patch.object(ears.events, "set_level", lambda v: None):
    for _ in range(4):
        e._idle(loud, rms, time.time())
    check("without a call, speech with no wake word starts nothing", not begun)
    with mock.patch.object(voice, "stop"):
        call.start("button")
    for _ in range(4):
        e._idle(loud, rms, time.time())
    check("in a call, speech starts a recording with no wake word", begun and begun[0] == ("record", "followup"), str(begun))
    begun.clear()
    call.set_muted(True)
    resets = []
    e._reset = lambda: resets.append(1)
    with mock.patch.object(ears.state, "read", lambda: {"paused": False, "dictating": False, "talk_request": 0.0}):
        e._step(loud)
    check("a muted call drops the audio and records nothing", resets and not begun)
    call.set_muted(False)
    with mock.patch.object(voice, "stop") as stop2:
        e.barge_rec = True
        e._barge(loud, time.time())
        check("speaking over Jarvis in a call cuts him off and takes the sentence", stop2.called and begun == [("record", "followup")] and e.barge_rec is False and e.output_seen is False, str(begun))
    begun.clear()
    with mock.patch.object(voice, "stop"):
        call.end("test")
    for _ in range(4):
        e._idle(loud, rms, time.time())
    check("after the call the ears go back to the wake word", not begun)

# a spoken turn inside a call reaches the command handler with no wake word, and a goodbye ends the call
commands, said = [], []
e.on_command = lambda text, via: commands.append((text, via)) or False
e.suppress = False
e._after = lambda s: None
current = {"text": ""}


def turn(text, source="followup"):
    current["text"] = text
    with mock.patch.object(ears.stt, "transcribe", lambda a: current["text"]), mock.patch.object(ears.time, "sleep", lambda s: None), \
            mock.patch.object(voice, "wait", lambda: None), mock.patch.object(voice, "say", lambda *a, **k: said.append(a[0] if a else "")), \
            mock.patch.object(voice, "stop"), mock.patch.object(ears.reminders, "active", lambda: None), mock.patch.object(ears, "media_playing", lambda: False):
        e._handle(np.zeros(16000, dtype=np.float32), False, False, source, False)


with mock.patch.object(voice, "stop"):
    call.start("voice")
turn("tell me something about octopuses")
check("a call turn reaches the command handler without the wake word", commands and commands[0][0] == "tell me something about octopuses")
turn("thanks a lot")
check("thanks does not hang up a call", call.active() and len(commands) == 2)
turn("okay bye")
check("a goodbye ends the call", not call.active() and call._state["reason"] == "goodbye")
commands.clear()
check("with no call the same sentence needs a wake word", gate.judge("tell me something about octopuses", "ambient") == (False, "no wake word"))

# ---- the End button and a closed window
host = QWidget()
host.sender = lambda text: None
host.show()
view = cv_mod.CallView(host)
host.resize(900, 600)
with mock.patch.object(voice, "stop"):
    call.start("button")
    view.open()
    app.processEvents()
    check("the call view shows a live mic indicator", "Mic live" in view.mic.text() and view.isVisibleTo(host) is True)
    view.mute.click()
    check("the mute button mutes and says so", call.mic_muted() and "muted" in view.mic.text().lower())
    view.mute.click()
    check("unmuting restores the indicator", not call.mic_muted() and "Mic live" in view.mic.text())
    typed = []
    host.sender = typed.append
    view.typing.setText("hello there")
    view.send_text()
    check("the text button sends typed words into the call", typed == ["hello there"])
    view.end_btn.click()
    check("the End button ends the call", not call.active() and call._state["reason"] == "ended")
check("the view has only the controls it should", sorted(b.text() for b in view.findChildren(cv_mod.QPushButton)) == ["End call", "Mute mic", "Type"])

from jarvis.ui import glass  # noqa: E402

g = glass.Glass(None, listen=False)
g.show()
app.processEvents()
with mock.patch.object(voice, "stop"):
    g.start_call("character")
    check("the window's Call button starts a call", call.active() and call.scenario() == "character")
    g.close()
    check("closing the window ends the call", not call.active() and call._state["reason"] == "window closed")

# ---- the turn budget
with mock.patch.object(voice, "stop"):
    call.start("button", "english")
    threads.new_chat()
    for i in range(14):
        threads.add("user", f"question number {i} " + "word " * 80)
        threads.add("assistant", f"answer number {i} " + "text " * 80)
    messages, history, limit = brain.chat_request("what is a black hole")
    tokens = brain.estimate(messages)
    check("a call turn stays inside the prompt budget", tokens <= call.PROMPT_TOKENS, str(tokens))
    check("a call turn asks for a short answer", limit == call.TOKENS and len(history) <= 2 * call.TURNS)
    check("the scenario is in the prompt", "correction" in messages[0]["content"].lower() and "one to 3 short spoken sentences" in messages[0]["content"])
    check("the prompt forbids insults", "never an insult" in messages[0]["content"])
    check("a call speaks at most three sentences", core.say_limit(True) == 3)
    call.set_scenario("character")
    check("a scenario is a prompt variant, not another engine", "character" in brain.chat_request("hi")[0][0]["content"].lower())
    with mock.patch.object(call, "cloud_ok", lambda: False):
        routed = []
        with mock.patch.object(brain, "route", lambda *a, **k: routed.append(k) or ("hi", "local")):
            reply = brain._generate([{"role": "user", "content": "hi"}], 100, False, None, False, False, None)
        check("in a call with no usable cloud the local model answers", routed and routed[0].get("local") is True and reply[0] == "hi", str(routed))
    with mock.patch.object(call, "cloud_ok", lambda: True), mock.patch.object(brain, "_generate_tiers", lambda *a, **k: ("hey", "fast")) as tiers:
        check("in a call with the fast cloud usable it answers first, even in local-first mode",
              brain._generate([{"role": "user", "content": "hi"}], 100, False, None, False, False, None) == ("hey", "fast"))
    call.end("test")
check("outside a call the chat prompt is the normal one", core.say_limit(True) != 3 and "live voice call" not in brain.chat_request("hi")[0][0]["content"])

# ---- nothing is written as audio
audio = [k for k in files() if re.search(r"\.(wav|flac|mp3|ogg|opus|raw|pcm|npy|m4a)$", k, re.I)]
riff = [k for k in files() if (tmp / k).read_bytes()[:4] in (b"RIFF", b"fLaC", b"OggS")]
check("no audio file was written during the checks", not audio and not riff, str(audio + riff))
check("the call code never opens a file for writing", not re.search(r"open\(|write_bytes|write_text|wave\.open|sf\.write", Path(call.__file__).read_text(encoding="utf-8")))

# ---- tools and phrases
check("start a call is a spoken phrase", next((a for rx, a, fn, *r in core.DIRECT if rx.match("start a call")), None) == "start_call")
check("hang up is a spoken phrase", next((a for rx, a, fn, *r in core.DIRECT if rx.match("hang up")), None) == "end_call")
check("english practice is a phrase", next((fn(rx.match("start an english practice call")) for rx, a, fn, *r in core.DIRECT if rx.match("start an english practice call")), {}).get("scenario") == "english practice")
with mock.patch.object(voice, "stop"):
    out = tools.TOOLS["start_call"]["fn"]({"scenario": "english practice"})
    check("the tool starts the call and says so once", call.active() and out.startswith("Call started") and call.scenario() == "english")
    check("the end tool hangs up", tools.TOOLS["end_call"]["fn"]({}) == "Call ended." and not call.active())
print(f"{len(bad)} failure(s)" if bad else "all call checks passed")
sys.stdout.flush()
os._exit(1 if bad else 0)
