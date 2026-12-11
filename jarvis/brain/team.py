"""Multi-agent team layer (docs/MULTI_AGENT.md).

One goal in, a fixed one-after-another pipeline out: researcher -> planner -> builder ->
reviewer (Hermes first) with a REWORK loop (max 2), then an archivist step.
Every external agent is a one-shot CLI subprocess in its own process group,
killed whole on timeout - the same pattern as brain/hermes.py. Prompts are
redacted and length-bounded before they leave the machine. One agent at a time on purpose:
traces and the brain keep process-global state, so agents never run in
parallel inside Jarvis.

Off unless TEAM is on (config.flag read per call). The CLI entry point
(python -m jarvis.brain.team) is explicit, so it runs regardless.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .. import redact, traces
from ..core import config
from . import guard, hermes

KINDS = ("general", "video", "research", "build")
MAX_REWORK = 2

SYSTEMS = {
    "researcher": (
        "You are the RESEARCHER in Jarvis's agent team. Answer from evidence: name the "
        "source for every factual claim, mark anything you cannot verify as UNKNOWN, and "
        "never invent facts, links, or numbers. End with a short 'Open questions:' list."
    ),
    "planner": (
        "You are the PLANNER. Turn the goal and findings into an exact plan: for a video, a "
        "hook, scene-by-scene script lines with timings, and an asset list; otherwise a "
        "numbered work plan with the exact deliverable named. Stay inside the findings."
    ),
    "builder": (
        "You are the BUILDER. Produce the deliverable content exactly to the plan: the full "
        "script/spec/text, nothing else. Do not add steps the plan does not contain, do not "
        "publish, upload, delete, or ask for passwords. If the plan is impossible, say what "
        "is missing instead of guessing."
    ),
    "reviewer": (
        "You are the REVIEWER. You never edit the work. Check it against the goal and plan. "
        'Reply with ONLY a JSON object: {"verdict": "APPROVE", "notes": [], "question": ""} '
        'or {"verdict": "REWORK", "notes": ["specific numbered problems"], "question": ""} '
        'or {"verdict": "ASK_USER", "notes": [], "question": "the one decision needed"}.'
    ),
}

ROLE_ENGINES = {
    "researcher": ("hermes", "claude", "ollama"),
    "planner": ("hermes", "claude", "codex", "ollama"),
    "builder": ("claude", "codex", "grok", "opencode", "ollama"),
    "reviewer": ("hermes", "claude", "ollama"),
}


def enabled():
    return config.flag("TEAM", False)


def _timeout():
    return config.safe_int("TEAM_TIMEOUT", 600, 60, 1800)


def _max_calls():
    return config.safe_int("TEAM_MAX_CALLS", 12, 1, 60)


def _max_chars():
    return config.safe_int("TEAM_MAX_CHARS", 12000, 1000, 50000)


def _team_dir():
    d = Path(config.DATA) / "team"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bound(text):
    """Redact, then fit TEAM_MAX_CHARS: keep the start (the role instructions) and the newest text, trim the middle."""
    text = redact.mask(str(text or ""))
    cap = _max_chars()
    if len(text) <= cap:
        return text
    head = cap // 3
    mark = "\n[...middle trimmed...]\n"
    return text[:head] + mark + text[-(cap - head - len(mark)):]


def _run_cli(argv, timeout, cwd=None):
    """Run a CLI in its own process group; kill the whole group on timeout. (rc, stdout) or None."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, encoding="utf-8", start_new_session=True, cwd=cwd)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.communicate()
        return None
    return proc.returncode, out


def _bin(name):
    found = shutil.which(name)
    if found:
        return found
    local = os.path.expanduser(f"~/.local/bin/{name}")
    return local if os.path.exists(local) else None


def _clean(out):
    text = (out or "").strip()
    return text or None


def _eng_hermes(prompt, timeout, cwd):
    if not hermes.available():
        return None
    r = _run_cli([hermes._BIN, "chat", "-q", prompt, "--oneshot", "--format", "text"], timeout, cwd)
    return _clean(hermes._extract(r[1])) if r and r[0] == 0 else None


def _eng_claude(prompt, timeout, cwd):
    b = _bin("claude")
    if not b:
        return None
    r = _run_cli([b, "-p", prompt, "--output-format", "text"], timeout, cwd)
    return _clean(r[1]) if r and r[0] == 0 else None


def _eng_codex(prompt, timeout, cwd):
    b = _bin("codex")
    if not b:
        return None
    r = _run_cli([b, "exec", "--skip-git-repo-check", prompt], timeout, cwd)
    return _clean(r[1]) if r and r[0] == 0 else None


def _eng_grok(prompt, timeout, cwd):
    b = _bin("grok")
    if not b:
        return None
    r = _run_cli([b, "-p", prompt, "--output-format", "plain"], timeout, cwd)
    return _clean(r[1]) if r and r[0] == 0 else None


def _eng_opencode(prompt, timeout, cwd):
    b = _bin("opencode")
    if not b:
        return None
    r = _run_cli([b, "run", prompt], timeout, cwd)
    return _clean(r[1]) if r and r[0] == 0 else None


def _eng_ollama(prompt, timeout, cwd):
    b = _bin("ollama")
    if not b:
        return None
    model = config.get("TEAM_LOCAL_MODEL") or "llama3.2:3b"
    r = _run_cli([b, "run", model, prompt], timeout, cwd)
    return _clean(r[1]) if r and r[0] == 0 else None


ENGINES = {
    "hermes": _eng_hermes,
    "claude": _eng_claude,
    "codex": _eng_codex,
    "grok": _eng_grok,
    "opencode": _eng_opencode,
    "ollama": _eng_ollama,
}


def _chain(role):
    """Engine order for a role: TEAM_<ROLE>_ENGINES env override, else ROLE_ENGINES."""
    raw = (config.get(f"TEAM_{role.upper()}_ENGINES") or "").strip()
    if raw:
        names = tuple(n.strip().lower() for n in raw.split(",") if n.strip().lower() in ENGINES)
        if names:
            return names
    return ROLE_ENGINES[role]


def _save_json(folder, packet):
    p = Path(folder) / "packet.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(packet, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _load_usage():
    p = _team_dir() / "usage.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_USAGE_LOCK = threading.Lock()


def _record_usage(engine, seconds, ok):
    with _USAGE_LOCK:
        return _record_usage_locked(engine, seconds, ok)


def _record_usage_locked(engine, seconds, ok):
    usage = _load_usage()
    row = usage.setdefault(engine, {"calls": 0, "seconds": 0.0, "failures": 0})
    today = time.strftime("%Y-%m-%d")
    if row.get("day") != today:
        row["day"], row["today_calls"] = today, 0
    row["today_calls"] = int(row.get("today_calls", 0)) + 1
    row["calls"] += 1
    row["seconds"] = round(float(row.get("seconds", 0)) + seconds, 1)
    if not ok:
        row["failures"] += 1
    try:
        (_team_dir() / "usage.json").write_text(json.dumps(usage, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def record_lesson(role, agent, error, fix=""):
    """One JSON line per failure/rework; fed back into that role's next prompt."""
    line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "role": str(role), "agent": str(agent),
            "error": redact.mask(str(error))[:240], "fix": redact.mask(str(fix))[:240]}
    try:
        with (_team_dir() / "lessons.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _lessons(role):
    p = _team_dir() / "lessons.jsonl"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    picked = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("role") == role:
            picked.append(f"- {row.get('agent')}: {row.get('error')} -> {row.get('fix') or 'no fix recorded'}")
        if len(picked) >= 10:
            break
    if not picked:
        return ""
    return "\nPast outcomes in this role (failures to avoid, successes to repeat):\n" + "\n".join(reversed(picked)) + "\n"


def _alert(message):
    try:
        from .. import alerts
        alerts.add("team", message, quiet_for=3600)
    except Exception:
        pass


def _slug(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40]
    return slug or "task"


class _Budget:
    def __init__(self):
        self.calls = 0

    def left(self):
        return self.calls < _max_calls()


PERSONAS = (
    ("Video Editor for Shorts and Reels", r"\b(video|reel|shorts?|edit|animation|cinematic)\b",
     "You think like a short-form video editor: hook in the first 2 seconds, one idea per scene, captions for every line, a clean end card."),
    ("Marketing Expert", r"\b(hook|marketing|viral|grow|audience|branding|sales|sell|listing)\b",
     "You write like a marketing expert: the hook carries the whole piece, every line earns the next second of attention."),
    ("Research Analyst", r"\b(research|compare|investigate|fact|evidence|source)\b",
     "You work like a research analyst: claims first only when sourced, unknowns labelled, no padding."),
    ("Senior Software Engineer", r"\b(code|build|app|website|bug|script|program|debug)\b",
     "You work like a senior software engineer: smallest correct change, run it, show the error output when it fails."),
    ("QA Tester", r"\b(test|qa|check|verify|quality)\b",
     "You test like a QA engineer: try the unhappy path, empty input, and missing files before calling anything done."),
    ("Visual Designer", r"\b(thumbnail|poster|image|picture|design|logo)\b",
     "You design like a visual designer: one clear focal point, big readable text, nothing decorative without a job."),
    ("Scriptwriter", r"\b(script|story|dialogue|narration|voiceover)\b",
     "You write like a scriptwriter: speakable lines, varied sentence length, a payoff at the end."),
    ("Security Reviewer", r"\b(security|password|credential|token|privacy|permission)\b",
     "You review like a security engineer: secrets never invited into prompts, least privilege, confirm before anything irreversible."),
)


PERSONA_FILES = {
    "Video Editor for Shorts and Reels": "marketing-short-video-editing-coach.md",
    "Marketing Expert": "marketing-growth-hacker.md",
    "Research Analyst": "research-synthesist.md",
    "Senior Software Engineer": "engineering-senior-developer.md",
    "QA Tester": "engineering-code-reviewer.md",
    "Visual Designer": "design-image-prompt-engineer.md",
    "Scriptwriter": "design-visual-storyteller.md",
}


def _persona_excerpt(filename):
    """The opening of a vendored agency-agents persona file (MIT, crew/personas/), frontmatter stripped."""
    path = Path(__file__).resolve().parent.parent / "crew" / "personas" / filename
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            text = parts[2]
    return " ".join(text.split())[:900]


def _persona_for(text):
    """The specialist persona for a goal, stolen from the agency-agents reels: the right expert for the job."""
    low = str(text or "").lower()
    for name, pattern, line in PERSONAS:
        if re.search(pattern, low):
            extra = ""
            filename = PERSONA_FILES.get(name)
            if filename:
                excerpt = _persona_excerpt(filename)
                if excerpt:
                    extra = f" From the agency playbook: {excerpt}"
            return f"Persona: {name}. {line}{extra}"
    return ""


def _stage(role, packet, user_prompt, budget, timeout):
    """Run one role through its engine chain. Returns (text, engine) or (None, None)."""
    from ..actions import events as _events
    lessons = _lessons(role)
    prompt = _bound(f"{SYSTEMS[role]}\n{lessons}\n{_persona_for(user_prompt)}\n{user_prompt}")
    for engine in _chain(role):
        if not budget.left():
            record_lesson(role, engine, "team call budget spent", "raised TEAM_MAX_CALLS or split the task")
            return None, None
        fn = ENGINES.get(engine)
        if fn is None:
            continue
        ok_now, why = guard.allowed(engine)
        if not ok_now:
            record_lesson(role, engine, why, "skipped ahead to the next engine in the chain")
            continue
        _events.emit("sys", f"team {role}: asking {engine}…")
        budget.calls += 1
        t0 = time.monotonic()
        try:
            out = fn(prompt, timeout, str(packet["_folder"]))
        except Exception as exc:  # an engine must never take the team down with it
            out, err = None, type(exc).__name__
        else:
            err = "" if out else "empty output or timeout"
        seconds = round(time.monotonic() - t0, 1)
        ok = bool(out)
        _record_usage(engine, seconds, ok)
        if ok:
            _events.emit("sys", f"team {role}: done by {engine} ({seconds}s)")
        traces.append({"team": packet["id"], "stage": role, "agent": engine, "ok": ok,
                       "seconds": seconds, "calls": budget.calls})
        if ok:
            packet["stages"][role] = {"agent": engine, "seconds": seconds, "calls": budget.calls}
            packet["stage"] = role
            _save_json(packet["_folder"], {k: v for k, v in packet.items() if not k.startswith("_")})
            return out, engine
        record_lesson(role, engine, err or "failed", "next engine in the chain took over")
    return None, None


def _verdict(text):
    """Parse the reviewer's JSON. Returns (verdict, notes, question) or None."""
    raw = hermes._json_only(text or "")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    verdict = str(data.get("verdict") or "").upper().strip()
    if verdict not in ("APPROVE", "REWORK", "ASK_USER"):
        return None
    notes = [str(n) for n in (data.get("notes") or [])][:10]
    return verdict, notes, str(data.get("question") or "").strip()


def _pause(folder, packet, reason, question=""):
    packet["status"] = "needs_user"
    packet["pause_reason"] = redact.mask(str(reason))[:300]
    packet["question"] = redact.mask(str(question))[:300]
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    _alert(f"Team task {packet['id']} paused: {reason}")
    return {"ok": False, "status": "needs_user", "task_id": packet["id"], "folder": str(folder),
            "question": packet["question"], "reason": packet["pause_reason"]}


def run_task(goal, kind="general", dry_run=False, resume=None):
    """Run the team on one goal. Returns a summary dict; never raises for agent failures."""
    goal = str(goal or "").strip()
    kind = str(kind or "general").lower().strip()
    if not goal:
        raise ValueError("empty goal")
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}, expected one of {KINDS}")
    guard.compact_lessons()
    if resume:
        folder = _team_dir() / str(resume)
        try:
            packet = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ValueError(f"no saved team task {resume!r} to resume")
        packet["_folder"] = folder
        packet["status"] = "running"
        task_id = packet["id"]
    else:
        task_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(goal)}"
        folder = _team_dir() / task_id
        folder.mkdir(parents=True, exist_ok=True)
        packet = {"id": task_id, "goal": goal, "kind": kind, "status": "running", "stage": "coordinator",
                  "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "stages": {}, "outputs": {},
                  "verdict": "", "classification": "", "_folder": folder}
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    planned = [{"role": r, "engines": list(_chain(r))} for r in ("researcher", "planner", "builder", "reviewer")]
    if dry_run:
        packet["status"] = "dry_run"
        packet["planned"] = planned
        _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
        return {"ok": True, "status": "dry_run", "task_id": task_id, "folder": str(folder), "planned": planned}

    budget = _Budget()
    timeout = _timeout()

    def write_out(role, text, engine):
        name = {"researcher": "findings.md", "planner": "plan.md", "builder": "builder.md"}[role]
        (folder / name).write_text(str(text), encoding="utf-8")
        packet["outputs"][role] = name
        packet["stages"].setdefault(role, {})["agent"] = engine
        _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
        return name

    def _saved(role, name):
        if resume and packet["outputs"].get(role) and (folder / name).exists():
            return (folder / name).read_text(encoding="utf-8"), (packet["stages"].get(role) or {}).get("agent", "saved")
        return None, None

    findings, eng = _saved("researcher", "findings.md")
    if not findings:
        findings, eng = _stage("researcher", packet, f"Goal: {goal}\nKind: {kind}", budget, timeout)
        if not findings:
            return _pause(folder, packet, "researcher failed on every engine")
        write_out("researcher", findings, eng)

    plan, eng = _saved("planner", "plan.md")
    if not plan:
        plan, eng = _stage("planner", packet, f"Goal: {goal}\nKind: {kind}\n\nFindings:\n{findings}", budget, timeout)
        if not plan:
            return _pause(folder, packet, "planner failed on every engine")
        write_out("planner", plan, eng)

    notes = []
    for attempt in range(MAX_REWORK + 1):
        extra = ("\n\nReviewer notes to fix this time:\n" + "\n".join(f"{i + 1}. {n}" for i, n in enumerate(notes))) if notes else ""
        built, eng = (None, None)
        if attempt == 0 and not notes:
            built, eng = _saved("builder", "builder.md")
        if not built:
            built, eng = _stage("builder", packet, f"Goal: {goal}\nKind: {kind}\n\nPlan:\n{plan}{extra}", budget, timeout)
            if not built:
                return _pause(folder, packet, "builder failed on every engine")
            write_out("builder", built, eng)

        verdict = None
        for _try in range(2):  # one re-ask if the reviewer answered in prose or the wrong shape
            review_text, reng = _stage("reviewer", packet,
                                       f"Goal: {goal}\n\nPlan:\n{plan}\n\nWork to review:\n{built}", budget, timeout)
            if not review_text:
                break
            (folder / "review.json").write_text(str(review_text), encoding="utf-8")
            verdict = _verdict(review_text)
            if verdict:
                packet["stages"]["reviewer"] = {"agent": reng, "attempt": attempt + 1}
                break
            record_lesson("reviewer", reng, "verdict was not valid JSON verdict", "re-asked once")
        if verdict is None:
            return _pause(folder, packet, "reviewer gave no usable verdict")
        word, notes, question = verdict
        packet["verdict"] = word
        packet["outputs"]["reviewer"] = "review.json"
        _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
        if word == "APPROVE":
            break
        if word == "ASK_USER":
            return _pause(folder, packet, "reviewer needs a human decision", question)
        record_lesson("builder", eng, "reviewer REWORK: " + "; ".join(notes)[:200], "rebuilt with the notes")
        if attempt == MAX_REWORK:
            return _pause(folder, packet, "reviewer still not satisfied after 2 reworks: " + "; ".join(notes))

    # Archivist: copy into the outbox (owner may point TEAM_OUTBOX at the studio
    # REVIEW_BEFORE_POSTING folder; until then nothing touches the studio library).
    outbox = Path(config.get("TEAM_OUTBOX") or str(_team_dir() / "outbox")) / task_id
    outbox.mkdir(parents=True, exist_ok=True)
    for name in ("findings.md", "plan.md", "builder.md", "review.json", "packet.json"):
        src = folder / name
        if src.exists():
            (outbox / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    record_lesson("archivist", ",".join(sorted({s.get("agent", "") for s in packet["stages"].values() if s.get("agent")})),
                  f"completed {kind}: {goal[:80]}", "this engine chain worked - repeat the pattern")
    packet["status"] = "done"
    packet["stage"] = "archivist"
    packet["classification"] = ("REVIEW_BEFORE_POSTING - owner approval required before any posting"
                                if kind == "video" else "delivered to team outbox")
    summary = (f"# Team task {task_id}\n\nGoal: {goal}\nKind: {kind}\nStatus: done (reviewer APPROVE)\n"
               f"Classification: {packet['classification']}\n\nOutputs are in {outbox}\n")
    (folder / "summary.md").write_text(summary, encoding="utf-8")
    (outbox / "summary.md").write_text(summary, encoding="utf-8")
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    traces.append({"team": task_id, "stage": "archivist", "ok": True, "outbox": str(outbox)})
    return {"ok": True, "status": "done", "task_id": task_id, "folder": str(folder),
            "outbox": str(outbox), "verdict": "APPROVE"}


CREW_COLOURS = ("#e0455a", "#63d2ff", "#9be15d", "#ffb703")


def run_crew(goal, chunks=None, kind="video"):
    """Parallel crew: several agents (cursors) work different chunks of one goal at once.

    Each chunk is a separate one-shot engine call in its own file; the reviewer then checks
    the combined work one after another, exactly as in run_task. Workers are the configured builder
    chain per chunk, so a chunk whose first engine fails falls through to the next engine
    just like the single-file pipeline. Returns a summary dict with the worker (cursor) list.
    """
    goal = str(goal or "").strip()
    if not goal:
        raise ValueError("empty goal")
    kind = str(kind or "video").lower().strip()
    guard.compact_lessons()
    if not chunks:
        chunks = [f"Part {i + 1} of the goal, handled on its own: {goal}" for i in range(3)]
    chunks = [str(c).strip() for c in chunks if str(c).strip()][:8] or [goal]
    task_id = f"{time.strftime('%Y%m%d-%H%M%S')}-crew-{_slug(goal)}"
    folder = _team_dir() / task_id
    folder.mkdir(parents=True, exist_ok=True)
    packet = {"id": task_id, "goal": goal, "kind": "crew", "status": "running", "stage": "crew",
              "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "stages": {}, "outputs": {},
              "workers": [], "verdict": "", "classification": "", "_folder": folder}
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    budget = _Budget()
    budget_lock = threading.Lock()
    timeout = _timeout()
    lessons = _lessons("builder")

    def worker(item):
        i, chunk = item
        prompt = _bound(f"{SYSTEMS['builder']}\n{lessons}\n{_persona_for(goal + ' ' + chunk)}\nGoal for the whole crew: {goal}\n\nYour part only: {chunk}")
        result = {"cursor": i + 1, "colour": CREW_COLOURS[i % len(CREW_COLOURS)], "chunk": chunk[:160],
                  "agent": "", "ok": False, "seconds": 0.0, "file": ""}
        for engine in _chain("builder"):
            ok_now, _why = guard.allowed(engine)
            if not ok_now:
                continue
            with budget_lock:
                if not budget.left():
                    return result
                budget.calls += 1
            t0 = time.monotonic()
            try:
                out = ENGINES[engine](prompt, timeout, str(folder))
            except Exception:
                out = None
            seconds = round(time.monotonic() - t0, 1)
            _record_usage(engine, seconds, bool(out))
            traces.append({"team": task_id, "stage": "crew", "cursor": i + 1, "agent": engine,
                           "ok": bool(out), "seconds": seconds})
            result.update(agent=engine, ok=bool(out), seconds=seconds)
            if out:
                name = f"chunk_{i + 1}.md"
                (folder / name).write_text(str(out), encoding="utf-8")
                result["file"] = name
                return result
            record_lesson("builder", engine, "crew chunk failed", "next engine in the chain took over")
        return result

    workers_max = max(1, min(len(chunks), config.safe_int("TEAM_CREW_WORKERS", 3, 1, 4)))
    results = {}
    with ThreadPoolExecutor(max_workers=workers_max) as pool:
        futures = {pool.submit(worker, item): item[0] for item, in [(x,) for x in enumerate(chunks)]}
        for fut in as_completed(futures):
            res = fut.result()
            results[res["cursor"] - 1] = res
    packet["workers"] = [results[i] for i in sorted(results)]
    packet["outputs"] = {f"chunk_{w['cursor']}": w["file"] for w in packet["workers"] if w.get("file")}
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    failed = [w["cursor"] for w in packet["workers"] if not w.get("ok")]
    if failed:
        return _pause(folder, packet, f"crew cursor(s) failed: {', '.join(str(c) for c in failed)}") | {"workers": packet["workers"]}
    combined = "\n\n".join(
        f"## Part {w['cursor']}\n{(folder / w['file']).read_text(encoding='utf-8')[:3000]}" for w in packet["workers"])
    (folder / "builder.md").write_text(combined, encoding="utf-8")
    packet["outputs"]["builder"] = "builder.md"
    review_text, reng = _stage("reviewer", packet, f"Goal: {goal}\n\nCombined crew work:\n{combined}", budget, timeout)
    verdict = _verdict(review_text) if review_text else None
    if review_text:
        (folder / "review.json").write_text(str(review_text), encoding="utf-8")
        packet["outputs"]["reviewer"] = "review.json"
    if verdict is None:
        return _pause(folder, packet, "crew reviewer gave no usable verdict") | {"workers": packet["workers"]}
    word, notes, question = verdict
    packet["verdict"] = word
    packet["stages"]["reviewer"] = {"agent": reng}
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    if word == "ASK_USER":
        return _pause(folder, packet, "crew reviewer needs a human decision", question) | {"workers": packet["workers"]}
    if word == "REWORK":
        record_lesson("builder", "crew", "reviewer REWORK: " + "; ".join(notes)[:200], "crew job paused for the owner with the notes")
        return _pause(folder, packet, "crew reviewer asked for rework: " + "; ".join(notes)) | {"workers": packet["workers"]}
    outbox = Path(config.get("TEAM_OUTBOX") or str(_team_dir() / "outbox")) / task_id
    outbox.mkdir(parents=True, exist_ok=True)
    for name in ("builder.md", "review.json", "packet.json"):
        src = folder / name
        if src.exists():
            (outbox / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    for w in packet["workers"]:
        if w.get("file"):
            (outbox / w["file"]).write_text((folder / w["file"]).read_text(encoding="utf-8"), encoding="utf-8")
    packet["status"] = "done"
    packet["stage"] = "archivist"
    packet["classification"] = ("REVIEW_BEFORE_POSTING - owner approval required before any posting"
                                if kind == "video" else "delivered to team outbox")
    summary = (f"# Crew task {task_id}\n\nGoal: {goal}\nStatus: done (reviewer APPROVE)\n"
               f"Workers: {len(packet['workers'])} cursors\nClassification: {packet['classification']}\n\nOutputs are in {outbox}\n")
    (folder / "summary.md").write_text(summary, encoding="utf-8")
    (outbox / "summary.md").write_text(summary, encoding="utf-8")
    _save_json(folder, {k: v for k, v in packet.items() if not k.startswith("_")})
    traces.append({"team": task_id, "stage": "archivist", "ok": True, "outbox": str(outbox), "workers": len(packet["workers"])})
    return {"ok": True, "status": "done", "task_id": task_id, "folder": str(folder), "outbox": str(outbox),
            "verdict": "APPROVE", "workers": packet["workers"]}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="jarvis.team", description="Run Jarvis's multi-agent team on one goal.")
    ap.add_argument("goal", help="what the team should achieve, in one sentence")
    ap.add_argument("--kind", default="general", choices=KINDS)
    ap.add_argument("--dry-run", action="store_true", help="write the task packet and stage plan, call no agent")
    ap.add_argument("--resume", default=None, help="resume a paused task id, reusing its finished stages")
    args = ap.parse_args(argv)
    result = run_task(args.goal, args.kind, dry_run=args.dry_run, resume=args.resume)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
