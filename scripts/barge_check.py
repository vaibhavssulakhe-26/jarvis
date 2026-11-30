"""Runtime check of barge-in with no microphone: while Jarvis thinks and speaks, the listening loop keeps running, so the wake word, the Talk
button and a spoken stop word all interrupt; an exception in one step does not end the listener; a missing wake model falls back to push to talk;
the waiting chime does not swallow the start of a command; the media status never runs on the listening thread. Run: python scripts/barge_check.py"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-barge-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp))
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

import numpy as np  # noqa: E402

from jarvis.core import config, state  # noqa: E402
from jarvis.voice import ears, echo, voice  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


class Wake:
    score = 0.0

    def predict(self, block):
        return {"w": self.score}

    def reset(self):
        pass


_rng = np.random.default_rng(3)
QUIET = _rng.normal(0, 500, ears.BLOCK).astype(np.int16)
LOUD = _rng.normal(0, 9000, ears.BLOCK).astype(np.int16)
ears.Ears._load_wake = lambda self: Wake()
heard, release = [], threading.Event()


def on_command(text, via):
    heard.append(text)
    if text == "slow":
        release.wait(10)
    return False


stops = []
with mock.patch.object(voice, "stop", lambda: stops.append(time.time())), mock.patch.object(ears.stt, "transcribe", lambda audio: "slow" if len(audio) > 10 ** 6 else "stop"), \
        mock.patch.object(ears.voice, "wait", lambda: None), mock.patch.object(ears.voice, "say", lambda *a, **k: None), \
        mock.patch.object(ears.mpvctl, "duck", lambda: None), mock.patch.object(ears, "media_playing", lambda: False):
    e = ears.Ears(on_command)
    e.thr = 0.05
    state.update(paused=False, dictating=False)

    # the command thread is busy for a long time; the loop must not be
    e._submit((np.zeros(int(1.2 * ears.SR) + 10 ** 6, dtype=np.float32) + 0.1, True, False, "wake", False))
    time.sleep(0.2)
    check("a slow command runs on the worker thread", heard == ["slow"] and e.jobs.unfinished_tasks == 1)
    t0 = time.time()
    for _ in range(40):
        e.listen_step(QUIET)
    check("the listening loop keeps stepping while a command is being worked on", time.time() - t0 < 1.0 and e.phase is None)

    # wake word during a reply
    voice.SPEAKING.set()
    Wake.score = 0.9
    e.cool_until = 0
    e.listen_step(QUIET)
    Wake.score = 0.0
    check("the wake word interrupts a reply in progress", len(stops) == 1 and e.phase == "wait", str((stops, e.phase)))
    e._reset()

    # the Talk button during a reply
    st = state.read()
    state.update(talk_request=st["talk_request"] + 1)
    e.listen_step(QUIET)
    check("the Talk button interrupts a reply", len(stops) == 2 and e.phase == "wait" and e.source == "ptt", str((stops, e.phase)))
    e._reset()

    # a spoken stop over the reply: the echo is learned in three blocks, then a louder voice is recorded and handled without waiting for the worker
    e.gate = echo.EchoGate()
    for _ in range(echo.LEARN_BLOCKS):
        e.listen_step(QUIET)
    for _ in range(echo.LOUD_BLOCKS + 1):
        e.listen_step(LOUD)
    check("a voice over the output starts a stop-word recording quickly", e.phase == "record" and e.barge_rec, str((e.phase, e.barge_rec)))
    for _ in range(40):
        e.listen_step(LOUD)
    time.sleep(0.4)
    check("the spoken stop reaches the command handler while the slow command is still running", "stop" in heard and e.jobs.unfinished_tasks == 1, str(heard))
    voice.SPEAKING.clear()
    release.set()
    check("the slow command finishes afterwards", e.settle(5))

    # exceptions
    with mock.patch.object(e, "_step", side_effect=RuntimeError("boom")):
        e.listen_step(QUIET)
        e.listen_step(QUIET)
    check("an exception in a step does not escape the listener", e.step_errors == 2 and e.phase is None)
    e.listen_step(QUIET)
    check("and listening carries on", e.step_errors == 2)

    # the chime
    played = []
    e.chime_until = 0.0
    with mock.patch.object(ears, "play_chime", lambda path: played.append(path)):
        e._begin(time.time() - 2, "wait", source="wake")
        e.listen_step(QUIET)
        check("the waiting chime plays after a quiet moment", played and e.chimed and e.chime_until > time.time() - 0.1)
        e.listen_step(LOUD)
        e.listen_step(LOUD)
        e.listen_step(LOUD)
        check("the microphone is not muted by the chime and the start of the command is kept", e.deaf_until == 0.0 and len(e.buf) >= 3, str(len(e.buf)))
    e._reset()
    e._begin(time.time() - 2, "wait", source="wake")
    e.loud = 1
    played.clear()
    with mock.patch.object(ears, "play_chime", lambda path: played.append(path)):
        e.listen_step(LOUD)
    check("no chime while the user is already speaking", not played)
    e._reset()

    # media status is polled off the listening thread
    seen = []
    with mock.patch.object(ears, "media_playing", lambda: seen.append(threading.current_thread()) or True):
        e._media_thread = None
        e._media_now(time.time())
        time.sleep(0.3)
        check("the media status is read on a background thread", seen and all(t is not threading.main_thread() for t in seen))
        check("and its answer is used", e._media_now(time.time()) is True)

    # a command posted from the worker is applied by the loop, between blocks
    e._reset()
    e._post(e._open_wait)
    check("the worker cannot change the loop's state directly", e.phase is None)
    e.listen_step(QUIET)
    check("the loop applies it on its next block", e.phase == "wait")
    e._reset()

# no wake model: push to talk still works
with mock.patch.object(config, "wake_files", lambda: []):
    ears.Ears._load_wake = ears_real = None
import importlib  # noqa: E402
importlib.reload(ears)
with mock.patch.object(config, "wake_files", lambda: []):
    try:
        model = ears.Ears._load_wake(object())
        check("a missing wake word model falls back to push to talk instead of exiting", isinstance(model, ears.NoWake) and model.predict(None) == {})
    except SystemExit:
        check("a missing wake word model falls back to push to talk instead of exiting", False)
sys.exit(1 if bad else 0)
