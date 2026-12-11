"""Auto-router: read a goal, classify it, and hand it to the right specialist.

Jarvis already routes ordinary commands to its 166 tools. This module covers
the goals that belong to the agent team and the creative engines:

    desktop task  -> queue file for a Hermes (computer-use) session
    image         -> local procedural image (actions/creative_tools.py)
    ascii         -> local ASCII art
    3d            -> queue file pointing at Jarvis's existing modeler tools
    video/reel/2d -> the video team pipeline (kind=video)
    build/code    -> the team pipeline (kind=build)
    research      -> the team pipeline (kind=research)
    anything else -> the team pipeline (kind=general)

It also owns the single-agent shortcuts ("ask codex to ..."), the engine
health summary, and the daily self-review that the team-review routine runs.
Queues are files plus an alert - nothing here drives the desktop itself, and
nothing publishes, uploads, deletes, or overwrites approved work.
"""
import argparse
import json
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

from ..core import config
from . import guard, team

ROUTES = (
    ("higgsfield", r"higgsfield|motion transfer|transfer (the )?motion|image.to.video|animate (this|the) image"),
    ("crew", r"parallel crew|multiple (agents|cursors)|many cursors|simultaneous agents|side by side|n cursors"),
    ("content", r"content team|repurpose|turn .* into shorts|thirty shorts|30 shorts|content calendar|hook and (the )?script"),
    ("vision", r"what is (on|in) (my screen|this image|the image)|describe (this|the) (image|screen|picture)|look at (this|my screen)|read my screen"),
    ("ascii", r"ascii|text art"),
    ("desktop", r"on (my|the) (desktop|screen)|click (the|on)\b|open (the )?(app|settings|window)|type into|move the window|computer use|\bgui\b"),
    ("image", r"\b(draw|image|picture|poster|thumbnail|logo|wallpaper|illustration|paint)\b"),
    ("3d", r"\b3d\b|three.?dimensional|\bstl\b|printable model|3d model"),
    ("video", r"\b(video|reel|shorts?|animation|animate|cartoon|2d)\b"),
    ("build", r"\b(build|code|coding|website|web ?site|script|bug|program|fix)\b"),
    ("research", r"research|look up|find out|compare|investigate|search for"),
)
TEAM_KIND = {"video": "video", "build": "build", "research": "research"}


def classify(goal):
    """(kind, matched pattern or '') for a goal sentence. First route wins."""
    low = str(goal or "").lower()
    for kind, pattern in ROUTES:
        m = re.search(pattern, low)
        if m:
            return kind, m.group(0)
    return "general", ""


def _queue(kindname, goal, instructions):
    slug = re.sub(r"[^a-z0-9]+", "-", str(goal).lower()).strip("-")[:40] or "task"
    folder = Path(config.DATA) / "team" / f"{kindname}-queue"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}.md"
    path.write_text(
        f"# Queued {kindname} task\n\nGoal: {goal}\nCreated: {time.strftime('%Y-%m-%d %H:%M:%S')}\nStatus: pending\n\n{instructions}\n",
        encoding="utf-8")
    try:
        from .. import alerts, traces
        alerts.add(f"team-{kindname}", f"queued: {str(goal)[:120]}", quiet_for=3600)
        traces.append({"team": "dispatch", "stage": kindname + "-queue", "ok": True, "file": str(path)})
    except Exception:
        pass
    return path


def run_auto(goal, dry_run=False):
    """Classify one goal and run (or queue) the right specialist for it."""
    goal = str(goal or "").strip()
    if not goal:
        return {"ok": False, "status": "error", "reason": "empty goal"}
    kind, matched = classify(goal)
    routed = {"content": "team.run_crew (content team)", "vision": "vision-queue (Hermes vision / Jarvis OCR)", "higgsfield": "higgsfield-queue (Hermes + Higgsfield connector)", "crew": "team.run_crew (parallel cursors)", "image": "creative.make_image", "ascii": "creative.ascii_art", "3d": "3d-queue",
              "desktop": "desktop-queue (Hermes computer-use session)"}.get(kind, f"team:{TEAM_KIND.get(kind, 'general')}")
    if dry_run:
        return {"ok": True, "status": "dry_run", "kind": kind, "matched": matched, "routed_to": routed}
    if kind == "higgsfield":
        path = queue_higgsfield(goal)
        return {"ok": True, "status": "queued", "kind": kind, "routed_to": routed, "files": [str(path)]}
    if kind == "crew":
        return team.run_crew(goal) | {"kind": kind, "routed_to": routed}
    if kind == "content":
        chunks = [f"Idea and hook hunt for the goal: {goal}",
                  f"Hook plus full script for the goal: {goal}",
                  f"Thumbnail text, title, caption and hashtags for the goal: {goal}"]
        return team.run_crew(goal, chunks=chunks) | {"kind": kind, "routed_to": routed}
    if kind == "vision":
        path = _queue("vision", goal,
                      "For the next vision-capable session: look at the screen/image the goal refers to. "
                      "On this laptop Jarvis can OCR the screen itself (read_screen) and describe dropped image "
                      "files; use those first. No 22 MB vision weights are installed - do not download unknown "
                      "model weights; a cloud vision model via the owner's config is the stronger option.")
        return {"ok": True, "status": "queued", "kind": kind, "routed_to": routed, "files": [str(path)]}
    if kind == "image":
        from ..actions.creative_tools import make_image_file
        out = make_image_file(goal)
        return {"ok": bool(out.get("ok")), "status": "done" if out.get("ok") else "error",
                "kind": kind, "routed_to": routed, "files": out.get("files", []), "reason": out.get("reason", "")}
    if kind == "ascii":
        from ..actions.creative_tools import ascii_art_file
        words = re.sub(r"^(make|convert|turn .*? into|an?)\s*", "", goal, flags=re.I)
        words = re.sub(r"(ascii art|text art)( of)?", "", words, flags=re.I).strip() or goal
        out = ascii_art_file(text=words)
        return {"ok": bool(out.get("ok")), "status": "done" if out.get("ok") else "error",
                "kind": kind, "routed_to": routed, "files": out.get("files", []), "reason": out.get("reason", "")}
    if kind == "3d":
        path = _queue("3d", goal,
                      "For the next Jarvis/Hermes session: use Jarvis's existing modeler tools "
                      "(\"make a 3d model of ...\" -> make_model, revise_model, prepare_print). "
                      "Check the goal above is a printable object before modelling it; ask the owner if unclear.")
        return {"ok": True, "status": "queued", "kind": kind, "routed_to": routed, "files": [str(path)]}
    if kind == "desktop":
        path = _queue("desktop", goal,
                      "For a Hermes computer-use session (the agent that can drive this desktop): "
                      "read this goal, do only what it says, confirm with the owner before any "
                      "publish, upload, delete, purchase, or password step, and report what changed.")
        return {"ok": True, "status": "queued", "kind": kind, "routed_to": routed, "files": [str(path)]}
    return team.run_task(goal, TEAM_KIND.get(kind, "general")) | {"kind": kind, "routed_to": routed}


def queue_higgsfield(goal, model="", aspect=""):
    """Queue a Higgsfield AI video job for a Hermes session (the connector lives there, not in Jarvis).

    Jarvis never spends Higgsfield credits itself: the packet tells the Hermes session to
    preflight the cost (get_cost) and confirm with the owner before generating.
    """
    model = str(model or "").strip() or "seedance_2_5"
    aspect = str(aspect or "").strip() or ("9:16" if re.search(r"reel|short|tiktok|vertical", str(goal), re.I) else "16:9")
    return _queue("higgsfield", goal,
                  f"For a Hermes session with the Higgsfield MCP connector (connectors__higgsfield_mcp): "
                  f"first check the connector is connected (manage_connections status for higgsfield_mcp; "
                  f"if not, ask the owner to connect it - never fake a result). Then preflight cost with "
                  f"get_cost=true before generating anything. Suggested params: model={model} "
                  f"(seedance_2_5 general, kling3_0 multi-shot/audio/motion-transfer, minimax_h3 2K keyframes, "
                  f"marketing_studio_video for ads/products, clipify for YouTube clips), aspect_ratio={aspect}, "
                  f"prompt from the goal above. Motion-copy requests (dance/gesture/camera transfer) use "
                  f"hf_mult_motion_control with one driving video; object swaps use hf_mult_replace_object. "
                  f"Report the generated file/widget back to the owner; do not spend credits beyond the confirmed cost.")


LOGIN_HINTS = {
    "codex": "run `codex` once in a terminal and choose Sign in with ChatGPT",
    "grok": "run `grok` once in a terminal and finish the browser sign-in (xAI account)",
    "claude": "run `claude` once in a terminal and sign in",
    "opencode": "run `opencode` once and connect a provider, or use a local ollama model",
    "hermes": "check `hermes --version` in a terminal",
    "ollama": "check `ollama list` in a terminal (local models need no login)",
}


def agent_shortcut(agent, goal):
    """One-shot shortcut: ask a single installed engine to do one goal.

    Returns {ok, text, file, reason}. Never raises for an engine failure.
    """
    agent = str(agent or "").lower().strip()
    goal = str(goal or "").strip()
    if not team.enabled():
        return {"ok": False, "reason": "The agent team is off. Set TEAM=on in the .env file first."}
    if agent not in team.ENGINES:
        return {"ok": False, "reason": f"unknown agent {agent!r}; choices: {', '.join(sorted(team.ENGINES))}"}
    if not goal:
        return {"ok": False, "reason": "empty goal"}
    if agent == "codex" and not (Path.home() / ".codex" / "auth.json").exists():
        return {"ok": False, "reason": "Codex is not signed in yet: " + LOGIN_HINTS["codex"]}
    ok_now, why = guard.allowed(agent)
    if not ok_now:
        return {"ok": False, "reason": f"{agent} skipped: {why}. Local fallback: ask ollama instead."}
    folder = Path(config.DATA) / "team" / "shortcuts"
    folder.mkdir(parents=True, exist_ok=True)
    prompt = team._bound(f"Goal: {goal}")
    t0 = time.monotonic()
    try:
        out = team.ENGINES[agent](prompt, team._timeout(), str(folder))
    except Exception as exc:
        out, err = None, type(exc).__name__
    else:
        err = "" if out else "empty output or timeout"
    seconds = round(time.monotonic() - t0, 1)
    team._record_usage(agent, seconds, bool(out))
    try:
        from .. import traces
        traces.append({"team": "shortcut", "stage": "ask_agent", "agent": agent, "ok": bool(out), "seconds": seconds})
    except Exception:
        pass
    if not out:
        team.record_lesson("shortcut", agent, err or "failed", LOGIN_HINTS.get(agent, ""))
        return {"ok": False, "reason": f"{agent} gave no answer ({err or 'failed'}). Hint: {LOGIN_HINTS.get(agent, '')}"}
    path = folder / f"{agent}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    path.write_text(f"# ask {agent}\n\nGoal: {goal}\n\n{out}\n", encoding="utf-8")
    # Callers shorten the text for display themselves. Structured callers parse it, and an SVG
    # cut at 4000 characters loses its closing tag, so the reply is returned whole.
    return {"ok": True, "text": out[:300000], "file": str(path), "seconds": seconds}


def health():
    """Which engines are on this laptop, whether they look signed in, and the guard state."""
    engines = {}
    for name in sorted(team.ENGINES):
        engines[name] = {"installed": bool(team._bin(name))}
    engines["codex"]["signed_in"] = (Path.home() / ".codex" / "auth.json").exists()
    engines["claude"]["signed_in"] = (Path.home() / ".claude").exists()
    models = []
    ollama_bin = team._bin("ollama") if engines.get("ollama", {}).get("installed") else None
    if ollama_bin:
        try:
            done = subprocess.run([ollama_bin, "list"], capture_output=True, text=True,
                                  timeout=15, encoding="utf-8")
            if done.returncode == 0:
                models = [line.split()[0] for line in done.stdout.splitlines()[1:] if line.strip()]
        except (OSError, subprocess.TimeoutExpired):
            models = []
    return {"engines": engines, "ollama_models": models, "free_mb": guard.free_mb(),
            "low_memory": guard.low_memory(), "cloud_today": guard.cloud_today(),
            "team_on": team.enabled()}


def daily_review():
    """Today's self-review file from lessons + usage: what failed, what to change. Proposals only.

    Writes data/team/reviews/<date>.md and returns its path. Never edits code or rules.
    """
    folder = Path(config.DATA) / "team"
    reviews = folder / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    errors = Counter()
    total_lessons = 0
    try:
        lines = (folder / "lessons.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        total_lessons += 1
        errors[(str(row.get("role", "")), str(row.get("agent", "")), str(row.get("error", ""))[:70])] += 1
    try:
        usage = json.loads((folder / "usage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        usage = {}
    proposals = [
        "If one engine dominates the failures above, check its sign-in first (`codex`, `grok`, `claude` in a terminal); a signed-out engine fails every time.",
        "If low-memory appears, run one heavy engine at a time (raise TEAM_MIN_FREE_MB only if the owner agrees).",
        "If the cloud cap was hit, local Ollama already carried the work - raise TEAM_DAILY_CLOUD only when the owner wants more cloud spend.",
    ]
    top = "\n".join(f"- {count}x  {role} via {agent}: {err}" for (role, agent, err), count in errors.most_common(10)) or "- none recorded"
    usage_lines = "\n".join(
        f"- {name}: calls={row.get('calls', 0)} today={row.get('today_calls', 0)} failures={row.get('failures', 0)} seconds={row.get('seconds', 0)}"
        for name, row in sorted(usage.items())) or "- no team usage yet"
    traces_path = Path(config.DATA) / "traces.jsonl"
    traces_size = traces_path.stat().st_size if traces_path.exists() else 0
    body = (f"# Jarvis team self-review {time.strftime('%Y-%m-%d')}\n\n"
            f"Lessons on file: {total_lessons} (older ones archive automatically at 500 lines).\n"
            f"Traces file: {traces_size} bytes (auto-rotates at 5 MB).\n"
            f"Free RAM when reviewed: {guard.free_mb()} MB. Team cloud calls today: {guard.cloud_today()}.\n\n"
            f"## Most common failures\n{top}\n\n## Engine usage\n{usage_lines}\n\n"
            f"## Proposed changes (for the owner to approve, nothing auto-edits)\n"
            + "\n".join(f"- {p}" for p in proposals) + "\n")
    path = reviews / f"{time.strftime('%Y-%m-%d')}.md"
    path.write_text(body, encoding="utf-8")
    return str(path)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="jarvis.dispatch", description="Classify a goal, check engine health, or run the daily self-review.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("classify")
    p.add_argument("goal")
    p.add_argument("--dry-run", action="store_true")
    sub.add_parser("health")
    sub.add_parser("review")
    args = ap.parse_args(argv)
    if args.cmd == "classify":
        print(json.dumps(run_auto(args.goal, dry_run=args.dry_run), ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "health":
        print(json.dumps(health(), ensure_ascii=False, indent=1))
        return 0
    print(daily_review())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
