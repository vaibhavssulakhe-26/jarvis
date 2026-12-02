"""What the local model is actually sent. Every path that reaches it (plain chat, a tool plan with a long noisy history, a tool round, the cloud rescue
that falls back to it, an old Hindi history) must stay under a token limit, because a 1,100 token prompt on a laptop with 0.7 GB free timed out at 30 s.
The fake Ollama sees the real request body. No network. Run: python scripts/local_prompt_check.py"""
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-localprompt-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="local_first")
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.actions import events, tools  # noqa: E402
from jarvis.brain import agent, brain, local  # noqa: E402
from jarvis.memory import threads  # noqa: E402

CHAT_LIMIT = 300        # plain chat: the short persona, a nickname, the time and four short turns
PLAN_LIMIT = 600        # a tool plan: the same plus three one-line tools and the JSON instruction
HARD_LIMIT = brain.LOCAL_PROMPT_TOKENS

bad = []
sent = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:300] if detail and not ok else ""))
    if not ok:
        bad.append(name)


def fake_stream(body, model, warm, on_delta=None, deadline=None):
    sent.append(body["messages"])
    text = '{"say": "Done.", "calls": []}' if body.get("format") == "json" else "Fine, thanks."
    return text, {"warm": True, "first_token": 0.1, "prompt_eval_count": brain.estimate(body["messages"])}


def tokens(messages):
    return brain.estimate(messages)


# a thread the way a long evening leaves it: long earlier answers, failure lines, a Hindi turn
threads.attach()
events.emit("you", "tell me how a transformer works in detail please")
events.emit("jarvis", "A transformer is a neural network built on attention. " * 12)
events.emit("you", "show 40 millimeter cube with the hologram")
events.emit("jarvis", "The hologram viewer did not start: hand_mouse.py: error: unrecognized arguments: --holo.")
events.emit("you", "yo?")
events.emit("jarvis", "The local model timed out after 30 s with no first word, although the model was loaded, and advanced did not answer: Groq rejected the request.")
events.emit("you", "आप कैसे हैं")
events.emit("jarvis", "मैं ठीक हूँ, धन्यवाद। आप कैसे हैं?")
events.emit("you", "list my deadlines and then explain recursion")
events.emit("jarvis", "You have two deadlines this week. Recursion is when a function calls itself. " * 6)

patches = [mock.patch.object(brain, "_free_gb", lambda: 4.0), mock.patch.object(brain, "_loaded", lambda: ["m"]),
           mock.patch.object(brain, "_ensure_ollama", lambda: True), mock.patch.object(brain, "_ollama_model", lambda: "m"),
           mock.patch.object(brain, "_unload_others", lambda *a, **k: None), mock.patch.object(local, "stream_chat", fake_stream),
           mock.patch.object(brain, "_groq_tools", lambda *a, **k: (None, 0)), mock.patch.object(local, "preload", lambda *a, **k: True)]
for p in patches:
    p.start()

try:
    # 1. plain chat
    sent.clear()
    brain.begin_turn("how are you")
    plan = brain.chat("how are you")
    check("plain chat is answered", bool(plan) and bool(sent))
    check(f"plain chat prompt stays under {CHAT_LIMIT} tokens", sent and tokens(sent[-1]) <= CHAT_LIMIT, str(tokens(sent[-1])) if sent else "nothing sent")
    check("plain chat uses the short persona, not the agent text", sent and "voice assistant on the user's Linux laptop" not in sent[-1][0]["content"])
    brain.end_turn()

    # 2. a tool plan with six candidate tools and the noisy history: this is the path that sent about 1,100 tokens
    for phrase in ("close the hologram and then tell me the time", "what's on my screen and how's your day", "set a reminder to call mom at 5"):
        sent.clear()
        names = agent.pick(phrase) or list(tools.TOOLS)[:6]
        brain.begin_turn(phrase)
        agent.turn(phrase, names[:6])
        check(f"a tool plan for {phrase!r} is sent to the local model", bool(sent))
        worst = max((tokens(m) for m in sent), default=0)
        check(f"and stays under {PLAN_LIMIT} tokens", worst <= PLAN_LIMIT, str(worst))
        first = sent[0] if sent else [{"content": ""}]
        check("it names at most three tools", first[0]["content"].count("\n- ") <= brain.LOCAL_PLAN_TOOLS, str(first[0]["content"].count("\n- ")))
        check("it carries no failure line from the history", all("timed out" not in m["content"] for m in first))
        check("it holds at most four old messages", len(first) - 2 <= brain.LOCAL_PLAN_TURNS, str(len(first)))
        brain.end_turn()

    # 3. the old agent prompt, to show the check can see the problem it guards against
    full = brain._flatten([{"role": "system", "content": agent.system_text(list(tools.TOOLS)[:6], "x")}] + agent.history("x") + [{"role": "user", "content": "x"}],
                          [agent.spec(n) for n in list(tools.TOOLS)[:6]])
    check("the unshortened agent prompt is over the limit (so this check can fail)", tokens(full) > PLAN_LIMIT, str(tokens(full)))

    # 4. whatever reaches the local model, its system text and history together stay under the hard limit
    big = [{"role": "system", "content": "You are Jarvis, a voice assistant. " + "rule " * 900}] + \
          [{"role": "user" if i % 2 == 0 else "assistant", "content": "old message " * 60} for i in range(10)] + [{"role": "user", "content": "the question"}]
    capped = brain.cap_prompt(big)
    check(f"cap_prompt keeps system text and history under {HARD_LIMIT} tokens", tokens(capped[:-1]) <= HARD_LIMIT + 5, str(tokens(capped[:-1])))
    check("cap_prompt never cuts the last message", capped[-1]["content"] == "the question")
    check("cap_prompt drops the oldest history first", len(capped) < len(big) and capped[0]["role"] == "system")
    long_task = [{"role": "system", "content": "Summarise."}, {"role": "user", "content": "word " * 4000}]
    check("a long document to summarise is not cut", brain.cap_prompt(long_task)[-1]["content"] == long_task[-1]["content"])
    sent.clear()
    brain.begin_turn("summarise")
    brain.route(big, 100, want_json=False, local=True)
    check("anything sent through route() is capped before it leaves", sent and tokens(sent[-1][:-1]) <= HARD_LIMIT + 5, str(tokens(sent[-1][:-1])) if sent else "nothing sent")
    brain.end_turn()

    # 5. an old Hindi history does not pull an English chat back, and costs nothing
    sent.clear()
    brain.begin_turn("how are you")
    brain.chat("how are you")
    check("another script in the history is dropped for the local model", sent and all("आप" not in m["content"] for m in sent[-1]))
    brain.end_turn()

    # 6. the model-facing history never holds a reply that reports a fault
    ctx = threads.context(6, per_message=400)
    check("failure lines are not part of the history the model sees", all("timed out" not in m["content"] for m in ctx), str([m["content"][:40] for m in ctx]))
finally:
    for p in patches:
        p.stop()

print("failures:", len(bad))
sys.stdout.flush()
os._exit(1 if bad else 0)        # skip interpreter teardown: native libraries imported by the tool registry have crashed there
