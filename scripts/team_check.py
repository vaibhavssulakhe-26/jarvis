"""Checks the multi-agent team (jarvis/brain/team.py) with fake CLI engines: dry-run makes no calls,
a REWORK verdict loops back to the builder and ends APPROVE, prompts are redacted, a failing engine
falls through to the next in the chain, the call budget pauses the task, and the team_task tool is
registered, ranked for team words, and gated by TEAM.

Run: python scripts/team_check.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="jarvis-team-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="hybrid")
for k in ("TEAM", "TEAM_TIMEOUT", "TEAM_MAX_CALLS", "TEAM_MAX_CHARS", "TEAM_LOCAL_MODEL", "TEAM_OUTBOX",
          "TEAM_RESEARCHER_ENGINES", "TEAM_PLANNER_ENGINES", "TEAM_BUILDER_ENGINES", "TEAM_REVIEWER_ENGINES",
          "HERMES", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ.pop(k, None)
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from jarvis.brain import guard, team  # noqa: E402

# the engine chain depends on free RAM (guard.low_memory); a busy laptop must not change what this check expects
guard.free_mb = lambda: 8000

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


state = {"prompts": [], "reviewer_calls": 0, "approve_first": False}


def fake(prompt, timeout, cwd):
    state["prompts"].append(prompt)
    if "REVIEWER. You never edit" in prompt:
        state["reviewer_calls"] += 1
        if state["approve_first"] or state["reviewer_calls"] > 1:
            return '{"verdict": "APPROVE", "notes": [], "question": ""}'
        return '{"verdict": "REWORK", "notes": ["hook is weak"], "question": ""}'
    if "RESEARCHER" in prompt:
        return "findings: students focus better in short bursts (source: example study)."
    if "PLANNER" in prompt:
        return "plan: hook, three scenes, closing line."
    if "BUILDER" in prompt:
        return "built deliverable content, version as planned."
    return None


def failing(prompt, timeout, cwd):
    state["prompts"].append(prompt)
    return None


for name in list(team.ENGINES):
    team.ENGINES[name] = fake

# dry-run: packet and plan written, no agent called
os.environ["TEAM"] = "on"
dry = team.run_task("make a video about focus tips", "video", dry_run=True)
check("dry-run writes a packet and calls no agent", dry["status"] == "dry_run" and not state["prompts"]
      and (tmp / "data" / "team" / dry["task_id"] / "packet.json").exists())
check("dry-run plans all four roles", [p["role"] for p in dry["planned"]] == ["researcher", "planner", "builder", "reviewer"])

# full run: REWORK once, then APPROVE; the goal carries an email that must be redacted
state["prompts"].clear()
res = team.run_task("make a video about focus tips, email me at someone@example.com", "video")
folder = Path(res["folder"])
check("rework loop ends done", res["status"] == "done" and res.get("verdict") == "APPROVE", str(res))
builder_prompts = [p for p in state["prompts"] if "BUILDER. Produce" in p]
check("builder ran twice (initial + rework)", len(builder_prompts) == 2, str(len(builder_prompts)))
check("reviewer ran twice", state["reviewer_calls"] == 2, str(state["reviewer_calls"]))
check("rework notes reached the builder", any("hook is weak" in p for p in builder_prompts))
check("email redacted from every prompt", all("someone@example.com" not in p for p in state["prompts"]))
packet = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
outbox = Path(res["outbox"])
check("video classified for owner review, never auto-approved",
      packet["status"] == "done" and "REVIEW_BEFORE_POSTING" in packet["classification"])
check("outbox holds the outputs and summary", (outbox / "builder.md").exists() and (outbox / "summary.md").exists())
lessons = (tmp / "data" / "team" / "lessons.jsonl").read_text(encoding="utf-8")
check("rework wrote a lesson", "REWORK" in lessons)

# fallback: every cloud engine fails, the local ollama engine carries the task
for name in list(team.ENGINES):
    team.ENGINES[name] = fake if name == "ollama" else failing
state["approve_first"] = True
os.environ["TEAM_MAX_CALLS"] = "30"  # five engines failing first burns calls; raise the cap for this run
res2 = team.run_task("research monsoon travel safety", "research")
check("fallback chain reaches the local engine", res2["status"] == "done", str(res2))
usage = json.loads((tmp / "data" / "team" / "usage.json").read_text(encoding="utf-8"))
check("usage counted per engine", usage.get("ollama", {}).get("calls", 0) >= 4 and usage.get("hermes", {}).get("failures", 0) >= 1)
os.environ.pop("TEAM_MAX_CALLS", None)

# budget: TEAM_MAX_CALLS=1 pauses at the planner instead of overrunning
for name in list(team.ENGINES):
    team.ENGINES[name] = fake
os.environ["TEAM_MAX_CALLS"] = "1"
res3 = team.run_task("make a video about revision habits", "video")
check("call budget pauses the task for the user", res3["status"] == "needs_user", str(res3))
os.environ.pop("TEAM_MAX_CALLS", None)

# the voice/text tool: registered, ranked for team words, gated by TEAM
from jarvis.actions import tools  # noqa: E402
check("team_task registered with triggers", "team_task" in tools.TOOLS and "team_task" in tools.TRIGGERS)
check("team words rank team_task", "team_task" in tools.pick_tools("use the agent team to make a video about trees"))
os.environ["TEAM"] = "off"
off = tools.TOOLS["team_task"]["fn"]({"goal": "make a video about trees", "kind": "video"})
check("tool stays off until TEAM=on", "off" in off, off)

# a long prompt keeps its start (the role instructions) and its newest text; only the middle goes
os.environ["TEAM_MAX_CHARS"] = "1000"
long_prompt = "ROLE-START " + "m" * 5000 + " NEWEST-END"
bounded = team._bound(long_prompt)
check("_bound keeps the start and the end of a long prompt", bounded.startswith("ROLE-START") and bounded.endswith("NEWEST-END") and len(bounded) <= 1000, str(len(bounded)))
os.environ.pop("TEAM_MAX_CHARS", None)

# a desktop action is not an allowed phone command, and neither are the engine shortcuts
from jarvis import telegram  # noqa: E402
check("Telegram refuses desktop, ask_agent and make_image", all(telegram.NEVER.match(n) for n in ("desktop_click", "desktop_type", "desktop_key", "ask_agent", "make_image")))

print(f"{len(bad)} failure(s)" if bad else "all team checks passed")
sys.exit(1 if bad else 0)
