"""Checks the Hermes CLI fallback with a fake command: off by default, timeout (the whole process group dies), non-zero exit, JSON extraction,
a bounded and redacted prompt, provider order, token and usage accounting, and an answer through the provider chain.
Run: python scripts/hermes_check.py"""
import json
import os
import stat
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-hermes-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="hybrid")
for k in ("HERMES", "HERMES_TIMEOUT", "HERMES_MAX_CHARS", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ.pop(k, None)
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from jarvis import traces  # noqa: E402
from jarvis.brain import advanced, brain, hermes  # noqa: E402
from jarvis.core import config  # noqa: E402,F401

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


def fake(body):
    path = tmp / "hermes"
    path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    hermes._BIN = str(path)


MSGS = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "mail me at someone@example.com about the plan"}]
GOOD = "import sys\nopen(%r, 'w').write(sys.argv[3])\nprint('\\u2624 Hermes')\nprint('```json')\nprint('{\"action\": \"chat\", \"say\": \"hi\"}')\nprint('```')\n"

check("off by default", not hermes.enabled())
fake(GOOD % str(tmp / "argv.txt"))
check("off means no call and a quiet code, not a failure", brain._try_hermes(MSGS, 100, True) == (None, 0) and hermes.ask(MSGS) is None)
os.environ["HERMES"] = "on"
check("on when HERMES is on", hermes.enabled())
hermes._BIN = str(tmp / "missing")
check("a missing command is quiet too", brain._try_hermes(MSGS, 100, True) == (None, 0))

# JSON extraction, bounded and redacted prompt, accounting
fake(GOOD % str(tmp / "argv.txt"))
traces.begin("hello")
text, code = brain._try_hermes(MSGS, 100, True)
check("JSON is extracted from the fenced reply", code == 200 and json.loads(text) == {"action": "chat", "say": "hi"}, str((text, code)))
sent = (tmp / "argv.txt").read_text(encoding="utf-8")
check("the address is masked before it leaves the process", "someone@example.com" not in sent and "[email]" in sent)
check("the call is counted in the trace tokens", traces._current.get("tokens", 0) > 0)
traces.end()
long = [{"role": "user", "content": "x" * 20000 + " END"}]
os.environ["HERMES_MAX_CHARS"] = "1000"
b = hermes.bound(long)
check("a long prompt is cut to the limit and keeps the newest text", sum(len(m["content"]) for m in b) <= 1000 and b[0]["content"].endswith("END"))
os.environ["HERMES_MAX_CHARS"] = "junk"
check("a malformed limit falls back to the default", sum(len(m["content"]) for m in hermes.bound(long)) <= hermes.DEFAULT_CHARS)

# timeout kills the whole process group
(tmp / "child.pid").unlink(missing_ok=True)
fake("import os, subprocess, time\nc = subprocess.Popen(['sleep', '60'])\nopen(%r, 'w').write(str(c.pid))\ntime.sleep(60)\n" % str(tmp / "child.pid"))
os.environ["HERMES_TIMEOUT"] = "2"
t0 = time.time()
res = hermes.ask(MSGS)
took = time.time() - t0
check("a stuck command is cut at the timeout", res is None and 1.5 < took < 6, f"{took:.1f}s")
time.sleep(0.3)
pid = int((tmp / "child.pid").read_text())
try:
    os.kill(pid, 0)
    alive = True
except ProcessLookupError:
    alive = False
check("the child it started is killed with it", not alive)
os.environ["HERMES_TIMEOUT"] = "0"
check("the timeout floor is two seconds", hermes._timeout() == 2.0)
os.environ["HERMES_TIMEOUT"] = "abc"
check("a malformed timeout falls back to the default", hermes._timeout() == float(hermes.DEFAULT_TIMEOUT))
check("a spent deadline skips the call", hermes._timeout(time.monotonic() - 1) <= 0 and hermes.ask(MSGS, deadline=time.monotonic() - 1) is None)
check("a deadline shortens the wait", hermes._timeout(time.monotonic() + 3) <= 3)
os.environ["HERMES_TIMEOUT"] = "5"

# non-zero exit
fake("import sys\nprint('partial')\nsys.exit(3)\n")
check("a non-zero exit is a failure", brain._try_hermes(MSGS, 100, False) == (None, -1))
check("and the reason is kept for the status page", brain.HEALTH["hermes"]["ok"] is False and "Hermes" in brain.HEALTH["hermes"]["why"])

# tables
check("hermes has a TPM entry and a cap name", brain.TPM.get("hermes", 0) > 0 and "hermes" in advanced.CAP_NAMES)
os.environ["HERMES_DAILY_CALLS"] = "1"
check("a daily cap applies to Hermes", advanced.cap("hermes", "calls") == 1)
os.environ.pop("HERMES_DAILY_CALLS")
check("order is groq, openrouter, hermes, local model", [n for n, _ in brain._chain()] == ["groq", "openrouter", "hermes", "ollama"], str([n for n, _ in brain._chain()]))

# through the chain: the cloud brains fail, Hermes answers, usage is counted
fake(GOOD % str(tmp / "argv.txt"))
brain._busy.clear()
chain = [("groq", lambda m, t, j: (None, -1)), ("openrouter", lambda m, t, j: (None, -1)), ("hermes", brain._try_hermes), ("ollama", lambda m, t, j: ("never", 200))]
with mock.patch.object(brain, "_chain", lambda: chain):
    text, who = brain.route(MSGS, 100, True)
check("Hermes answers when the cloud brains fail", who == "hermes" and json.loads(text)["say"] == "hi", str((text, who)))
check("the answer is counted in usage", advanced.today("hermes")["calls"] == 1)
check("health says the last call worked", brain.HEALTH["hermes"]["ok"] is True)
del os.environ["HERMES"]
check("switched off it says so", "switched off" in brain._unusable("hermes", time.time()))
sys.exit(1 if bad else 0)
