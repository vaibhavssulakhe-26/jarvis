"""Five brain fixes with fake providers and a fake Ollama: a local model that does not fit free memory is swapped, the warm first-word wait is 30 s and
never cuts a model that is still sending, a failed local model makes one automatic advanced call (or names its exact cause), per-provider daily caps and
shorter history, and the OpenRouter models are a list. No network. Run: python scripts/brain_limits_check.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest import mock

tmp = tempfile.mkdtemp(prefix="jarvis-limits-")
os.environ["JARVIS_DATA"] = tmp
os.environ["XDG_RUNTIME_DIR"] = tmp
os.environ["GROQ_API_KEY"] = "gsk-fake"
os.environ["OPENROUTER_API_KEY"] = "or-fake"
for name in ("BRAIN", "BRAIN_MODE", "OLLAMA_MODEL", "OLLAMA_FIRST_WARM", "GROQ_DAILY_TOKENS", "GROQ_DAILY_CALLS", "OPENROUTER_DAILY_TOKENS",
             "OPENROUTER_DAILY_CALLS", "OLLAMA_URL", "OLLAMA_HOST", "HTTP_PROXY", "http_proxy"):
    os.environ.pop(name, None)
os.environ["ADVANCED_DAILY"] = "40"
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "scripts" / "fakes"))

import fake_ollama  # noqa: E402

from jarvis.actions import events, stats  # noqa: E402
from jarvis.brain import advanced, agent, brain, local, registry  # noqa: E402
from jarvis.core import config, main  # noqa: E402
from jarvis.memory import threads  # noqa: E402
from jarvis.voice import voice  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:240] if detail and not ok else ""))
    if not ok:
        bad.append(name)


settings = Path(tmp) / "settings.json"
usage = Path(tmp) / "usage.json"
today = datetime.now().strftime("%Y-%m-%d")
lines = []
events.listeners.append(lambda k, v: lines.append(v) if k == "sys" else None)
spoken = []


def write_usage(**rows):
    usage.write_text(json.dumps({today: rows}), encoding="utf-8")


def fresh():
    brain._busy.clear()
    brain._offline_until[0] = 0.0
    brain._outage.update(said=False, no_brain=False)
    brain.FAILED.clear()
    brain.HEALTH.clear()
    brain._cap_said.clear()
    main.PENDING.clear()
    del spoken[:], lines[:]
    brain.begin_turn("")


with mock.patch.object(voice, "say", lambda text, *a, **k: spoken.append(text)):
    # ---- 1. a chosen local model that does not fit free memory ----
    brain.note_models([{"name": "llama3.2:3b", "size": 2_000_000_000, "details": {"parameter_size": "3.2B"}},
                       {"name": "llama3.2:1b", "size": 1_300_000_000, "details": {"parameter_size": "1.2B"}}])
    registry.select_model("ollama", "llama3.2:3b")
    names = ["llama3.2:1b", "llama3.2:3b"]
    check("a chosen model that needs more than the free memory is swapped for the largest that fits", brain.pick_ollama_model(names, 2.0) == "llama3.2:1b")
    check("the swap leaves a note that names both models", "llama3.2:3b" in brain.fit_note() and "llama3.2:1b" in brain.fit_note() and "2.0 GB" in brain.fit_note(), brain.fit_note())
    check("the chosen model is kept when it fits", brain.pick_ollama_model(names, 8.0) == "llama3.2:3b" and brain.fit_note() == "")
    check("a chosen model already in memory is kept", brain.pick_ollama_model(names, 0.8, loaded=("llama3.2:3b",)) == "llama3.2:3b")
    check("when nothing fits the smallest is used", brain.pick_ollama_model(names, 0.4) == "llama3.2:1b")

    fresh()
    tags = mock.Mock(status_code=200)
    tags.json.return_value = {"models": [{"name": "llama3.2:3b", "size": 2_000_000_000, "details": {"parameter_size": "3.2B"}},
                                         {"name": "llama3.2:1b", "size": 1_300_000_000, "details": {"parameter_size": "1.2B"}}]}
    with mock.patch.object(local, "request", lambda *a, **k: tags), mock.patch.object(brain, "_loaded", lambda: {}), mock.patch.object(brain, "_free_gb", lambda: 1.9):
        brain._ollama_name["t"] = 0
        first = brain._ollama_model()
        brain._ollama_name["t"] = 0
        brain._ollama_model()
        card = registry.describe("ollama")
    said = [x for x in lines if "needs about" in str(x)]
    check("the swap is announced once in Activity", first == "llama3.2:1b" and len(said) == 1, (first, said))
    check("the Models page card carries the same note", "needs about" in card["note"], card["note"])
    brain._ollama_name["t"] = 0

    # ---- 2. the warm first-word wait ----
    out = subprocess.run([sys.executable, "-c", "from jarvis.brain import local; print(local.FIRST_WARM)"], cwd=root, capture_output=True, text=True,
                         env={k: v for k, v in os.environ.items() if k != "OLLAMA_FIRST_WARM"} | {"PYTHONPATH": str(root)})
    check("the warm first-word wait defaults to 30 seconds", out.stdout.strip() == "30", out.stdout + out.stderr[-200:])
    out = subprocess.run([sys.executable, "-c", "from jarvis.brain import local; print(local.FIRST_WARM)"], cwd=root, capture_output=True, text=True,
                         env=dict(os.environ) | {"OLLAMA_FIRST_WARM": "45", "PYTHONPATH": str(root)})
    check("OLLAMA_FIRST_WARM changes it", out.stdout.strip() == "45", out.stdout)
    body = {"model": "m", "messages": [], "stream": True}
    srv = fake_ollama.start(models=["m"], loaded=["m"], reply=["a ", "b ", "c ", "d"], first_delay=0.4, gap=0.6)
    local._use["url"] = srv.url
    with mock.patch.object(local, "FIRST_WARM", 1), mock.patch.object(local, "GAP_SECONDS", 2):
        t0 = time.time()
        try:
            text, _ = local.stream_chat(body, "m", True)
        except local.LocalError as e:
            text = f"error {e.kind}"
        took = time.time() - t0
    check("a warm model that keeps sending is not cut off after the first-word wait", text == "a b c d" and took > 1.0, (text, took))
    srv.stop()
    srv = fake_ollama.start(models=["m"], loaded=["m"], first_delay=3)
    local._use["url"] = srv.url
    with mock.patch.object(local, "FIRST_WARM", 1), mock.patch.object(local, "GAP_SECONDS", 2):
        try:
            local.stream_chat(body, "m", True)
            kind = "no error"
        except local.LocalError as e:
            kind = e.kind
    check("a warm model with no first word is still cut at the limit", kind == "timeout", kind)
    srv.stop()
    local._use["url"] = None

    # ---- 3. a failed local model makes one automatic advanced call ----
    sent = {"groq": [], "openrouter": [], "ollama": []}

    def fake_ollama_fail(messages, max_tokens, want_json):
        sent["ollama"].append(1)
        brain._record("ollama", False, -1, "refused the connection at http://127.0.0.1:11434")
        return None, -1

    def fake_groq(messages, max_tokens, want_json):
        sent["groq"].append(messages)
        brain._record("groq", True)
        return "cloud answer", 200

    def fake_openrouter(messages, max_tokens, want_json, models=None):
        sent["openrouter"].append(messages)
        return None, 0

    chain = (("groq", fake_groq), ("openrouter", fake_openrouter), ("ollama", fake_ollama_fail))
    tiers = []
    events.listeners.append(lambda k, v: tiers.append(v) if k == "tier" else None)
    msgs = [{"role": "system", "content": "persona"}, {"role": "user", "content": "tell me about the moon"}]
    with mock.patch.object(brain, "PROVIDERS", chain), mock.patch.object(brain, "_ensure_ollama", lambda: True):
        fresh()
        write_usage()
        text, tier = brain.generate(msgs, 100)
        check("a failed local model gets one cloud answer with the advanced tier", text == "cloud answer" and tier == "advanced" and len(sent["groq"]) == 1 and "advanced" in tiers, (text, tier))
        check("it is counted as an advanced call", advanced.used() == 1, advanced.used())
        check("one sentence says why", len(spoken) == 1 and "local model" in spoken[0] and "refused the connection" in spoken[0] and "advanced" in spoken[0], spoken)
        fresh()
        sent["groq"].clear()
        write_usage(advanced={"calls": 40, "tokens": 4000})
        text, tier = brain.generate(msgs, 100)
        check("with advanced used up the exact local cause is said and the cloud is not called",
              text is None and not sent["groq"] and len(spoken) == 1 and "refused the connection" in spoken[0] and "used up" in spoken[0], (text, spoken))
        check("no second no-brain line follows", brain.outage_line() == "")
        fresh()
        write_usage(advanced={"calls": 35, "tokens": 3500})
        text, tier = brain.generate(msgs, 100)
        check("with only a few advanced calls left nothing is spent without a yes", text is None and not sent["groq"] and "nearly used up" in " ".join(spoken), spoken)
        fresh()
        write_usage()
        sent["groq"].clear()
        text, name = brain.route(msgs, 100, False, local=True)
        check("a request marked local never goes to the cloud", text is None and not sent["groq"])
        fresh()
        text, name = brain.route([{"role": "user", "content": "No brain answered: the local model is down."}], 100, False)
        check("noise is never sent out", text is None and not sent["groq"])
        fresh()
        os.environ.pop("GROQ_API_KEY"), os.environ.pop("OPENROUTER_API_KEY")
        text, tier = brain.generate(msgs, 100)
        check("with no cloud key the local cause is named", text is None and spoken and "refused the connection" in spoken[0] and "no cloud key" in spoken[0], spoken)
        os.environ["GROQ_API_KEY"], os.environ["OPENROUTER_API_KEY"] = "gsk-fake", "or-fake"

    # ---- 4. daily caps, history, reasoning effort ----
    fresh()
    os.environ["GROQ_DAILY_TOKENS"] = "1000"
    write_usage(groq={"calls": 3, "tokens": 700}, **{"groq-strong": {"calls": 1, "tokens": 150}})
    check("the large Groq model counts toward Groq's cap", advanced.spent("groq")["tokens"] == 850 and int(advanced.percent("groq")) == 85)
    text = stats.build()[1]
    check("Stats shows today's usage per provider with its cap and a warning from 80 percent", "daily cap 1000 tokens: 85% used" in text and "WARNING" in text, text)
    brain.log_usage("groq", [{"role": "user", "content": "hi"}], "ok")
    brain.log_usage("groq", [{"role": "user", "content": "hi"}], "ok")
    warn = [x for x in lines if "percent of its daily cap" in str(x)]
    check("the 80 percent warning is said once", len(warn) == 1, lines)
    write_usage(groq={"calls": 3, "tokens": 1000})
    check("a provider at its cap is not available", advanced.capped("groq") and not brain._room("groq", 10))
    posts = []
    with mock.patch.object(brain._http, "post", lambda *a, **k: posts.append(k.get("json")) or mock.Mock(status_code=500)):
        direct = brain._groq([{"role": "user", "content": "hi"}])
        streamed = brain._groq_stream([{"role": "user", "content": "hi"}], "openai/gpt-oss-20b", 50, lambda t: None)
        tools_out = brain._groq_tools([{"role": "user", "content": "hi"}], [], 50)
    check("no Groq request is made past the cap, by any path", not posts and direct == (None, 0) and streamed == (None, 0) and tools_out == (None, 0), posts)
    sent["groq"].clear()
    with mock.patch.object(brain, "PROVIDERS", chain), mock.patch.object(brain, "_ensure_ollama", lambda: True), mock.patch.object(brain, "begin_turn", brain.begin_turn):
        text, name = brain._route_chain(msgs, 100, False, cloud_only=True)
    check("the chain skips a capped provider", not sent["groq"])
    check("the cap is named as the reason", "daily cap" in brain.why_down("groq"), brain.why_down("groq"))
    os.environ.pop("GROQ_DAILY_TOKENS")
    os.environ["OPENROUTER_DAILY_CALLS"] = "10"
    write_usage(openrouter={"calls": 8, "tokens": 100})
    check("OpenRouter has caps too", int(advanced.percent("openrouter")) == 80 and "WARNING" in stats.cap_text("openrouter"))
    os.environ.pop("OPENROUTER_DAILY_CALLS")
    check("with no cap set nothing is limited", not advanced.capped("groq") and stats.cap_text("groq") == "")

    seen = {}
    with mock.patch.object(threads, "active", lambda: True), mock.patch.object(threads, "context", lambda turns, per_message=700, skip_last=None: seen.update(turns=turns, chars=per_message) or []):
        brain.chat_request("tell me a joke")
        chat_seen = dict(seen)
        agent.history("open the browser")
        agent_seen = dict(seen)
    check("chat sends at most 4 turns, each cut to 400 characters", chat_seen == {"turns": 4, "chars": 400}, chat_seen)
    check("the agent sends at most 6 turns, each cut to 400 characters", agent_seen == {"turns": 6, "chars": 400}, agent_seen)
    big = "x" * 5000
    rounds = [{"role": "system", "content": "s"}] + [{"role": r, "content": f"old {i}"} for i, r in enumerate(["user", "assistant"] * 3)] + \
             [{"role": "user", "content": "now"}, {"role": "assistant", "content": None, "tool_calls": []}, {"role": "tool", "content": big, "tool_call_id": "c0"}]
    agent.trim_round(rounds)
    check("between tool rounds old history is cut to two messages and tool results are shortened",
          [m["content"] for m in rounds[1:3]] == ["old 4", "old 5"] and rounds[3]["content"] == "now" and len(rounds[-1]["content"]) == agent.TOOL_RESULT_CHARS, [m.get("content") for m in rounds][:5])

    bodies = []

    def fake_post(*a, **k):
        bodies.append(k.get("json"))
        r = mock.Mock(status_code=200, headers={})
        r.json.return_value = {"choices": [{"message": {"content": "hi", "tool_calls": []}}]}
        return r

    with mock.patch.object(brain._http, "post", fake_post):
        write_usage()
        brain._groq([{"role": "user", "content": "hi"}], use_json=False, model="openai/gpt-oss-20b")
        brain._groq_tools([{"role": "user", "content": "hi"}], [], 50) if False else None
    with mock.patch.object(brain._http, "post", fake_post), mock.patch.object(brain, "groq_model", lambda: "openai/gpt-oss-20b"):
        brain._groq_tools([{"role": "user", "content": "hi"}], [{"function": {"name": "x"}}], 50)
    check("plain chat and tool planning on gpt-oss-20b use low reasoning effort", len(bodies) == 2 and all(b.get("reasoning_effort") == "low" for b in bodies), bodies)

    # ---- 5. OpenRouter models are a list ----
    settings.write_text(json.dumps({"models": {"groq": "openai/gpt-oss-20b", "openrouter": "google/gemma-4-26b-a4b-it:free, nvidia/nemotron-3.5-lightning:free"}}), encoding="utf-8")
    check("the old string is migrated", config.migrate_models() is True)
    saved = json.loads(settings.read_text(encoding="utf-8"))["models"]
    check("settings.json now holds a list, other providers are untouched", saved["openrouter"] == ["google/gemma-4-26b-a4b-it:free", "nvidia/nemotron-3.5-lightning:free"] and saved["groq"] == "openai/gpt-oss-20b", saved)
    check("the migration runs only once", config.migrate_models() is False)
    check("the brain uses the list, no name has a comma or a space", brain.openrouter_models()[:2] == saved["openrouter"] and not any("," in m or " " in m for m in brain.openrouter_models()), brain.openrouter_models())
    asked = []

    def or_post(url, headers=None, json=None, timeout=None):
        asked.append(json["model"])
        ok = "," not in json["model"] and " " not in json["model"]
        r = mock.Mock(status_code=200 if ok else 404, headers={})
        r.json.return_value = {"choices": [{"message": {"content": "answer"}}]}
        return r

    with mock.patch.object(brain._http, "post", or_post):
        text, code = brain._try_openrouter([{"role": "user", "content": "hi"}], 50, False)
    check("the first OpenRouter request names a real model", text == "answer" and asked == ["google/gemma-4-26b-a4b-it:free"], asked)
    registry.select_model("openrouter", "a/x:free,  b/y:free\nc/z")
    saved = json.loads(settings.read_text(encoding="utf-8"))["models"]["openrouter"]
    check("the Models page saves what is typed as a list", saved == ["a/x:free", "b/y:free", "c/z"], saved)
    check("and shows it back as one line", registry.selected_model("openrouter") == "a/x:free, b/y:free, c/z" and registry.describe("openrouter")["model"] == "a/x:free, b/y:free, c/z")
    registry.select_model("openrouter", "")
    check("clearing it returns to the .env list", "openrouter" not in json.loads(settings.read_text(encoding="utf-8"))["models"] and brain.openrouter_models() == brain.OPENROUTER_MODELS)

print("failures:", len(bad))
sys.exit(1 if bad else 0)
