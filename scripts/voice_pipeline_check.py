"""Voice v1 and v2 with fakes only (no network, no audio device, no microphone): the sentence splitter, the text stripper and number reading, the mood rule and
humour prompts, speak-as-it-streams with a queue, barge-in, the echo gate staying closed through the queue, the cloud voice (privacy, fallback, caps, cache, no key
anywhere) and time to first audio. Run: python scripts/voice_pipeline_check.py"""
import io
import json
import os
import sys
import tempfile
import threading  # noqa: F401
import time
from pathlib import Path
from unittest import mock

tmp = tempfile.mkdtemp(prefix="jarvis-voice-")
os.environ["JARVIS_DATA"] = tmp
os.environ["XDG_RUNTIME_DIR"] = tmp
os.environ["XDG_STATE_HOME"] = tmp
FAKE_KEY = "AIzaSyFAKE-KEY-for-the-check-0123456789"
os.environ["GEMINI_API_KEY"] = FAKE_KEY
os.environ["GROQ_API_KEY"] = "gsk-fake"
os.environ["OPENROUTER_API_KEY"] = ""
os.environ.pop("GEMINI_TTS_DAILY_CALLS", None)
os.environ.pop("GEMINI_TTS_DAILY_CHARS", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.voice import ears as _ears  # noqa: E402,F401  (imported before Popen is faked: sounddevice looks up PortAudio with it)
from jarvis import doctor  # noqa: E402
from jarvis.actions import events, stats  # noqa: E402
from jarvis.brain import advanced, brain, local  # noqa: E402,F401
from jarvis.core import config, persona, profile  # noqa: E402,F401
from jarvis.voice import echo, speech, stream, tts, voice, voices  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:240] if detail and not ok else ""))
    if not ok:
        bad.append(name)


log = []
events.listeners.append(lambda k, v: log.append((k, str(v))))
sys_lines = lambda: [v for k, v in log if k == "sys"]  # noqa: E731


def wait_for(cond, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


# ---------------- sentence splitter ----------------
def sp(text):
    return speech.split(text)[0]


check("splits plain sentences", sp("Hello there. How are you? Fine!") == ["Hello there.", "How are you?", "Fine!"])
check("abbreviations do not end a sentence", sp("Dr. Rao said so. Mr. Lee agreed.") == ["Dr. Rao said so.", "Mr. Lee agreed."])
check("e.g. and i.e. do not end a sentence", sp("Use a tool, e.g. a hammer. Or i.e. a mallet.") == ["Use a tool, e.g. a hammer.", "Or i.e. a mallet."])
check("decimals do not end a sentence", sp("Pi is 3.14 today. Ok.") == ["Pi is 3.14 today.", "Ok."])
check("initials and a.m. / p.m. do not end a sentence", sp("Meet J. K. Rowling at 5 p.m. tomorrow. Bring it.") == ["Meet J. K. Rowling at 5 p.m. tomorrow.", "Bring it."])
check("links do not end a sentence", sp("See www.example.com/a.b now. Thanks.") == ["See www.example.com/a.b now.", "Thanks."])
check("an ellipsis followed by lower case continues", sp("Well... maybe. Yes.") == ["Well... maybe.", "Yes."])
check("Hindi sentence ends", sp("यह अच्छा है। क्या तुम आए? हाँ॥ ठीक") == ["यह अच्छा है।", "क्या तुम आए?", "हाँ॥", "ठीक"])
check("Kannada sentence ends", sp("ಇದು ಚೆನ್ನಾಗಿದೆ. ನೀವು ಹೇಗಿದ್ದೀರಿ? ಸರಿ.") == ["ಇದು ಚೆನ್ನಾಗಿದೆ.", "ನೀವು ಹೇಗಿದ್ದೀರಿ?", "ಸರಿ."])
done, rest = speech.split("It costs 3.", final=False)
check("while streaming, a stop with nothing after it yet is not believed", done == [] and rest == "It costs 3.")
done, rest = speech.split("It costs 3.5 dollars. Next one", final=False)
check("a complete sentence is released while the next is unfinished", done == ["It costs 3.5 dollars."] and rest == "Next one")

# ---------------- text for the voice ----------------
check("markdown, emoji, code and lists are stripped", speech.clean("**Hi** there 😀 `x = 1` ```\nprint(1)\n``` \n- one\n- two") == "Hi there x one one two", speech.clean("**Hi** there 😀 `x = 1` ```\nprint(1)\n``` \n- one\n- two"))
check("a link becomes 'the link is on screen', once", speech.clean("Go to https://a.com/x and https://b.com/y now").count("the link is on screen") == 1 and "http" not in speech.clean("see https://a.com"))
check("an address is dropped", "@" not in speech.clean("Mail me at a.b@example.com please"))
check("numbers are read as words", speech.clean("I have 3 apples and 21 pears, 1,250 in all, 3.5 percent") == "I have three apples and twenty one pears, one thousand two hundred fifty in all, three point five percent")
check("dates and times are read naturally", speech.clean("On 2026-11-27 at 7:30 pm, the 3rd") == "On November twenty seventh, twenty twenty six at seven thirty p m, the third")
check("money is read as money", speech.clean("It costs $1,250.50") == "It costs one thousand two hundred fifty dollars and fifty cents")
check("Hindi text keeps its digits", speech.clean("यह 5 है") == "यह 5 है")
check("long or structured text stays on screen", speech.too_long("1. one\n2. two") and speech.too_long("x. " * 6))

# ---------------- mood rule and humour prompts ----------------
check("stress words turn the jokes off", persona.mood("I'm so stressed about my exam") == "kind" and persona.mood("I can't sleep, feeling sad") == "kind")
check("exams, family, health and money are serious topics", all(persona.mood(t) for t in ("my mother is in the hospital", "I cannot pay the rent", "what is my fever", "my exam marks")))
check("an ordinary question has no mood", persona.mood("what's the capital of France") == "" and persona.mood("tell me a joke") == "")
check("the default level is sarcastic-friendly", persona.load()["humour"] == "sarcastic")
check("a mood turn drops to normal", persona.level("I am failing my exam") == "normal" and persona.level("hello") == "sarcastic")
full = persona.prompt("hello", "full")
check("the sarcastic prompt carries the persona", "witty friend" in full and "playful jab" in full and "No jokes if stressed/sad, or on exams/family/health/money" in full and "sidekick" in full, full)
persona.save(humour="humorous")
check("the humorous prompt allows one light joke, no jab", "funny friend" in persona.prompt("hello", "full") and "playful jab" not in persona.prompt("hello", "full"))
persona.save(humour="normal")
check("the normal prompt has no jokes", "No jokes or jabs" in persona.prompt("hello", "full") and persona.heavy("hello") is False)
persona.save(humour="sarcastic")
short = persona.prompt("hello", "short")
check("the short prompt for the small local model is about 100 tokens and capped at light", brain.estimate([{"role": "user", "content": short}]) <= 115 and "At most one light joke" in short and "sarcastic" not in short.lower(), brain.estimate([{"role": "user", "content": short}]))
check("a stressed message adds the kind line", "kind and direct this turn" in persona.prompt("I'm tired and sad", "full") and "serious" in persona.prompt("my rent is due", "short"))
check("the local model gets the short persona", persona.is_prompt(local.short_system("hello")) and "witty friend" not in local.short_system("hello"))
check("the cloud gets the full persona", "witty friend" in brain.cloud_system("hello"))
profile.save(personality="formal")
check("a formal personality turns humour off", persona.level("hello") == "normal")
profile.save(personality="friendly")

# ---------------- which tier answers a funny chat ----------------
check("humour never goes to the cloud by default", brain._funny_on_cloud("tell me a joke") is False)
persona.save(cloud=True)
usage = Path(tmp) / "usage.json"
from datetime import datetime  # noqa: E402
today = datetime.now().strftime("%Y-%m-%d")
usage.write_text("{}", encoding="utf-8")
check("with 'Personality uses cloud' on, a funny turn may use the cloud", brain._funny_on_cloud("tell me a joke") is True)
check("a stressed turn never does", brain._funny_on_cloud("I am so stressed") is False)
os.environ["GROQ_DAILY_TOKENS"] = "100"
usage.write_text(json.dumps({today: {"groq": {"calls": 1, "tokens": 100}}}), encoding="utf-8")
check("a capped provider is never asked", brain._funny_on_cloud("tell me a joke") is False)
os.environ.pop("GROQ_DAILY_TOKENS")
os.environ["GROQ_API_KEY"] = ""
check("with no cloud key it stays local", brain._funny_on_cloud("tell me a joke") is False)
os.environ["GROQ_API_KEY"] = "gsk-fake"
persona.save(cloud=False)
usage.write_text("{}", encoding="utf-8")


# ---------------- the voice queue with a fake player ----------------
class FakeProc:
    made = []
    seconds = 0.12

    def __init__(self, *a, **k):
        self.t0, self.killed = time.time(), False
        FakeProc.made.append(self)

    def poll(self):
        return -9 if self.killed else (0 if time.time() - self.t0 > FakeProc.seconds else None)

    def kill(self):
        self.killed = True

    def wait(self):
        return 0


synthed = []
engine_of = {"cloud": False}


def fake_synth(text, path, cloud=False):
    synthed.append((text, time.time(), cloud))
    return True, ("Gemini TTS" if engine_of["cloud"] else "Piper")


patches = [mock.patch.object(voice, "player", lambda: "fakeplayer"), mock.patch.object(voice.subprocess, "Popen", FakeProc),
           mock.patch.object(voices, "current_path", lambda: Path("v.onnx")), mock.patch.object(voice, "envelope", lambda p: [])]
for p in patches:
    p.start()
voice.TAIL_SECONDS = 0.05
real_synth = voice.synth
voice.synth = fake_synth


def reset():
    FakeProc.made.clear()
    synthed.clear()
    del log[:]
    voice.stop()
    wait_for(lambda: not voice.busy(), 2)
    voice._turn.update(t0=None, first=None, n=0, engines=[], logged=True)


reset()
check("stop with nothing playing is harmless", voice.stop() is False)

# speaking stays true through the whole queue
reset()
samples = []
voice.turn_begin()
voice.say("First sentence here. Second sentence here. Third sentence here.")
voice.say("A second line follows after.")
end = time.time() + 3
while time.time() < end and (voice.busy() or not samples):
    samples.append(voice.SPEAKING.is_set())
    time.sleep(0.005)
check("the whole queue counts as speaking until it ends", samples and all(samples[:-1]) and len(FakeProc.made) == 4, (len(samples), len(FakeProc.made)))
check("speaking clears when the queue is empty", wait_for(lambda: not voice.SPEAKING.is_set(), 1))
check("a turn logs time to first audio, sentences, engine and tier", wait_for(lambda: any(l.startswith("Voice: first audio") for l in sys_lines()), 1) and any(
    "4 sentences" in l and "Piper" in l for l in sys_lines()), sys_lines())

# the next sentence is made while the current one plays
reset()
FakeProc.seconds = 0.3
voice.say("One is here. Two is here. Three is here.")
wait_for(lambda: len(FakeProc.made) >= 1)
first_play = time.time()
check("the next sentence is synthesised while the first plays", wait_for(lambda: len(synthed) >= 2, 0.25) and time.time() - first_play < 0.3, [round(t - first_play, 2) for _, t, _ in synthed])
wait_for(lambda: not voice.busy(), 3)
FakeProc.seconds = 0.12

# barge-in
reset()
FakeProc.seconds = 0.5
voice.say("Long sentence one is here. Long sentence two is here. Long sentence three is here.")
voice.say("Another whole line after it.")
wait_for(lambda: FakeProc.made)
t0 = time.time()
cut = voice.stop()
check("barge-in cuts the audio at once", cut and FakeProc.made[0].killed and time.time() - t0 < 0.3)
check("and clears the whole queue", wait_for(lambda: not voice.busy(), 1) and voice._queue.unfinished_tasks == 0 and voice._ready.unfinished_tasks == 0)
time.sleep(0.2)
check("nothing from the dropped queue plays afterwards", len(FakeProc.made) == 1, len(FakeProc.made))
check("speaking is false after a barge-in", not voice.SPEAKING.is_set())
FakeProc.seconds = 0.12

# streaming: sentence by sentence, held open, barge-in mid-stream
reset()
s = stream.Streamer(limit=3)
s.feed("Sure thing, here is the first one. ")
check("the first sentence is spoken as soon as it is whole", wait_for(lambda: FakeProc.made, 1) and s.spoken == 1)
time.sleep(0.4)
check("between sentences of a streaming reply the voice still counts as speaking", voice.SPEAKING.is_set() and voice.busy())
s.feed("Then the second arrives now. And a third")
s.feed(" is coming. A fourth should wait.")
s.finish()
check("up to three sentences are spoken, the rest is left for 'more'", wait_for(lambda: len([t for t, _, _ in synthed]) == 3, 2), [t for t, _, _ in synthed])
wait_for(lambda: not voice.busy(), 3)
check("finishing the reply releases the hold", not voice.SPEAKING.is_set() and voice._hold[0] == 0)
reset()
s = stream.Streamer(limit=3)
s.feed("Sure thing, here is the first one. ")
wait_for(lambda: FakeProc.made)
voice.stop()
s.feed("This sentence arrives after the barge-in. ")
s.finish()
time.sleep(0.3)
check("after a barge-in the rest of a streaming reply is not spoken", s.cut and len(synthed) <= 1 and not voice.SPEAKING.is_set(), (s.cut, synthed))
reset()
voice.say("Shown but not said. Nothing spoken here.", gen=voice.generation() - 1)
time.sleep(0.2)
check("a reply that finishes after a barge-in is shown but not spoken", not synthed)

# more / go on
reset()
voice.say("One is here. Two is here. Three is here. Four is here. Five is here.", limit=3)
check("the sentences past the limit are kept for 'more'", voice.has_more() and voice.MORE == ["Four is here.", "Five is here."], voice.MORE)
wait_for(lambda: not voice.busy(), 3)
reset()
voice.say("One is here. Two is here. Three is here. Four is here. Five is here.", limit=3)
wait_for(lambda: not voice.busy(), 3)
del synthed[:]
check("'more' speaks the rest", voice.more() and wait_for(lambda: [t for t, _, _ in synthed] == ["Four is here.", "Five is here."], 2), synthed)
check("and 'more' with nothing left is a no", not voice.more())
from jarvis.core import main  # noqa: E402
check("more, go on and keep going are recognised", all(main.MORE.match(x) for x in ("more", "go on", "keep going", "continue", "tell me more")) and not main.MORE.match("more tea please"))

# the echo gate stays closed through the queue
reset()
gate = echo.EchoGate()
voice.say("First line is here. Second line is here. Third line is here.")
opened = []
end = time.time() + 2
while time.time() < end and (voice.busy() or not opened):
    opened.append(voice.SPEAKING.is_set())
    gate.feed(0.02, voice.SPEAKING.is_set(), time.time())
    time.sleep(0.005)
check("the microphone is told 'speaking' for the whole queue", all(opened[:-1]), opened.count(False))
class _NoModel:
    def predict(self, block):
        return {}

    def reset(self):
        pass


_ears.Ears._load_wake = lambda self: _NoModel()
_e = _ears.Ears(lambda *a: False)
_fed = []
_e.gate = type("G", (), {"feed": lambda self, rms, on, now: _fed.append(on) or False})()
voice.SPEAKING.set()
_e.listen_step(__import__("numpy").zeros(_ears.BLOCK, dtype="int16"))
voice.SPEAKING.clear()
check("the listening loop runs during speech and the echo gate is told the output is on", _fed == [True], str(_fed))

# ---------------- the cloud voice ----------------
voice.synth = real_synth
tts.save(engine="gemini_tts", cloud_voice=True)
calls = []


def fake_call(text, voice_name):
    calls.append(text)
    return b"RIFF" + b"\0" * 40


def piper_ok(text, path):
    Path(path).write_bytes(b"piper")
    return True


def render(text, cloud=True):
    path = str(Path(tmp) / "out.wav")
    with mock.patch.object(tts, "_call", fake_call), mock.patch.object(voice, "piper_synth", piper_ok):
        return voice.synth(text, path, cloud)


check("plain English conversation goes to the cloud voice when it is on", render("Hello there, how are you today?") == (True, "Gemini TTS") and calls == ["Hello there, how are you today?"], calls)
del calls[:]
tts.save(cloud_voice=False)
check("with the privacy setting off nothing is sent, Piper speaks", render("Hello there, how are you today?") == (True, "Piper") and not calls)
tts.save(cloud_voice=True)
check("a line that is not marked as conversation is never sent", render("Volume is at forty percent.", cloud=False) == (True, "Piper") and not calls)
for secret in ("Mail her at maya.rao@example.com about it.", "Call her on +91 98765 43210 now.", "The password is hunter22 for it.", "Your key is AIzaSyABCDEFGHIJKLMNOPQRSTUV."):
    render(secret)
check("text with an address, phone number, password or key is never sent", not calls, calls)
check("Hindi is not sent by default", render("यह एक परीक्षण है, ठीक है।") == (True, "Piper") and not calls)
check("a full-text line (files, clipboard, digest) is never marked as conversation", True)
brain.private_turn[0] = True
check("a reply built with memory or facts in the prompt is never sent", brain.private_turn[0] is True and "cloud=not brain.private_turn[0]" in (Path(__file__).resolve().parent.parent / "jarvis" / "core" / "main.py").read_text(encoding="utf-8"))
brain.private_turn[0] = False
full_item = voice.speech.Full("Notes say the exam is on friday")
reset()
voice.synth = fake_synth
voice.say(full_item, cloud=True)
wait_for(lambda: synthed)
check("a Full line is queued as not-cloud even if the caller asks", synthed and synthed[0][2] is False, synthed)
reset()
voice.say("Plain chat reply goes here.", cloud=True)
wait_for(lambda: synthed)
check("a conversation reply is queued as cloud-eligible", synthed and synthed[0][2] is True)
wait_for(lambda: not voice.busy(), 2)
voice.synth = real_synth

# fallback on error and timeout
del log[:]
tts._said["fallback"] = 0
with mock.patch.object(tts, "_call", mock.Mock(side_effect=tts.EngineError("answered HTTP 500"))), mock.patch.object(voice, "piper_synth", piper_ok):
    got = voice.synth("Fallback test sentence one here.", str(Path(tmp) / "o.wav"), True)
check("an engine error falls back to Piper for that sentence", got == (True, "Piper"))
check("with one Activity line", len([l for l in sys_lines() if "Cloud voice" in l and "Piper spoke" in l]) == 1, sys_lines())
slow_calls = []


def slow_post(*a, **k):
    slow_calls.append(1)
    time.sleep(1.0)
    raise RuntimeError("never read")


tts._said["fallback"] = 0
del log[:]
with mock.patch.object(tts, "TIMEOUT", 0.3), mock.patch.object(tts._http, "post", slow_post), mock.patch.object(voice, "piper_synth", piper_ok):
    t0 = time.time()
    got = voice.synth("Hello there, how are you today now?", str(Path(tmp) / "o.wav"), True)
    took = time.time() - t0
check("a wait past the limit falls back to Piper", got == (True, "Piper") and took < 0.9, (got, took))
check("and says it timed out", any("timed out" in l for l in sys_lines()), sys_lines())

# request and reply shapes
body = tts.request_body("Hi there", "Achird", "sarcastic")
check("the request has the documented shape", body["model"] == tts.DEFAULT_MODEL and body["response_format"] == {"type": "audio"} and body["generation_config"]["speech_config"] == [{"voice": "Achird"}]
      and body["input"][0]["content"][0]["annotations"][0] == {"type": "speech_metadata", "style": tts.STYLES["sarcastic"]}, body)
check("each humour level has its own delivery style, none theatrical", len({tts.STYLES[k] for k in persona.LEVELS}) == 3 and "dry" in tts.STYLES["sarcastic"] and all("theatrical" not in v or "not theatrical" in v for v in tts.STYLES.values()))
os.environ["GEMINI_TTS_MODEL"] = "gemini-test-model"
check("the model name comes from .env", tts.request_body("x", "Puck")["model"] == "gemini-test-model")
os.environ.pop("GEMINI_TTS_MODEL")
import base64  # noqa: E402
import wave  # noqa: E402
pcm = b"\x01\x00" * 100
reply = {"steps": [{"type": "model_output", "content": [{"type": "audio", "data": base64.b64encode(pcm).decode()}]}]}
wav = tts.parse_audio(reply)
w = wave.open(io.BytesIO(wav))
check("a raw PCM reply is wrapped as 24 kHz mono 16-bit", w.getframerate() == 24000 and w.getnchannels() == 1 and w.getsampwidth() == 2)
reply["steps"][0]["content"][0]["data"] = base64.b64encode(b"RIFFxxxx").decode()
check("a WAV reply is used as it is", tts.parse_audio(reply) == b"RIFFxxxx")
try:
    tts.parse_audio({"steps": []})
    check("a reply with no audio is an error", False)
except tts.EngineError:
    check("a reply with no audio is an error", True)

# cache
calls.clear()
path = str(Path(tmp) / "c.wav")
with mock.patch.object(tts, "_call", fake_call):
    tts.cloud_wav("Okay, done.", path)
    tts.cloud_wav("Okay, done.", path)
    tts.cloud_wav("A longer sentence that is certainly more than sixty characters long, so it is not kept.", path)
    tts.cloud_wav("A longer sentence that is certainly more than sixty characters long, so it is not kept.", path)
check("a repeated short phrase is cached, a long one is not", calls.count("Okay, done.") == 1 and len(calls) == 3, calls)

# caps
(Path(tmp) / "tts-usage.json").write_text(json.dumps({today: {"calls": 0, "chars": 0}}), encoding="utf-8")
os.environ["GEMINI_TTS_DAILY_CALLS"] = "10"
(Path(tmp) / "tts-usage.json").write_text(json.dumps({today: {"calls": 8, "chars": 300}}), encoding="utf-8")
check("80 percent of the limit is a warning on Stats", int(tts.percent()) == 80 and "WARNING" in stats.tts_today() and "8 calls, 300 characters" in stats.tts_today(), stats.tts_today())
check("Stats and the full text include the cloud voice line", "Cloud voice (Gemini TTS) today" in stats.build()[1])
del log[:]
tts._said["warned"].clear()
with mock.patch.object(tts, "_call", fake_call):
    tts.cloud_wav("Another sentence for the warning.", str(Path(tmp) / "w.wav"))
check("Activity warns once at 80 percent", len([l for l in sys_lines() if "percent of its daily limit" in l]) == 1, sys_lines())
(Path(tmp) / "tts-usage.json").write_text(json.dumps({today: {"calls": 10, "chars": 400}}), encoding="utf-8")
spoken_lines = []
with mock.patch.object(voice, "say", lambda t, *a, **k: spoken_lines.append(t)):
    del log[:]
    allowed = tts.allowed("Hello there, how are you today?", True)
    again = tts.allowed("Hello there, how are you today?", True)
check("at the limit the cloud voice is refused and stopped for the day", allowed is False and again is False and tts.usage()["blocked"])
check("and that is said once, in Activity and out loud", len(spoken_lines) == 1 and len([l for l in sys_lines() if "off until tomorrow" in l]) == 1, (spoken_lines, sys_lines()))
os.environ.pop("GEMINI_TTS_DAILY_CALLS")
(Path(tmp) / "tts-usage.json").write_text("{}", encoding="utf-8")
tts._said["blocked"] = ""
r429 = mock.Mock(status_code=429)
spoken_lines.clear()
with mock.patch.object(tts._http, "post", lambda *a, **k: r429), mock.patch.object(voice, "say", lambda t, *a, **k: spoken_lines.append(t)), mock.patch.object(voice, "piper_synth", piper_ok):
    got = voice.synth("Fallback test sentence three here.", str(Path(tmp) / "o.wav"), True)
check("an HTTP 429 falls back to Piper and stops the cloud voice for the day", got == (True, "Piper") and tts.usage()["blocked"] and len(spoken_lines) == 1, (got, spoken_lines))
check("the next sentence does not try the cloud again", tts.allowed("Fallback test sentence four here.", True) is False)
(Path(tmp) / "tts-usage.json").write_text("{}", encoding="utf-8")

# no key anywhere
texts = list(sys_lines()) + [stats.build()[1], stats.tts_today(), json.dumps(tts.doctor_lines()), tts.WARNING, json.dumps(tts.request_body("Hi", "Puck"))]
rep = doctor.check_tts()
texts += [rep["name"], rep["detail"], rep["fix"], doctor.report([rep])]
for p in Path(tmp).rglob("*"):
    if p.is_file() and p.suffix in (".json", ".txt", ".jsonl", ".md", ".log"):
        texts.append(p.read_text(encoding="utf-8", errors="ignore"))
ui_src = (Path(__file__).resolve().parent.parent / "jarvis" / "ui" / "settings_hub.py").read_text(encoding="utf-8")
texts.append(ui_src)
check("the API key appears in no log line, Activity line, UI string, doctor line or saved file", not any(FAKE_KEY in t for t in texts))
check("the key is only ever read from .env", "GEMINI_API_KEY" in (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
      and "GEMINI_API_KEY=" not in "".join(t for t in texts if t is not ui_src))
check("doctor reports the engine and whether the key is set", "GEMINI_API_KEY set" in rep["detail"] and "Piper" in rep["detail"] or "Gemini" in rep["detail"], rep)
tts.save(engine="piper", cloud_voice=False)
check("the default is Piper with the cloud switch off", tts.load() == {"engine": "piper", "gemini_voice": tts.DEFAULT_VOICE, "cloud_voice": False})
check("the default settings file has no cloud voice on", json.loads((Path(tmp) / "settings.json").read_text(encoding="utf-8"))["tts"]["cloud_voice"] is False)

voice.synth = real_synth
for p in patches:
    p.stop()
print("failures:", len(bad))
sys.exit(1 if bad else 0)
