"""Checks the brain's deadline, stream and budget handling with fake streams (no network): a stream must say it is done, a slow dribble and a
dropped stream fall through to the next provider, one request deadline covers every provider, 429 waits are parsed, clamped and never stale,
budget and deadline skips carry their own codes, numbers come from safe_int and each thread has its own HTTP session.
Run: python scripts/stream_check.py"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-stream-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="hybrid",
                  GROQ_API_KEY="gsk_stream_check_value_123456", OPENROUTER_API_KEY="sk-or-stream-check-value-123456")
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from jarvis import traces  # noqa: E402
from jarvis.brain import brain, local  # noqa: E402
from jarvis.core import config  # noqa: E402
from jarvis.core.http import ThreadSession  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


def sse(pieces, done=True, finish=False, delay=0.0, drop_after=None):
    lines = []
    for i, p in enumerate(pieces):
        lines.append("data: " + json.dumps({"choices": [{"delta": {"content": p}, "finish_reason": None}]}))
    if finish:
        lines.append("data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}))
    if done:
        lines.append("data: [DONE]")

    def gen():
        for i, line in enumerate(lines):
            if drop_after is not None and i >= drop_after:
                import requests
                raise requests.ConnectionError("dropped")
            if delay:
                time.sleep(delay)
            yield line
    return gen()


class Resp:
    def __init__(self, lines=None, status=200, headers=None, body=None):
        self._lines, self.status_code, self.headers, self._body = lines, status, headers or {}, body or {}
        self.text = json.dumps(self._body)
        self.encoding = None

    def iter_lines(self, decode_unicode=True):
        return self._lines

    def json(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def reset():
    brain._busy.clear()
    brain.RETRY.clear()
    brain._skipped.clear()
    brain._spent.clear()
    brain.HEALTH.clear()
    brain.FAILED.clear()
    brain._offline_until[0] = 0.0
    brain.clear_deadline()


def stream(messages=None, **kw):
    got = []
    out = brain._groq_stream(messages or [{"role": "user", "content": "hi"}], "m", 100, got.append, **kw)
    return out, "".join(got)


# ---- Groq streams must say they are done ----
reset()
with mock.patch.object(brain._http, "post", lambda *a, **k: Resp(sse(["Hello ", "there."]))):
    (text, code), got = stream()
check("a stream that ends with [DONE] is complete", (text, code) == ("Hello there.", 200) and got == text)
with mock.patch.object(brain._http, "post", lambda *a, **k: Resp(sse(["Hi."], done=False, finish=True))):
    (text, code), _ = stream()
check("a finish reason alone also counts as done", (text, code) == ("Hi.", 200))
with mock.patch.object(brain._http, "post", lambda *a, **k: Resp(sse(["Half an ans"], done=False))):
    (text, code), got = stream()
check("a stream that just ends is partial, not an answer", code == brain.PARTIAL and got == "Half an ans", str((text, code)))
check("and the health record says it failed", brain.HEALTH["groq"]["ok"] is False and brain.HEALTH["groq"]["code"] == brain.PARTIAL)
with mock.patch.object(brain._http, "post", lambda *a, **k: Resp(sse(["One ", "two ", "three"], done=True, drop_after=2))):
    (text, code), _ = stream()
check("a connection that breaks mid-stream is partial", code == brain.PARTIAL and text == "One two ", str((text, code)))
with mock.patch.object(brain._http, "post", lambda *a, **k: Resp(sse([], done=True))):
    (text, code), _ = stream()
check("an empty finished stream is not an answer", text is None and code == -2)

# ---- the request deadline ----
reset()
brain.start_deadline(10)
brain._ctx.deadline = time.monotonic() + 1.0
with mock.patch.object(brain._http, "post", lambda *a, **k: Resp(sse([f"w{i} " for i in range(100)], delay=0.15))):
    t0 = time.time()
    (text, code), got = stream()
took = time.time() - t0
check("a slow dribble is cut at the deadline", took < 2.5 and code == brain.PARTIAL and 0 < len(got) < 100 * 4, f"{took:.1f}s {code}")
brain._ctx.deadline = time.monotonic() - 1
posts = []
with mock.patch.object(brain._http, "post", lambda *a, **k: posts.append(a) or Resp(sse(["x"]))):
    (text, code), _ = stream()
check("a spent deadline sends no request and says why", not posts and code == brain.DEADLINE)
check("the cause is readable", "ran out of time" in brain.why_down("groq"), brain.why_down("groq"))
brain.clear_deadline()
brain._ctx.deadline = time.monotonic() - 5000
check("an old deadline from an earlier request is ignored", brain.time_left() == float("inf"))
brain.start_deadline()
check("each request gets the configured budget", 40 < brain.time_left() <= brain.REQUEST_DEADLINE)
check("timeouts are cut to what is left", brain.cap_timeout(100) <= brain.REQUEST_DEADLINE and brain.cap_timeout(1) == 1)
brain.clear_deadline()
check("with no deadline the timeout is left alone", brain.cap_timeout(25) == 25)

# the chain skips every provider with one distinct code once the budget is spent
reset()
brain._ctx.deadline = time.monotonic() - 1
called = []
chain = [("groq", lambda m, t, j: called.append("groq") or ("x", 200)), ("ollama", lambda m, t, j: called.append("ollama") or ("x", 200))]
with mock.patch.object(brain, "_chain", lambda: chain):
    out = brain.route([{"role": "user", "content": "hi"}], 50, False)
check("an exhausted request calls no provider", out == (None, None) and not called)
check("and each skip is recorded as a deadline skip", brain._skipped.get("groq", (0,))[0] == brain.DEADLINE)
brain.clear_deadline()

# a broken stream falls through: Groq partial, then the next provider answers
reset()
fed = []
partial = Resp(sse(["The answer is "], done=False))
with mock.patch.object(brain._http, "post", lambda *a, **k: partial), \
        mock.patch.object(brain, "_cloud_route", lambda *a, **k: ("The answer is forty-two.", "openrouter")), \
        mock.patch.object(brain, "_room", lambda *a: True):
    text, tier = brain._generate_tiers([{"role": "user", "content": "hi"}], 100, on_delta=brain.Feed(fed.append))
check("a partial stream falls through to the next provider", text == "The answer is forty-two." and tier == "fast", str((text, tier)))
check("what was already streamed is not said twice", "".join(fed) == "The answer is forty-two.", "".join(fed))

# ---- the local stream ----
def local_resp(lines):
    class R:
        status_code = 200

        def iter_lines(self):
            return lines() if callable(lines) else lines

        def close(self):
            pass
    return R()


def chunk(text, done=False):
    d = {"message": {"content": text}, "done": done}
    if done:
        d.update(prompt_eval_count=5, eval_count=3, load_duration=0)
    return json.dumps(d).encode()


body = {"model": "m"}
got = []
with mock.patch.object(local, "request", lambda *a, **k: local_resp([chunk("Hi "), chunk("there", True)])):
    text, meta = local.stream_chat(body, "m", True, on_delta=got.append)
check("the local stream passes each piece to on_delta as it arrives", text == "Hi there" and got == ["Hi ", "there"])
try:
    with mock.patch.object(local, "request", lambda *a, **k: local_resp([chunk("Hi ")])):
        local.stream_chat(body, "m", True)
    check("a local stream that ends without done is an error", False)
except local.LocalError as e:
    check("a local stream that ends without done is an error", e.kind == "dropped", e.kind)


def dribble():
    for i in range(50):
        time.sleep(0.2)
        yield chunk("w ")


t0 = time.time()
try:
    with mock.patch.object(local, "request", lambda *a, **k: local_resp(dribble)):
        local.stream_chat(body, "m", True, deadline=time.monotonic() + 1.0)
    check("the local stream respects the request deadline", False)
except local.LocalError as e:
    check("the local stream respects the request deadline", time.time() - t0 < 3, f"{time.time() - t0:.1f}s {e.kind}")

# a cold local reply is no longer silent: pieces reach on_delta through generate
reset()
config_mode = mock.patch.dict(os.environ, {"BRAIN_MODE": "local_first"})
spoken = []


def fake_local(messages, max_tokens, want_json):
    sink = None if want_json else getattr(brain._ctx, "sink", None)
    for piece in ("One. ", "Two."):
        if sink:
            sink(piece)
    return "One. Two.", 200


with config_mode, mock.patch.object(brain, "PROVIDERS", (("ollama", fake_local),)), mock.patch.object(brain, "_chain", lambda: [("ollama", fake_local)]):
    text, tier = brain.generate([{"role": "user", "content": "hi"}], 100, on_delta=spoken.append)
check("the local reply streams and is not repeated at the end", text == "One. Two." and "".join(spoken) == "One. Two.", str(spoken))
check("the stream sink is cleared afterwards", getattr(brain._ctx, "sink", None) is None)

# ---- 429 handling ----
reset()
r429 = Resp(status=429, headers={"retry-after": "7"}, body={"error": {"message": "slow down"}})
brain._note_retry("groq", r429, brain._error_message(r429))
check("Retry-After is used", brain.RETRY["groq"] == 7.0)
brain._mark_busy("groq")
check("the provider rests for that long and the stored wait is gone", 5 < brain._busy["groq"] - time.time() <= 7.5 and "groq" not in brain.RETRY)
r = Resp(status=429, body={"error": {"message": "Please try again in 1m20.5s."}})
brain._note_retry("openrouter", r, brain._error_message(r))
check("'try again in 5m20.5s' in the message is parsed even with no header", abs(brain.RETRY["openrouter"] - 80.5) < 0.01, str(brain.RETRY))
r = Resp(status=429, headers={"retry-after": "86400"})
brain._note_retry("groq", r)
check("a wait of a day is clamped", brain.RETRY["groq"] == brain.MAX_RETRY_WAIT)
brain._note_retry("groq", Resp(status=500))
check("a later non-429 error drops the stale wait", "groq" not in brain.RETRY)
brain.RETRY["groq"] = 99
brain._record("groq", True)
check("an answer clears any stored wait", "groq" not in brain.RETRY)
brain.RETRY["groq"] = 120
brain._mark_busy("strong", "groq")
check("the larger model uses (and clears) the wait Groq asked for", brain._busy["strong"] - time.time() > 100 and "groq" not in brain.RETRY)

# ---- budget codes and token accounting ----
reset()
check("every cloud provider has a per-minute default", all(brain.tpm(n) > 0 for n in ("groq", "openrouter", "hermes", "fakeco")) and brain.tpm("ollama") == 0)
brain._spent["groq"] = brain.deque([(time.time(), brain.tpm("groq") - 10)])
posts = []
with mock.patch.object(brain._http, "post", lambda *a, **k: posts.append(a) or Resp(body={"choices": [{"message": {"content": "x"}}]})):
    out = brain._groq([{"role": "user", "content": "hello there"}], use_json=False, max_tokens=300)
check("a direct Groq call (code, vision) is held to the minute's budget", out == (None, brain.NO_ROOM) and not posts, str(out))
check("the refusal shows in the failure causes", "out of tokens" in brain.why_down("groq"), brain.why_down("groq"))
chain = [("groq", lambda m, t, j: ("x", 200)), ("ollama", lambda m, t, j: ("fine", 200))]
with mock.patch.object(brain, "_chain", lambda: chain), mock.patch.object(brain, "log_usage", lambda *a: None):
    text, who = brain.route([{"role": "user", "content": "hi"}], 300, False)
check("a provider with no room is skipped for the next one", (text, who) == ("fine", "ollama"))
reset()
brain.begin_turn("hello")
brain._sent("groq", [{"role": "user", "content": "x" * 400}], 50)
first = brain.take_tokens()
brain._sent("groq", [{"role": "user", "content": "x" * 400}], 50, extra_tokens=300)
second = brain.take_tokens()
check("tool-schema tokens count toward the turn", second == first + 300, f"{first} {second}")
brain._sent("groq", [{"role": "user", "content": "x" * 400}], 50)
brain.begin_turn("next request")
check("a new request starts the token count from zero", brain.take_tokens() == 0)
seen = {}
t = threading.Thread(target=lambda: (brain._sent("groq", [{"role": "user", "content": "x" * 800}], 10), seen.update(n=brain.take_tokens())))
t.start()
t.join()
check("the counter is per thread, so background work never leaks into a turn", seen["n"] > 0 and brain.take_tokens() == 0)
brain.clear_deadline()

# traces get the tool overhead
traces.begin("hello")
brain._sent("groq", [{"role": "user", "content": "x" * 400}], 50, extra_tokens=150)
check("the trace gets the same tokens", traces._current.get("tokens", 0) >= 250)
traces.end()

# health across groq's models
reset()
brain._record("groq", True)
brain._record("groq-strong", False, 429)
level, text = brain.provider_state("groq")
check("a failing larger model never marks the fast model down, but is named", level == "ok" and "strong model" in text, text)
os.environ["HERMES"] = "on"
with mock.patch.object(brain.hermes_mod, "_BIN", sys.executable):
    check("Hermes shows in the status page once it is on", "hermes" in brain.provider_status())
os.environ.pop("HERMES")

# ---- numbers ----
os.environ["REQUEST_DEADLINE"] = "abc"
check("a malformed number gives the default", config.safe_int("REQUEST_DEADLINE", 45, 10, 300) == 45)
os.environ["REQUEST_DEADLINE"] = "9999"
check("a number is clamped to its range", config.safe_int("REQUEST_DEADLINE", 45, 10, 300) == 300)
os.environ["REQUEST_DEADLINE"] = "30.7"
check("a decimal is accepted", config.safe_int("REQUEST_DEADLINE", 45, 10, 300) == 30)
os.environ["GROQ_TPM"] = "x1"
check("the doctor can name a malformed setting", "GROQ_TPM" in config.bad_numbers())
os.environ.pop("GROQ_TPM")
os.environ.pop("REQUEST_DEADLINE")

# ---- threads ----
sessions = ThreadSession()
mine = sessions.session()
box = []
th = threading.Thread(target=lambda: box.append(sessions.session()))
th.start()
th.join()
check("each thread gets its own HTTP session", box[0] is not mine and sessions.session() is mine)
check("the brain and speech recognition use thread sessions", isinstance(brain._http, ThreadSession) and isinstance(sys.modules.get("jarvis.voice.stt") or __import__("jarvis.voice.stt", fromlist=["x"]).__dict__["_http"], ThreadSession))
sys.exit(1 if bad else 0)
