"""Live captions: word timings add up to the audio duration and stay in order, the setting decides when they show, a typed turn gets none in
auto mode, the bar highlights spoken words and tells a screen reader once per sentence. Run: python scripts/caption_check.py"""
import json
import os
import sys
import tempfile
import wave
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-captions-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_RUNTIME_DIR=str(tmp), XDG_STATE_HOME=str(tmp), QT_QPA_PLATFORM="offscreen")
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from jarvis.actions import events  # noqa: E402
from jarvis.ui import captions as bar_mod  # noqa: E402
from jarvis.ui import design  # noqa: E402
from jarvis.voice import captions  # noqa: E402

app = QApplication([])
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


def make_wav(path, seconds, rate=16000):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"\x00\x00" * int(rate * seconds))


for sentence, duration in (("Hello there, how are you today?", 2.4), ("One.", 0.5), ("A much longer sentence, with commas, and a full stop at the end.", 6.1)):
    times = captions.word_times(sentence, duration)
    check(f"timings sum to the duration: {sentence[:20]}", abs(sum(b - a for _, a, b in times) - duration) < 1e-6 and times[-1][2] == duration)
    check(f"timings are in order with no gaps: {sentence[:20]}", all(times[i][2] == times[i + 1][1] for i in range(len(times) - 1)) and times[0][1] == 0 and all(b > a for _, a, b in times))
    check(f"words come out in spoken order: {sentence[:20]}", [w for w, _, _ in times] == sentence.split())
times = captions.word_times("a internationalization b", 3.0)
check("a long word gets a longer share", times[1][2] - times[1][1] > times[0][2] - times[0][1] and times[1][2] - times[1][1] > times[2][2] - times[2][1])
times = captions.word_times("wait, then go", 3.0)
check("a comma adds a pause", times[0][2] - times[0][1] > captions.word_times("wait then go", 3.0)[0][2])
check("no words or no duration gives nothing", captions.word_times("", 2) == [] and captions.word_times("hi", 0) == [])
check("seconds are read from the wav", abs(captions.wav_seconds(make_wav(tmp / "a.wav", 1.25) or tmp / "a.wav") - 1.25) < 0.01 and captions.wav_seconds(tmp / "missing.wav") == 0.0)

check("auto is the default", captions.mode() == "auto")
events.typed_turn[0] = False
check("auto: a voice turn shows captions", captions.wanted())
events.typed_turn[0] = True
check("auto: a typed turn shows none", not captions.wanted())
check("the call view forces them", captions.wanted(force=True))
captions.set_mode("on")
check("on: typed turns show them too", captions.wanted())
captions.set_mode("off")
events.typed_turn[0] = False
check("off: none, even for a voice turn", not captions.wanted())
try:
    captions.set_mode("sometimes")
    check("a bad mode is refused", False)
except ValueError:
    check("a bad mode is refused", True)
captions.set_mode("auto")
events.via[0] = "typed"
events.emit("you", "hello")
check("a typed request marks the turn typed", events.typed_turn[0] is True)
events.via[0] = "spoken"
events.emit("you", "hello")
check("a spoken request marks it as voice", events.typed_turn[0] is False)

seen = []
events.listeners.append(lambda k, t: seen.append((k, t)) if k == "caption" else None)
make_wav(tmp / "s.wav", 2.0)
check("begin announces a sentence with its words", captions.begin("Good morning to you.", tmp / "s.wav") and seen and len(json.loads(seen[-1][1])["words"]) == 4)
captions.set_mode("off")
seen.clear()
check("begin stays quiet when off", not captions.begin("Good morning.", tmp / "s.wav") and not seen)
captions.set_mode("auto")
check("a missing audio file announces nothing", not captions.begin("Good morning.", tmp / "gone.wav"))
captions.end()
check("end sends the empty caption", seen[-1] == ("caption", ""))

bar = bar_mod.CaptionBar()
with mock.patch.object(bar_mod, "announce") as ann:
    bar.show()
    bar.feed(json.dumps({"sentence": "One two three four", "words": [["One", 0, 1], ["two", 1, 2], ["three", 2, 3], ["four", 3, 4]]}))
    check("the sentence is announced once, not per word", ann.call_count == 1)
    for now_offset in (0.5, 1.5, 2.5, 3.5, 3.9):
        bar.tick()
    check("ticking through the words does not re-announce", ann.call_count == 1)
    bar.feed(json.dumps({"sentence": "Next one", "words": [["Next", 0, 1], ["one", 1, 2]]}))
    check("the next sentence is announced once more", ann.call_count == 2)
bar.feed(json.dumps({"sentence": "One two three four", "words": [["One", 0, 1], ["two", 1, 2], ["three", 2, 3], ["four", 3, 4]]}))
t0 = bar.started
check("before the first word nothing is spoken yet", bar.position(t0 - 0.1) == -1)
check("the position follows the clock", [bar.position(t0 + s) for s in (0.2, 1.2, 2.2, 3.5)] == [0, 1, 2, 3])
html = bar.render(1)
bright = "#" + design.TEXT.lstrip("#")
dim = "#" + design.DIM.lstrip("#")
check("spoken words are bright and the rest dim", html.index("One") < html.index("two") and html.count(bright) == 2 and html.count(dim) == 2, html)
bar.words = [("a<b>", 0, 1)]
check("words are escaped", "&lt;b&gt;" in bar.render(0))
bar.clear()
check("an empty caption clears and hides the bar", bar.text() == "" and not bar.isVisible() and not bar.timer.isActive())
bar.feed("not json")
check("a bad payload clears quietly", bar.text() == "")
print(f"{len(bad)} failure(s)" if bad else "all caption checks passed")
sys.exit(1 if bad else 0)
