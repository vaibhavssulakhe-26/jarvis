"""Checks the auto-router and guards (jarvis/brain/dispatch.py, guard.py,
actions/creative_tools.py): goal classification, desktop queueing, real
procedural image + ASCII through ImageMagick, low-memory fallback to Ollama,
lesson compaction, resume reusing finished stages, the ask_agent shortcut,
engine health, the daily self-review, tool ranking, and the team-review
routine action. Fake engines everywhere except ImageMagick.

Run: python scripts/dispatch_check.py
"""
import os
import threading
import time
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="jarvis-dispatch-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="hybrid")
for k in ("TEAM", "TEAM_TIMEOUT", "TEAM_MAX_CALLS", "TEAM_DAILY_CLOUD", "TEAM_MIN_FREE_MB",
          "TEAM_RESEARCHER_ENGINES", "HERMES", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
    os.environ.pop(k, None)
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from jarvis.brain import dispatch, guard, team  # noqa: E402

# the engine chain depends on free RAM (guard.low_memory); a busy laptop must not change what this check expects
guard.free_mb = lambda: 8000

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


state = {"prompts": [], "approve_first": True}


def fake(prompt, timeout, cwd):
    state["prompts"].append(prompt)
    if "REVIEWER. You never edit" in prompt:
        return '{"verdict": "APPROVE", "notes": [], "question": ""}'
    if "RESEARCHER" in prompt:
        return "findings: checked."
    if "PLANNER" in prompt:
        return "plan: three steps."
    if "BUILDER" in prompt:
        return "built content."
    return "shortcut answer: pong"


def failing(prompt, timeout, cwd):
    state["prompts"].append(prompt)
    return None


for name in list(team.ENGINES):
    team.ENGINES[name] = fake

# classification
cases = {
    "make a video about revision habits": "video",
    "make a reel about space": "video",
    "draw a poster for a coding camp": "image",
    "make an image of a winter poster": "image",
    "turn JARVIS into ascii art": "ascii",
    "make a 3d model of a cube": "3d",
    "click the settings button on my desktop": "desktop",
    "open the app on my screen and type into it": "desktop",
    "build a todo app": "build",
    "research the best laptops for students": "research",
    "tell me something interesting": "general",
    "turn this long video into shorts": "content",
    "make a higgsfield cinematic video": "higgsfield",
    "describe this image for me": "vision",
    "run parallel crew agents on this edit": "crew",
}
for goal, want in cases.items():
    got, _matched = dispatch.classify(goal)
    check(f"classify: {goal[:44]!r} -> {want}", got == want, got)

# dry-run queues nothing
dry = dispatch.run_auto("click the settings button on my desktop", dry_run=True)
queue_dir = tmp / "data" / "team" / "desktop-queue"
check("dry-run routes without queueing", dry["status"] == "dry_run" and dry["kind"] == "desktop" and not queue_dir.exists())

# desktop goal queues a packet for a Hermes session
queued = dispatch.run_auto("click the settings button on my desktop")
qfile = Path(queued["files"][0])
check("desktop goal queued for Hermes", queued["status"] == "queued" and qfile.exists()
      and "computer-use" in qfile.read_text(encoding="utf-8"))

# image + ascii through real ImageMagick
img = dispatch.run_auto("draw a poster for a winter coding camp")
check("image made locally", img["status"] == "done" and any(f.endswith(".png") for f in img["files"])
      and any(f.endswith(".svg") for f in img["files"]), str(img.get("files")))
asc = dispatch.run_auto("make ascii art of JARVIS")
atext = Path(asc["files"][0]).read_text(encoding="utf-8") if asc.get("files") else ""
check("ascii art rendered", asc["status"] == "done" and len(atext.strip()) > 40 and "\\n" not in atext[:1], str(asc)[:200])

# engine-drawn SVG: a reply over 4000 characters that carries the standard xmlns must survive
# agent_shortcut -> _validate_svg -> PNG (the shortcut used to cut long replies, and the xmlns
# declaration used to count as an external reference)
from jarvis.actions import creative_tools as _ct  # noqa: E402
_circles = "".join(f'<circle cx="{i * 37 % 1200}" cy="{i * 53 % 680}" r="12" fill="#e0455a"/>' for i in range(120))
_svg_big = ('Here you go, a <svg mention in prose\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            f'<rect width="1280" height="720" fill="#14261a"/>{_circles}</svg>')
check("validate_svg allows xmlns, rejects script/external/truncated",
      _ct._validate_svg(_svg_big[_svg_big.find("<svg xmlns"):])[0]
      and not _ct._validate_svg('<svg xmlns="http://www.w3.org/2000/svg"><script>x</script><rect width="9" height="9"/></svg>')[0]
      and not _ct._validate_svg('<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example/x.png"/><rect width="9" height="9"/></svg>')[0]
      and not _ct._validate_svg(_svg_big[_svg_big.find("<svg xmlns"):][:4000])[0])
_orig_home = os.environ.get("HOME")
_fake_home = tmp / "home"
(_fake_home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
(_fake_home / ".claude").mkdir(parents=True, exist_ok=True)
_stub = _fake_home / ".local" / "bin" / "claude"
_stub.touch()
_stub.chmod(0o755)
os.environ["HOME"] = str(_fake_home)
os.environ["TEAM"] = "on"
_orig_claude = team.ENGINES["claude"]
team.ENGINES["claude"] = lambda prompt, timeout, cwd: _svg_big
for _other in ("codex", "grok", "opencode"):
    team.ENGINES[_other] = failing
try:
    eng_img = _ct.make_image_file("iron man versus doom poster", base=tmp / "previews")
    team.ENGINES["claude"] = failing
    ph_img = _ct.make_image_file("iron man versus doom poster", base=tmp / "previews2")
finally:
    team.ENGINES["claude"] = _orig_claude
    os.environ.pop("TEAM", None)
    if _orig_home is not None:
        os.environ["HOME"] = _orig_home
check("engine SVG survives shortcut+validation and renders PNG",
      eng_img["ok"] and "engine" in eng_img.get("note", "")
      and any(f.endswith(".png") for f in eng_img["files"]) and len(_svg_big) > 4000, str(eng_img)[:200])
check("failed engines fall back to a labelled PLACEHOLDER",
      ph_img["ok"] and ph_img.get("note", "").startswith("PLACEHOLDER"), str(ph_img)[:200])
for _name in ("claude", "codex", "grok", "opencode"):
    team.ENGINES[_name] = fake

# cloud image preference: with a (fake) key + fake Gemini reply, make_image_file must
# prefer the generated PNG and say so; no key must mean zero network-shaped behaviour change
_orig_gemini_fn = _ct._gemini_image_bytes
_orig_gemini_key = os.environ.get("GEMINI_API_KEY")
_ct._gemini_image_bytes = lambda prompt, model, key: (b"\x89PNG\r\n\x1a\nFAKEPIXELS", "image/png", "")
os.environ["GEMINI_API_KEY"] = "test-key-not-real"
try:
    cloud_img = _ct.make_image_file("a lighthouse at dawn", base=tmp / "previews3")
finally:
    _ct._gemini_image_bytes = _orig_gemini_fn
    if _orig_gemini_key is None:
        os.environ.pop("GEMINI_API_KEY", None)
    else:
        os.environ["GEMINI_API_KEY"] = _orig_gemini_key
check("cloud Gemini image preferred and labelled",
      cloud_img["ok"] and "Gemini" in cloud_img.get("note", "")
      and cloud_img["files"][0].endswith(".png") and Path(cloud_img["files"][0]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n",
      str(cloud_img)[:200])

# OpenRouter fallback: Gemini refuses (e.g. free-tier limit 0), OpenRouter Gemini model answers
_orig_or_fn = _ct._openrouter_image_bytes
_orig_or_key = os.environ.get("OPENROUTER_API_KEY")
_ct._gemini_image_bytes = lambda prompt, model, key: (b"", "", "HTTP 429 quota")
_ct._openrouter_image_bytes = lambda prompt, model, key: (b"\x89PNG\r\n\x1a\nORPIXELS1", "image/png", "")
os.environ["GEMINI_API_KEY"] = "test-key-not-real"
os.environ["OPENROUTER_API_KEY"] = "test-or-key"
try:
    or_img = _ct.make_image_file("a lighthouse at dusk", base=tmp / "previews4")
finally:
    _ct._gemini_image_bytes = _orig_gemini_fn
    _ct._openrouter_image_bytes = _orig_or_fn
    for _k, _orig in (("GEMINI_API_KEY", _orig_gemini_key), ("OPENROUTER_API_KEY", _orig_or_key)):
        if _orig is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _orig
check("OpenRouter image used when Gemini direct fails",
      or_img["ok"] and "OpenRouter" in or_img.get("note", "")
      and Path(or_img["files"][0]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", str(or_img)[:200])

# low memory: cloud engines are skipped, local ollama carries the task
orig_free = guard.free_mb
guard.free_mb = lambda: 10
os.environ["TEAM_RESEARCHER_ENGINES"] = "claude,ollama"
state["prompts"].clear()
res = team.run_task("research revision apps", "research")
guard.free_mb = orig_free
os.environ.pop("TEAM_RESEARCHER_ENGINES", None)
lessons = (tmp / "data" / "team" / "lessons.jsonl").read_text(encoding="utf-8")
check("low memory falls back to local engine", res["status"] == "done" and "low memory" in lessons, str(res)[:200])

# ask_agent shortcut: refused in one plain line while TEAM is off
os.environ["TEAM"] = "off"
off_short = dispatch.agent_shortcut("ollama", "say pong")
check("ask_agent shortcut refuses when TEAM is off", not off_short["ok"] and "off" in off_short["reason"] and "\n" not in off_short["reason"])
os.environ["TEAM"] = "on"
short = dispatch.agent_shortcut("ollama", "say pong")
check("ask_agent shortcut answers and saves", short["ok"] and "pong" in short["text"] and Path(short["file"]).exists())
unknown = dispatch.agent_shortcut("hal9000", "say pong")
check("ask_agent rejects unknown agents", not unknown["ok"] and "unknown agent" in unknown["reason"])

# lesson compaction caps the file and archives the overflow
p = tmp / "data" / "team" / "lessons.jsonl"
before = len(p.read_text(encoding="utf-8").splitlines())
archived = guard.compact_lessons(keep=5)
after = len(p.read_text(encoding="utf-8").splitlines())
check("lessons compacted with archive", archived == before - 5 and after == 5
      and (tmp / "data" / "team" / "lessons.archive.jsonl").exists(), f"{before}->{after}")

# daily self-review
review_path = dispatch.daily_review()
check("daily review written", Path(review_path).exists()
      and "Most common failures" in Path(review_path).read_text(encoding="utf-8"))

# resume reuses finished stages (only the reviewer is called again)
done_res = team.run_task("research revision apps", "research")
for name in ("hermes", "claude", "codex", "grok", "opencode", "ollama"):
    team.ENGINES[name] = failing if name != "ollama" else fake
state["prompts"].clear()
resumed = team.run_task("research revision apps", "research", resume=done_res["task_id"])
called_roles = [p.split(".")[0] for p in state["prompts"]]
check("resume skips finished stages", resumed["status"] == "done"
      and all("RESEARCHER" not in p and "BUILDER" not in p for p in state["prompts"]), str(called_roles)[:160])

# health + registry + routine action
info = dispatch.health()
check("health sees installed engines and ollama models", info["engines"]["codex"]["installed"]
      and info["engines"]["ollama"]["installed"] and len(info["ollama_models"]) >= 1)
from jarvis.actions import tools  # noqa: E402
for tool_name in ("ask_agent", "dispatch_task", "team_health", "make_image", "ascii_art", "make_animation"):
    check(f"tool registered: {tool_name}", tool_name in tools.TOOLS and tool_name in tools.TRIGGERS)
check("ask codex ranks ask_agent", "ask_agent" in tools.pick_tools("ask codex to fix the login bug"))
check("poster ranks make_image", "make_image" in tools.pick_tools("make an image poster please"))
from jarvis import routines  # noqa: E402
check("team review maps to its routine action", routines.action_of("daily team review and self improvement report") == "teamreview")
line = routines.execute({"action": "teamreview"})
check("teamreview routine runs the self-review", "team review saved" in line, line)

# persona injection + parallel crew cursors + higgsfield queue + ascii video
for name in list(team.ENGINES):
    team.ENGINES[name] = fake
state["prompts"].clear()
team.run_task("write a hook for a short video about trees", "video")
check("persona injected for video goals", any("Persona: Video Editor" in p for p in state["prompts"]))
check("agency persona excerpt loaded", any("Short-Video Editing Coach" in p for p in state["prompts"]))

crew_state = {"active": 0, "max_active": 0}
crew_lock = threading.Lock()


def crew_fake(prompt, timeout, cwd):
    state["prompts"].append(prompt)
    if "REVIEWER. You never edit" in prompt:
        return '{"verdict": "APPROVE", "notes": [], "question": ""}'
    if "BUILDER" in prompt:
        with crew_lock:
            crew_state["active"] += 1
            crew_state["max_active"] = max(crew_state["max_active"], crew_state["active"])
        time.sleep(0.3)
        with crew_lock:
            crew_state["active"] -= 1
        return "chunk work done"
    return fake(prompt, timeout, cwd)


for name in list(team.ENGINES):
    team.ENGINES[name] = crew_fake
crew = team.run_crew("edit a video about trees", chunks=["intro scene", "middle scene", "ending scene"])
check("crew finishes done with 3 cursors", crew["status"] == "done" and len(crew.get("workers") or []) == 3
      and len({w["colour"] for w in crew["workers"]}) == 3, str(crew)[:200])
check("crew actually ran in parallel", crew_state["max_active"] >= 2, str(crew_state))

hf = dispatch.run_auto("make a higgsfield cinematic video of a robot")
hf_text = Path(hf["files"][0]).read_text(encoding="utf-8") if hf.get("files") else ""
check("higgsfield job queued with cost preflight", hf["status"] == "queued" and "seedance_2_5" in hf_text and "get_cost" in hf_text)

from jarvis.actions.creative_tools import ascii_animation_file  # noqa: E402
anim = ascii_animation_file(text="HI", frames=4, fps=12)
check("ascii animation video made", anim["ok"] and any(f.endswith(".mp4") for f in anim.get("files", [])), str(anim)[:200])

print(f"{len(bad)} failure(s)" if bad else "all dispatch checks passed")
sys.exit(1 if bad else 0)
