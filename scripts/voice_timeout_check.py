"""Checks the voice-side deadlines with fakes: speech recognition chooses cloud or local per call and retries once on a timeout, 429 or 5xx (never on a
401), the cloud voice answers inside one short deadline whatever the request does, and streamed speech survives line breaks and markdown but stops
at code. Run: python scripts/voice_timeout_check.py"""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-vt-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), GROQ_API_KEY="gsk_voice_check_123456",
                  GEMINI_API_KEY="fake-gemini-key")
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

import numpy as np  # noqa: E402

from jarvis.core import lang  # noqa: E402
from jarvis.voice import speech, stream, stt, tts, voice  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


def resp(status=200, body=None):
    r = mock.Mock(status_code=status)
    r.json.return_value = body if body is not None else {"text": "open the browser", "language": "english"}
    return r


AUDIO = np.zeros(1600, dtype=np.float32)
lang.set_listening("en")

# cloud or local, per call
os.environ["STT"] = "local"
check("local when STT is local", stt.cloud() is False)
os.environ["STT"] = "groq"
check("cloud as soon as STT is groq, with no restart", stt.cloud() is True)
os.environ["BRAIN"] = "offline"
check("offline mode turns the cloud off for the next sentence", stt.cloud() is False)
os.environ.pop("BRAIN")

# one bounded retry
with mock.patch.object(stt, "_http") as http, mock.patch.object(stt.time, "sleep", lambda s: None):
    http.post.side_effect = [resp(429), resp()]
    text = stt._groq(AUDIO)
    check("a 429 is retried once and the retry's text is used", text == "open the browser" and http.post.call_count == 2, str(http.post.call_count))
with mock.patch.object(stt, "_http") as http, mock.patch.object(stt.time, "sleep", lambda s: None):
    http.post.side_effect = [resp(503), resp(503), resp()]
    check("two failures in a row stop at one retry", stt._groq(AUDIO) is None and http.post.call_count == 2)
with mock.patch.object(stt, "_http") as http, mock.patch.object(stt.time, "sleep", lambda s: None):
    http.post.side_effect = [TimeoutError("slow"), resp()]
    check("a timeout is retried once", stt._groq(AUDIO) == "open the browser" and http.post.call_count == 2)
with mock.patch.object(stt, "_http") as http, mock.patch.object(stt.time, "sleep", lambda s: None):
    http.post.side_effect = [resp(401), resp()]
    check("a refused key is not retried", stt._groq(AUDIO) is None and http.post.call_count == 1)
with mock.patch.object(stt, "_http") as http:
    http.post.return_value = resp(body={"text": "Tamam, bu iyi", "language": "turkish"})
    http.post.side_effect = [resp(body={"text": "Tamam, bu iyi", "language": "turkish"}), resp()]
    lang.set_listening("auto")
    stt._groq(AUDIO)
    check("an unknown language costs exactly one extra request", http.post.call_count == 2)
lang.set_listening("en")

# the cloud voice: one deadline
def slow_post(*a, **k):
    time.sleep(3)
    return mock.Mock(status_code=200)


with mock.patch.object(tts, "_http") as http, mock.patch.object(tts, "TIMEOUT", 0.5):
    http.post.side_effect = slow_post
    t0 = time.time()
    try:
        tts._call("hello there friend", "Achird")
        ok = False
    except tts.EngineError as e:
        ok = "timed out" in str(e)
    took = time.time() - t0
check("a stuck cloud voice request gives up at the deadline", ok and took < 1.2, f"{took:.1f}s")
check("the default deadline is about two seconds", 1.5 <= tts.TIMEOUT <= 3)
with mock.patch.object(tts, "_http") as http:
    http.post.return_value = mock.Mock(status_code=429)
    try:
        tts._call("hello", "Achird")
        ok = False
    except tts.EngineError as e:
        ok = str(e) == "limit"
check("a 429 from the cloud voice is the limit signal", ok)
with mock.patch.object(tts, "_http") as http:
    http.post.side_effect = ConnectionError("down")
    try:
        tts._call("hello", "Achird")
        ok = False
    except tts.EngineError as e:
        ok = "ConnectionError" in str(e)
check("a network error is reported by type", ok)

# streamed speech
spoken = []
with mock.patch.object(voice, "speak_part", lambda text, cloud=False, gen=None: spoken.append(text) or True), mock.patch.object(voice, "hold", lambda: None), \
        mock.patch.object(voice, "release", lambda: None):
    s = stream.Streamer(limit=5)
    for piece in ("Here is the first idea.\n", "- The second idea is a bullet point.\n", "**Bold start** and the third idea follows now. ", "Fourth sentence is plain text."):
        s.feed(piece)
    s.finish()
check("a line break or a bullet does not end spoken output", s.spoken >= 3, str(spoken))
check("markdown markers are not spoken as symbols", all("**" not in t and not t.lstrip().startswith("-") for t in spoken), str(spoken))
spoken.clear()
with mock.patch.object(voice, "speak_part", lambda text, cloud=False, gen=None: spoken.append(text) or True), mock.patch.object(voice, "hold", lambda: None), \
        mock.patch.object(voice, "release", lambda: None):
    s = stream.Streamer(limit=5)
    s.feed("Here is a short intro sentence.\n```python\nprint(1)\n```\nAnd afterwards more text here.")
    s.finish()
check("code stops the spoken part", all("print" not in t and "afterwards" not in t for t in spoken) and spoken == ["Here is a short intro sentence."], str(spoken))
check("a table row stops it too", stream.STRUCTURE.search("| a | b |") is not None)
check("up to five sentences are spoken by default", speech.SHORT_SENTENCES == 5 and speech.shorten("One. Two. Three. Four. Five. Six.") == "One. Two. Three. Four. Five.")
check("'more' still has the rest", speech.rest("One. Two. Three. Four. Five. Six.") == ["Six."])
sys.exit(1 if bad else 0)
