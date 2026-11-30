"""Checks that speech can be cut off: stop words, the stop key, and the wake word while Jarvis talks (fake audio stream).
No audio device, no mic. Run: python scripts/stop_check.py"""
import os
import queue
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

import numpy as np

scratch = tempfile.mkdtemp(prefix="jarvis-stop-")
os.environ["JARVIS_DATA"] = scratch
os.environ["XDG_STATE_HOME"] = scratch
os.environ["XDG_RUNTIME_DIR"] = scratch
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["BRAIN_MODE"] = "hybrid"
os.environ.setdefault("GROQ_API_KEY", "gsk_stop_check_value_123456")
os.environ.setdefault("OPENROUTER_API_KEY", "sk-or-stop-check-value-123456")

from jarvis.actions import tools  # noqa: E402,F401
from jarvis.core import main, state  # noqa: E402
from jarvis.voice import ears, voice, voices  # noqa: E402

bad = []
procs = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


class FakeProc:
    def __init__(self, *a, **kw):
        self.killed = False
        procs.append(self)

    def poll(self):
        return -9 if self.killed else None

    def kill(self):
        self.killed = True

    def wait(self):
        return 0


def wait_for(cond, seconds=2.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


patches = [mock.patch.object(voice, "player", lambda: "fakeplayer"), mock.patch.object(voice.subprocess, "Popen", FakeProc),
           mock.patch.object(voice, "synth", lambda text, path, cloud=False: (True, "Piper")), mock.patch.object(voices, "current_path", lambda: Path("v.onnx")),
           mock.patch.object(voice.events, "emit")]
for p in patches:
    p.start()

check("stop with nothing speaking is harmless", voice.stop() is False and not voice.SPEAKING.is_set())

voice.say("This is a long sentence that is playing. And here is a second one. Then a third one.")
check("speech starts", wait_for(lambda: procs), str(procs))
t0 = time.time()
cut = voice.stop()
check("stop cuts the audio process at once", wait_for(lambda: procs[0].killed, 0.5) and cut and time.time() - t0 < 0.5)
check("speaking ends", wait_for(lambda: not voice.SPEAKING.is_set(), 1.5))
time.sleep(0.2)
check("the rest of the reply is not played after stop", len(procs) == 1, str(len(procs)))

del procs[:]
voice.say("First line.")
voice.say("Second line.")
voice.say("Third line.")
wait_for(lambda: procs)
voice.stop()
wait_for(lambda: not voice.SPEAKING.is_set(), 1.5)
time.sleep(0.2)
check("queued lines are dropped by stop", len(procs) == 1, str(len(procs)))

del procs[:]
voice.say("Another line that gets cut by the key.")
wait_for(lambda: procs)
state.update(stop_at=time.time())
check("the stop key cuts the audio", wait_for(lambda: procs[0].killed, 2.0))
wait_for(lambda: not voice.SPEAKING.is_set(), 1.5)

del procs[:]
voice.say("A new reply after stopping.")
check("speech works again after a stop", wait_for(lambda: procs and not procs[0].killed, 1.0))
voice.stop()
wait_for(lambda: not voice.SPEAKING.is_set(), 1.5)

stopped = []
for phrase in ("stop", "stop talking", "quiet", "enough", "shut up", "ruko", "चुप", "Stop."):
    del stopped[:]
    with mock.patch.object(main.voice, "stop", lambda: stopped.append(1) or True), \
            mock.patch.object(main.brain, "tool_turn", side_effect=AssertionError("brain")), \
            mock.patch.object(main.brain, "chat", side_effect=AssertionError("brain")):
        main._handle(phrase)
    check(f"{phrase!r} stops speech without the brain", len(stopped) == 1)

main.PENDING.update({"action": "battery", "args": {}, "until": time.time() + 60})
said = []
with mock.patch.object(main.voice, "say", lambda t: said.append(str(t))), mock.patch.object(main.voice, "stop", lambda: stopped.append(1)):
    del stopped[:]
    main._handle("stop")
check("stop answers a pending question as a cancel when nothing is speaking", not main.PENDING and not stopped and "cancel" in " ".join(said).lower(), str(said))


class FakeOww:
    """Scores a block by its first sample, so a fake stream can carry 'the wake word'."""
    def predict(self, block):
        return {"jarvis": float(block[0]) / 100.0}


def blocks(*scores):
    return [np.full(1280, int(s * 100), dtype=np.int16) for s in scores]


e = ears.Ears.__new__(ears.Ears)
e._init_echo()
e.q = queue.Queue()
e.oww = FakeOww()
e.wake_thr = 0.4
e.barge_thr = ears.barge_threshold(0.4)
e.phase = None
e.cool_until = 0.0
e.deaf_until = 0.0
e.noise = []
e.pre = __import__("collections").deque(maxlen=3)
e.buf, e.loud, e.quiet, e.n, e.thr, e.t0 = [], 0, 0, 0, 0.02, 0.0
e.chimed = False
e.awake_until = 0.0
e.last_talk = state.read()["talk_request"]
e.via_wake = False
e.reported = True
cuts = []
voice.SPEAKING.set()
with mock.patch.object(voice, "stop", lambda: cuts.append(1) or True):
    for b in blocks(0.1, 0.3, 0.6):
        e._step(b)
    check("normal speech and a weak wake score do not interrupt", not cuts)
    check("the raised threshold is above the normal one", e.barge_thr > e.wake_thr)
    with mock.patch.dict(os.environ, {"BARGE_THRESHOLD": "0.8"}):
        check("BARGE_THRESHOLD is separate from WAKE_THRESHOLD", ears.barge_threshold(0.2) == 0.8)
    check("without BARGE_THRESHOLD it follows the wake threshold", abs(ears.barge_threshold(0.2) - 0.5) < 1e-9)
    e._step(blocks(0.9)[0])
    check("the wake word while speaking cuts the audio", len(cuts) == 1)
    check("and Jarvis starts listening for the command", e.phase == "wait" and e.via_wake)

# follow-up window: one turn after Jarvis asks a question, closed by thanks / bye / silence, shut while media plays
said_f, asked_f = [], []
f = ears.Ears.__new__(ears.Ears)
f._init_echo()
f.followup, f.expect, f.awake_until, f.via_wake = 6.0, False, 0.0, False
f.q, f.oww = queue.Queue(), FakeOww()
f.noise, f.pre = [], __import__("collections").deque(maxlen=3)
f.buf, f.loud, f.quiet, f.n, f.thr, f.t0 = [], 0, 0, 0, 0.02, 0.0
f.phase, f.cool_until, f.deaf_until, f.chimed, f.reported = None, 0.0, 0.0, False, True
f.debug, f.debug_at, f.barge_thr, f.wake_thr = False, 0.0, 0.7, 0.4
heard = {"text": "open youtube", "reply": "Done."}
asked_f = []
playing = {"on": False}
real_after = ears.Ears._after
f._reset_wake = lambda: None


def fake_say(t, *a, **k):
    said_f.append(str(t))
    ears.voice.LAST[0] = str(t)
    ears.voice.SAID[0] += 1


def run_hear(text, via=False, reply="Done.", source=None):
    heard["text"], heard["reply"] = text, reply
    del said_f[:]
    del asked_f[:]
    f.awake_until = 0.0
    with mock.patch.object(ears.stt, "transcribe", lambda a: heard["text"]), mock.patch.object(ears.time, "sleep", lambda s: None), \
            mock.patch.object(ears.voice, "say", fake_say), mock.patch.object(ears.voice, "wait", lambda: None), \
            mock.patch.object(ears.voice, "LAST", ["Done."]), mock.patch.object(ears.mpvctl, "playing", lambda: playing["on"]), \
            mock.patch.object(ears, "media_playing", lambda: playing["on"] or playing.get("other", False)), mock.patch.object(ears.events, "emit"), \
            mock.patch.object(ears.reminders, "active", lambda: None):
        f._handle(np.zeros(16000, dtype=np.float32), via, False, source)


def on_cmd(text, via):
    asked_f.append(text)
    if heard["reply"]:
        fake_say(heard["reply"])
    return False


f.on_command = on_cmd
playing["on"] = False
before = time.time()
run_hear("open youtube", via=True, reply="Which one do you mean?")
check("a question opens a six second follow-up window", 5 < f.awake_until - before < 7, str(f.awake_until - before))
run_hear("open youtube", via=True, reply="Opening it.")
check("a plain reply opens no window", f.awake_until == 0.0, str(f.awake_until))
with mock.patch.object(ears.traces, "last_failed", lambda: True):
    run_hear("open youtube", via=True, reply="Which one do you mean?")
check("a failed request never re-arms the window", f.awake_until == 0.0)
f.followup = 4.0
run_hear("open youtube", via=True, reply="Which one?")
check("the window length follows FOLLOWUP_SECONDS", 3 < f.awake_until - time.time() < 5)
f.followup = 6.0
with mock.patch.dict(os.environ, {"FOLLOWUP_SECONDS": "7"}):
    check("FOLLOWUP_SECONDS is read from the environment", ears.followup_seconds() == 7.0)
with mock.patch.dict(os.environ, {"FOLLOWUP_SECONDS": "x"}):
    check("a bad FOLLOWUP_SECONDS falls back to six", ears.followup_seconds() == 6.0)
os.environ.pop("FOLLOWUP_SECONDS", None)
check("the default is six seconds", ears.followup_seconds() == 6.0)
run_hear("what is the weather like today", reply="Done.")
check("a three word reply in the window is handled", asked_f == ["what is the weather like today"], str(asked_f))
check("and a plain answer leaves the window shut", f.awake_until == 0.0)
run_hear("yes", reply="Done.")
check("a yes is an answer even though it is short", asked_f == ["yes"], str(asked_f))
run_hear("Hmm")
check("a filler in the window is dropped", not asked_f)
for phrase in ("thanks", "That's all", "bye", "stop listening", "thank you jarvis", "okay thanks"):
    run_hear(phrase)
    check(f"{phrase!r} closes the window without a model call", f.awake_until == 0.0 and not asked_f and len(said_f) == 1, f"{f.awake_until} {asked_f} {said_f}")
duck_state = {"on": False, "calls": 0}


def fake_duck():
    duck_state["calls"] += 1
    was = duck_state["on"]
    duck_state["on"] = True
    return not was


def fake_unduck():
    duck_state["on"] = False


duck_patches = [mock.patch.object(ears.mpvctl, "duck", fake_duck), mock.patch.object(ears.mpvctl, "unduck", fake_unduck),
                mock.patch.object(ears.mpvctl, "ducked", lambda: duck_state["on"])]
for dp in duck_patches:
    dp.start()
playing["on"] = True
run_hear("play some lofi", via=True, reply="Which song?")
check("the window stays open while mpv plays, with mpv turned down", f.awake_until - time.time() > 5 and duck_state["on"], str(f.awake_until))
duck_state["on"] = False
playing["on"], playing["other"] = False, True
run_hear("play some lofi", via=True, reply="Which song?")
playing["other"] = False
check("other players still close the window", f.awake_until == 0.0)
playing["on"] = True
duck_state["on"] = False
for phrase in ("stop playing", "pause", "resume", "next", "louder", "quieter"):
    run_hear(phrase, via=True)
    check(f"{phrase!r} works during playback with the wake word", asked_f == [phrase], str(asked_f))
    run_hear(phrase)
    check(f"{phrase!r} is dropped during playback without it", not asked_f, str(asked_f))
duck_state["on"] = False
playing["on"] = False
g = ears.Ears.__new__(ears.Ears)
g._init_echo()
g.__dict__.update({k: v for k, v in f.__dict__.items()})
g.thr, g.phase, g.loud, g.wake_thr = 0.02, None, 0, 0.4
loud_block = np.full(1280, 3000, dtype=np.int16)
silent_block = np.zeros(1280, dtype=np.int16)
quiet_oww = FakeOww()
g.oww = quiet_oww
for kind, on, window, want in (("window open, nothing playing", False, 5.0, "record"),
                               ("window open, media playing", True, 5.0, None),
                               ("window closed", False, -1.0, None)):
    g.phase, g.loud, g.awake_until = None, 0, time.time() + window
    duck_state["on"] = False
    playing["on"] = on
    with mock.patch.object(ears, "media_playing", lambda: playing["on"]), mock.patch.object(ears.events, "set_level"):
        for _ in range(3):
            g._idle(loud_block, 0.1, time.time())
    check(f"speech without the wake word: {kind}", g.phase == want, str(g.phase))
playing["on"] = False
g.phase, g.loud, g.awake_until = None, 0, time.time() + 5
with mock.patch.object(ears, "media_playing", lambda: False):
    for _ in range(5):
        g._idle(silent_block, 0.0, time.time())
check("silence does not start a recording", g.phase is None)
check("mpvctl.playing is false when mpv is not running", not ears.mpvctl.playing())

duck_state["on"] = True
g.phase, g.loud, g.awake_until = None, 0, time.time() + 5
playing["on"] = True
with mock.patch.object(ears, "media_playing", lambda: True), mock.patch.object(ears.events, "set_level"):
    for _ in range(3):
        g._idle(loud_block, 0.1, time.time())
check("sound in the window while music plays is not recorded without the wake word", g.phase is None and g.awake_until == 0.0, str(g.phase))
g.phase, g.loud, g.awake_until = None, 0, time.time() - 1
with mock.patch.object(ears.events, "set_level"):
    g._idle(silent_block, 0.0, time.time())
check("mpv is turned back up when the window ends", not duck_state["on"])
g._begin(time.time(), "wait")
check("listening turns mpv down", duck_state["on"])
g._reset()
duck_state["on"] = False
for dp in duck_patches:
    dp.stop()

import contextlib
import io
g.phase, g.awake_until, g.debug_at = None, 0.0, 0.0
for flag, score, want in ((True, 0.2, True), (True, 0.1, False), (False, 0.3, False)):
    g.debug, g.debug_at = flag, 0.0
    out = io.StringIO()
    with contextlib.redirect_stdout(out), mock.patch.object(ears.events, "set_level"):
        g._idle(np.full(1280, int(score * 100), dtype=np.int16), 0.0, time.time())
    check(f"WAKE_DEBUG={flag} score {score}: " + ("printed" if want else "silent"), ("wake score" in out.getvalue()) == want, out.getvalue())
g.debug = False

# ---- phase 1: mpv stop control, exit cleanup, nickname, rate-limit fallback ----
calls = []
fake_mpv = {"running": True, "playing": True}
for phrase, want in (("stop", "quit"), ("Stop.", "quit"), ("stop music", "quit"), ("stop the music", "quit"), ("quiet", "pause"),
                     ("pause", "pause"), ("pause the music", "pause")):
    del calls[:]
    with mock.patch.object(main.mpvctl, "running", lambda: fake_mpv["running"]), mock.patch.object(main.mpvctl, "playing", lambda: fake_mpv["playing"]), \
            mock.patch.object(main.mpvctl, "stop", lambda: calls.append("quit")), mock.patch.object(main.mpvctl, "pause", lambda on=True: calls.append("pause")), \
            mock.patch.object(main.brain, "tool_turn", side_effect=AssertionError("brain")), mock.patch.object(main.brain, "chat", side_effect=AssertionError("brain")):
        main._handle(phrase)
    check(f"{phrase!r} {want}s mpv while it runs, no brain", calls == [want], str(calls))
del calls[:]
fake_mpv["running"] = False
with mock.patch.object(main.mpvctl, "running", lambda: False), mock.patch.object(main.mpvctl, "stop", lambda: calls.append("quit")), \
        mock.patch.object(main.voice, "stop", lambda: True):
    main._handle("stop")
check("stop leaves mpv alone when it is not running", not calls, str(calls))

seen = 0.0
del calls[:]
with mock.patch.object(main.mpvctl, "stop", lambda: calls.append("quit")):
    seen = main.check_stop_key(state.read()["stop_at"])
    check("an old stop key does not kill mpv again", not calls)
    state.update(stop_at=time.time() + 5)
    seen = main.check_stop_key(seen)
    check("the stop key (button, Ctrl+. and --stop) kills mpv", calls == ["quit"], str(calls))
    main.check_stop_key(seen)
    check("one stop press kills it once", calls == ["quit"])

from jarvis.actions import mpvctl as _mpv  # noqa: E402
sock = _mpv.socket_path()
sock.write_text("")
killed = []


class Child:
    def wait(self, timeout=None):
        raise _mpv.subprocess.TimeoutExpired("mpv", timeout)

    def kill(self):
        killed.append(1)


_mpv._state["proc"] = Child()
with mock.patch.object(_mpv, "send", lambda *a: None):
    _mpv.stop()
check("exit cleanup kills a stuck mpv", killed == [1])
check("exit cleanup removes the IPC socket", not sock.exists())
check("cleanup is registered for exit", any(getattr(f, "__name__", "") == "stop" for f in [_mpv.stop]) and
      "atexit.register(stop)" in Path(_mpv.__file__).read_text())
check("SIGTERM exits cleanly so atexit runs", "signal.SIGTERM" in Path(main.__file__).read_text())

import importlib  # noqa: E402
from jarvis.core import config as _config  # noqa: E402
from jarvis.brain import brain as _brain  # noqa: E402
os.environ["USER_NICKNAME"] = "Vib"
os.environ["USER_NAME"] = "Vaibhav"
importlib.reload(_config)
check("USER_NICKNAME sets the name used in replies", _config.PET_NAME == "Vib" and _config.NICKNAME == "Vib")
os.environ.pop("USER_NICKNAME")
importlib.reload(_config)
check("the nickname defaults to USER_NAME", _config.NICKNAME == "Vaibhav")
os.environ["USER_NICKNAME"] = "Vib"
importlib.reload(_config)
heard_said = []
with mock.patch.object(main.voice, "say", lambda t: heard_said.append(str(t))), mock.patch.object(main.config, "PET_NAME", "Vib"):
    main.greet()
check("the start-up line is facts only, no greeting", "Vib" not in " ".join(heard_said) and "duty" not in " ".join(heard_said), str(heard_said))
with mock.patch.object(_brain.config, "PET_NAME", "Vib"), mock.patch.object(_brain.memory, "context", lambda t: ""):
    check("the chat prompt names Vib", "Vib" in _brain.chat_system("hello"))
check("the voice says Vib as written", voice.pronounce("Hello Vib") == "Hello Vib")
os.environ.pop("USER_NICKNAME")
os.environ.pop("USER_NAME")
importlib.reload(_config)

said_b, tried = [], []


def limited(name):
    def call(messages, max_tokens, want_json):
        tried.append(name)
        return (None, 429) if name != "ollama" else ('{"action":"chat","say":"hi"}', 200)
    return call


_brain._busy.clear()
_brain._offline_until[0] = 0.0
msgs = [{"role": "user", "content": "hi"}]
with mock.patch.object(_brain, "PROVIDERS", (("groq", limited("groq")), ("openrouter", limited("openrouter")), ("ollama", limited("ollama")))), \
        mock.patch.object(voice, "say", lambda t: said_b.append(str(t))), mock.patch.object(_brain, "_room", lambda n, t: True):
    _brain.begin_turn()
    out = _brain.route(msgs)
    check("both clouds 429 -> the offline model answers", out[1] == "ollama", str(out))
    check("the rate limit is announced once", len(said_b) == 1 and "rate limited" in said_b[0], str(said_b))
    del tried[:]
    _brain.route(msgs)
    _brain.route(msgs)
    check("the next turns go straight to the offline model", tried == ["ollama", "ollama"], str(tried))
    check("and it is not announced again", len(said_b) == 1, str(said_b))
    _brain._offline_until[0] = time.time() - 1
    _brain._busy.clear()
    del tried[:]
    _brain.route(msgs)
    check("after the minute the clouds are tried again", tried[:1] == ["groq"], str(tried))
    _brain._busy.clear()
    _brain._offline_until[0] = 0.0
    del said_b[:], tried[:]
    with mock.patch.object(_brain, "PROVIDERS", (("groq", limited("groq")), ("openrouter", lambda m, t, j: (None, 0)), ("ollama", limited("ollama")))):
        _brain.route(msgs)
    check("one cloud 429 alone does not switch to offline mode", not said_b and _brain._offline_until[0] == 0.0, str(said_b))
_brain._busy.clear()
_brain._offline_until[0] = 0.0
voice.SPEAKING.clear()
for p in patches:
    p.stop()
sys.exit(1 if bad else 0)
