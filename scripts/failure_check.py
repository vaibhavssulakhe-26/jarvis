"""When every brain fails in one turn: the failure is shown once, spoken once and briefly (no provider error text read aloud), and ends with a next step.
Also: "switch to hermes" says Hermes is an optional fallback provider and how to turn it on, and opens no app. Fakes only, nothing is spoken for real.
Run: python scripts/failure_check.py"""
import os
import queue
import sys
import tempfile
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-failure-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="local_first",
                  GROQ_API_KEY="gsk_failure_check_value_123456", OPENROUTER_API_KEY="sk-or-failure-check-value-123456")
os.environ.pop("HERMES", None)
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.actions import events, tools  # noqa: E402
from jarvis.brain import brain, hermes, local  # noqa: E402
from jarvis.core import main  # noqa: E402
from jarvis.memory import threads  # noqa: E402
from jarvis.voice import voice  # noqa: E402

bad = []
seen = []
spoken = queue.Queue()


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:400] if detail and not ok else ""))
    if not ok:
        bad.append(name)


events.listeners.append(lambda kind, text: seen.append((kind, text)) if kind in ("jarvis", "stream", "stream_end") else None)
threads.attach()


def local_timeout(messages, max_tokens, want_json):
    return None, brain._fail_local(local.LocalError("timeout", "timed out after 30 s with no first word, although the model was loaded", model="m"))


def groq_400(messages, max_tokens, want_json):
    brain._record("groq", False, 400, "rejected the request (HTTP 400): 'messages.3.content' : value must be a non-empty string")
    return None, 400


def router_429(messages, max_tokens, want_json, models=None):
    brain._record("openrouter", False, 429)
    return None, 429


def run(text):
    seen.clear()
    while not spoken.empty():
        spoken.get()
    brain._busy.clear()
    brain._outage.update(said=False, no_brain=False)
    brain._busy["openrouter"] = 0
    main.handle(text)
    lines = [t for k, t in seen if k == "jarvis"]
    said = []
    while not spoken.empty():
        said.append(str(spoken.get()[1]))
    return lines, said


class FakeVoices:
    @staticmethod
    def current_path():
        return Path("fake.onnx")

    @staticmethod
    def for_language(code):
        return Path("fake.onnx")

    def __getattr__(self, name):
        return getattr(voice_voices, name)


voice_voices = voice.voices
patches = [mock.patch.object(brain, "PROVIDERS", (("groq", groq_400), ("openrouter", router_429), ("ollama", local_timeout))),
           mock.patch.object(brain, "_try_ollama", local_timeout), mock.patch.object(brain, "_groq", lambda *a, **k: (groq_400(0, 0, 0))),
           mock.patch.object(brain, "_groq_stream", lambda *a, **k: groq_400(0, 0, 0)), mock.patch.object(brain, "_groq_tools", lambda *a, **k: groq_400(0, 0, 0)),
           mock.patch.object(brain, "_try_openrouter", router_429), mock.patch.object(voice, "_queue", spoken),
           mock.patch.object(voice, "voices", FakeVoices()), mock.patch.object(voice.state, "get", lambda key, default=None: False if key == "muted" else default),
           mock.patch.object(hermes, "enabled", lambda: False)]
for p in patches:
    p.start()

try:
    for phrase in ("how are you doing today", "what's on my screen and how's your day"):
        lines, said = run(phrase)
        label = repr(phrase)
        check(f"{label}: the failure appears once in the conversation", len(lines) == 1, str(lines))
        check(f"{label}: and once in the saved thread", [m["text"] for m in threads.current()["messages"]].count(lines[0] if lines else "?") <= 1 and len(lines) == 1)
        check(f"{label}: the screen carries the whole cause", bool(lines) and "timed out" in lines[0] and "HTTP 400" in lines[0], str(lines))
        check(f"{label}: it ends with a next step", bool(lines) and "Close a few apps and try again in a minute." in lines[0], str(lines))
        check(f"{label}: one spoken line", len(said) == 1, str(said))
        check(f"{label}: the spoken line is short", bool(said) and len(said[0]) < 140, str(said))
        check(f"{label}: no error text or numbers are read aloud", bool(said) and not any(w in said[0] for w in ("HTTP", "400", "messages.", "non-empty", "30 s", "429")), str(said))
        check(f"{label}: the spoken line gives the next step", bool(said) and "Close a few apps" in said[0] and "try again" in said[0], str(said))
        check(f"{label}: it says what failed", bool(said) and "local model" in said[0].lower(), str(said))

    # Hermes is a provider, not an app
    opened = []
    with mock.patch.dict(tools.TOOLS["switch_app"], {"fn": lambda args: opened.append(args) or "opened"}):
        for phrase in ("switch to hermes", "use hermes", "turn on hermes"):
            lines, said = run(phrase)
            check(f"{phrase!r} explains what Hermes is", len(lines) == 1 and "installed agent" in lines[0] and "fallback" in lines[0], str(lines))
            check(f"{phrase!r} says how to turn it on", bool(lines) and "HERMES=on" in lines[0] and ".env" in lines[0], str(lines))
            check(f"{phrase!r} does not look for an app", not opened and bool(lines) and "could not find an app" not in lines[0], str(opened))
    with mock.patch.object(hermes, "enabled", lambda: True), mock.patch.object(hermes, "available", lambda: True):
        lines, _ = run("switch to hermes")
        check("with Hermes on, it says when it answers", len(lines) == 1 and "HERMES=on) is also on" in lines[0] and "put HERMES=on" not in lines[0], str(lines))
finally:
    for p in patches:
        p.stop()

print("failures:", len(bad))
sys.stdout.flush()
os._exit(1 if bad else 0)        # skip interpreter teardown: native libraries imported by the tool registry have crashed there
