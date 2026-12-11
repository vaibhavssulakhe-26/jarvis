"""Mood voices: off by default, bounded Piper values, a cloud style phrase, Piper fallback, no change to the words, no error text spoken.
Run: python scripts/mood_check.py"""
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-mood-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_RUNTIME_DIR=str(tmp), XDG_STATE_HOME=str(tmp), BRAIN_MODE="hybrid")
os.environ.pop("MOOD_VOICE", None)
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.actions import tools  # noqa: E402
from jarvis.brain import brain  # noqa: E402
from jarvis.core import main, presets  # noqa: E402
from jarvis.voice import mood, tts, voice  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


plain_style = tts.style("normal")
check("mood voices are off by default", not mood.enabled() and mood.for_text("anything at all") == "" and mood.use("could not do that") == "")
check("off: the cloud style is the ordinary one", tts.style("normal") == plain_style and "upbeat" not in plain_style)
check("off: Piper gets no changes", mood.piper_values(mood.active()) is None)
try:
    tools.TOOLS["set_mood"]["fn"]({"mood": "stern"})
    check("off: a mood request says the feature is off", False)
except tools.ToolError as e:
    check("off: a mood request says the feature is off", "switched off" in str(e) and "MOOD_VOICE" in str(e))

for m in mood.MOODS:
    length, noise, noise_w = mood.piper_values(m)
    lo, hi = mood.BOUNDS["length"], mood.BOUNDS["noise"]
    check(f"Piper values for {m} are inside the bounds", lo[0] <= length <= lo[1] and hi[0] <= noise <= hi[1] and mood.BOUNDS["noise_w"][0] <= noise_w <= mood.BOUNDS["noise_w"][1])
check("the changes are small", all(abs(mood.piper_values(m)[0] - 1.0) <= 0.15 for m in mood.MOODS))
with mock.patch.dict(mood.PIPER, {"calm": (9.0, 5.0, 5.0)}):
    check("out-of-range values are clamped", mood.piper_values("calm") == (1.15, 0.9, 1.0))
check("an unknown mood changes nothing", mood.piper_values("angry") is None and mood.piper_values("") is None)

mood.set_enabled(True)
check("the setting turns it on", mood.enabled())
check("the saved persona preset has a default mood or none", mood.for_text("Hello there.") in ("",) + mood.MOODS)
with mock.patch.object(presets, "get", lambda key=None: {"mood": "upbeat", "tone": "", "speed": 1.0}):
    check("a preset's mood applies", mood.for_text("Nice to see you.") == "upbeat")
    check("an error line is stern", mood.for_text("I could not do that, it failed.") == "stern")
    mood.set_session("playful")
    check("an owner request beats the rules and the preset", mood.for_text("I could not do that.") == "playful")
    mood.set_session("normal")
    check("normal clears the request", mood.session() == "" and mood.for_text("Nice day.") == "upbeat")
    mood.use("Nice day.")
    check("the cloud style carries the mood", "upbeat and energetic" in tts.style("normal") and tts.style("normal") != plain_style)
    mood.set_session("stern")
    mood.use("Fine.")
    check("the stern style asks for firm, never harsh", "never harsh" in tts.style("normal"))
    mood.set_session("normal")

check("moods are parsed from requests", [mood.parse(t) for t in ("talk excited", "be stern", "sound calm please", "be playful", "talk normal")] == ["upbeat", "stern", "calm", "playful", "normal"])
check("ordinary sentences name no mood", mood.parse("what time is it") is None and mood.parse("tell me something calm") is None)
route = next((a for rx, a, fn, *rest in main.DIRECT if rx.match("talk excited")), None)
check("a spoken request routes to the mood tool", route == "set_mood" and next(a for rx, a, fn, *rest in main.DIRECT if rx.match("be stern")) == "set_mood")
check("the mood tool answers in one line when on", tools.TOOLS["set_mood"]["fn"]({"mood": "stern"}) == "Okay, I will sound stern." and mood.session() == "stern")
mood.set_session("")

src = (Path(mood.__file__)).read_text(encoding="utf-8")
words = "damn shit fuck stupid idiot dumb hell moron".split()
check("no mood phrase carries an insult or a swear word", not any(re.search(rf"\b{w}\b", " ".join(mood.STYLE.values()) + src.split('ERROR_LINE')[0], re.I) for w in words))
check("a mood only ever names a delivery, never new words", all(mood.for_text(s) in ("",) + mood.MOODS for s in ("Hello.", "It failed.", "?", "")))

# Piper receives the bounded values
captured = {}


class FakeVoice:
    def synthesize_wav(self, text, f, syn_config=None):
        captured["cfg"] = syn_config
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\x00\x00" * 1600)


with mock.patch.object(voice, "_load", lambda path=None: FakeVoice()), mock.patch.object(voice.voices, "path_for", lambda t: "x"):
    mood.set_enabled(False)
    mood.use("Hello.")
    voice.piper_synth("Hello.", str(tmp / "off.wav"))
    off_cfg = captured["cfg"]
    mood.set_enabled(True)
    mood.set_session("calm")
    mood.use("Hello.")
    voice.piper_synth("Hello.", str(tmp / "calm.wav"))
    calm_cfg = captured["cfg"]
    check("off: Piper noise settings stay at the model's own", off_cfg.noise_scale is None and off_cfg.noise_w_scale is None)
    check("on: Piper gets the mood's noise settings", calm_cfg.noise_scale == 0.55 and calm_cfg.noise_w_scale == 0.7)
    check("on: calm is a little slower", calm_cfg.length_scale > off_cfg.length_scale and calm_cfg.length_scale / off_cfg.length_scale <= 1.15)

# a cloud failure falls back to Piper, with the mood
made = []
with mock.patch.object(tts, "allowed", lambda text, cloud: True), mock.patch.object(tts, "cloud_wav", lambda text, path: False), \
        mock.patch.object(voice, "piper_synth", lambda text, path: made.append(mood.active()) or True):
    ok, engine = voice.synth("Hello.", str(tmp / "c.wav"), True)
check("a cloud failure falls back to Piper", ok and engine == "Piper" and made == ["calm"])
check("the cloud deadline setting is still in the cloud voice", "GEMINI_TTS_TIMEOUT_MS" in Path(tts.__file__).read_text(encoding="utf-8"))

spoken = "That did not work, please try again."
note = brain.notice("HTTP 500 from provider: invalid key sk-123 raw error text", spoken)
check("error text is never the spoken part", note.spoken == spoken and "HTTP" not in note.spoken and mood.rule(note.spoken) == "")
mood.set_session("")
print(f"{len(bad)} failure(s)" if bad else "all mood checks passed")
sys.exit(1 if bad else 0)
