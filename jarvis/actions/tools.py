"""Everything Jarvis can do. Each tool is one small function with a risk level."""
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from .. import platform
from . import events
from ..brain import brain
from ..core import config
from ..core.errors import ToolError  # noqa: F401  (tools.ToolError is used everywhere)
from ..memory import memory
from ..memory import notes as note_store
from ..scheduling import reminders

HOME = Path.home()

TOOLS = {}


def tool(name, doc, risk="safe", describe=None, skip=None):
    def wrap(fn):
        TOOLS[name] = {"fn": fn, "doc": name + ": " + doc, "risk": risk,
                       "describe": describe, "skip": skip}
        return fn
    return wrap


# trigger words per tool: a new tool needs one entry here. Words match the start of a word in the sentence.
TRIGGERS = {
    "hermes_info": "hermes",
    "start_call": "call start phone talk voice hands free lets talk conversation practice",
    "end_call": "end hang up call stop",
    "set_mood": "mood talk speak sound be excited calm stern playful upbeat serious normal",
    "team_task": "team multiagent agents squad crew agents team",
    "ask_agent": "ask codex grok claude opencode ollama hermes shortcut directly",
    "dispatch_task": "dispatch automatically assign handle team goal auto sort video reel",
    "team_health": "health engines ready models status agents",
    "higgsfield_job": "higgsfield cinematic video generation credits",
    "make_image": "image picture draw poster thumbnail logo wallpaper",
    "ascii_art": "ascii text art",
    "ascii_video": "ascii video animation animated",
    "make_animation": "animation animate cartoon video reel shorts movie film",
    "browse_agent": "browser web online agent website amazon compare multi step task",
    "next_class": "class classes lecture timetable next",
    "today_schedule": "schedule timetable classes today lectures",
    "whats_due": "due deadline deadlines assignment submit week",
    "add_deadline": "deadline due submit add assignment exam",
    "add_class": "class lecture timetable add",
    "add_task": "task tasks todo add",
    "list_tasks": "tasks task todo list",
    "task_done": "task done finished complete",
    "clear_done_tasks": "tasks done clear finished",
    "open_holo": "holo hologram viewer open start",
    "show_model": "show hologram holo model display view",
    "reset_holo": "reset hologram holo view",
    "close_holo": "close hologram holo viewer stop",
    "make_model": "model design 3d stl openscad print make create bracket stand holder case",
    "revise_model": "model taller shorter wider thicker thinner longer hole holes add change revise bigger smaller",
    "prepare_print": "print slicer approve approved prepare",
    "make_website": "website web site page landing build make create hackathon",
    "preview_site": "preview serve site website",
    "stop_preview": "preview stop site website",
    "export_site": "export zip site website github netlify",
    "list_folder": "list folder files pictures photos documents downloads contents sorted",
    "open_file": "open file picture photo document pdf first second third fourth fifth last",
    "read_text_file": "read file text contents notes txt",
    "describe_image": "image picture photo describe",
    "desktop_click": "click screen desktop mouse pixel coordinate",
    "desktop_type": "type keyboard write text into screen window",
    "desktop_key": "press key hotkey shortcut keyboard",
    "focus_window": "focus window bring front switch to window",
    "wiki_answer": "wikipedia wiki offline encyclopedia",
    "quiz_from_notes": "quiz test notes pdf syllabus questions",
    "review_due": "review revise due questions cards",
    "weak_note_topics": "weak topics notes quiz wrong",
    "show_alerts": "alerts alert failures errors failed",
    "clear_alerts": "alerts alert clear",
    "recall_memory": "remember recall memory memories",
    "show_memory": "memory memories remember",
    "crowd_mode": "crowd noisy mode",
    "time_date": "time date day today clock",
    "battery": "battery charge charging",
    "system_status": "system status memory ram cpu processor temperature laptop computer",
    "set_volume": "volume sound louder quieter loud quiet",
    "volume_up": "volume sound louder up raise increase",
    "volume_down": "volume sound quieter down lower decrease reduce",
    "mute": "mute silence",
    "unmute": "unmute restore sound volume",
    "screenshot": "screenshot screen grab capture",
    "lock_screen": "lock",
    "set_reminder": "remind reminder every minutes hours tomorrow tonight alarm",
    "cancel_reminder": "cancel stop reminder reminders repeating",
    "list_reminders": "reminders pending list",
    "clear_reminders": "clear delete reminders",
    "take_note": "note write jot",
    "read_notes": "note notes noted read",
    "list_notes": "notes list topics",
    "search_notes": "notes search",
    "search_docs": "notes note search pdf wrote write written documents look find",
    "reindex_notes": "reindex index notes",
    "append_to_note": "add append note update notes",
    "delete_note": "delete remove note notes",
    "find_file": "find file where locate",
    "ask_about_file": "file document pdf says about",
    "read_aloud_file": "read aloud file text",
    "web_search": "search google look browse",
    "live_answer": "weather forecast temperature news headlines score scores price prices stock stocks bitcoin latest today",
    "draft_text": "draft email letter write compose message application",
    "build_project": "build create make write code script program website web app html page project interface ui design",
    "edit_file": "edit change modify update add file code",
    "find_bugs": "bugs bug debug fix error check code file",
    "run_project": "run execute start program project code",
    "browse_open": "browse website site open go page",
    "browse_search": "search google youtube github browser",
    "browse_click": "click link button page browser",
    "browse_type": "type enter box field browser",
    "browse_scroll": "scroll page",
    "browse_read": "read page article summarise website",
    "browse_external": "open normal browser external",
    "browse_back": "back page browser",
    "new_tab": "new tab browser",
    "close_tab": "close tab browser",
    "browse_screenshot": "screenshot page browser",
    "stop_project": "stop kill server app project",
    "fix_last_error": "fix error last project code",
    "add_feature": "add feature project app",
    "explain_file": "explain file code does",
    "git_init_project": "git init repository project",
    "install_deps": "install packages dependencies",
    "remember": "remember note save",
    "snooze_reminder": "snooze again later tonight",
    "stop_repeating": "stop repeating",
    "move_reminder": "move reminder time",
    "morning_briefing": "morning briefing day today digest",
    "list_routines": "routines routine list scheduled",
    "add_routine": "routine add schedule nightly daily",
    "run_routine": "routine run now triage reindex",
    "calendar_today": "calendar schedule events meeting meetings agenda tomorrow",
    "draft_reply": "draft reply respond email answer",
    "add_job": "job jobs add track tracker application",
    "update_job": "job update interview offer rejected applied saved",
    "jobs_this_week": "jobs applied apply week",
    "jobs_follow_up": "jobs follow followup need",
    "analyse_job": "analyse analyze job posting description fit",
    "draft_followup": "draft follow followup email job company",
    "draft_cover_letter": "draft cover letter job",
    "job_mail_updates": "job updates mail tracker apply",
    "practice_interview": "interview practice mock",
    "interview_weak_areas": "interview weak areas",
    "run_diagnostics": "diagnostics diagnose doctor health check",
    "show_failures": "failures failed failure wrong mistakes",
    "which_model": "model brain using offline",
    "run_benchmark": "benchmark speed latency",
    "add_watch": "watch monitor changes change",
    "list_watches": "watches watching list",
    "pause_watch": "pause watch",
    "resume_watch": "resume watch",
    "remove_watch": "remove stop watch",
    "check_email": "email emails mail inbox unread gmail",
    "check_spam": "spam junk email emails mail",
    "open_email": "open email inbox gmail mail",
    "rate_sender": "important sender email",
    "guard_switch": "distraction guard turn",
    "focus_mode": "focus mode study",
    "take_break": "break leave alone",
    "screen_time": "screen time spend",
    "forget": "forget",
    "what_do_you_know": "know remember about",
    "recall_day": "talk talked discuss yesterday conversation",
    "suspend": "suspend sleep",
    "shutdown": "shutdown shut power off",
    "restart": "restart reboot",
    "open_app": "open launch start app",
    "open_folder": "open folder downloads documents pictures videos music desktop projects",
    "play_media": "play song music video youtube listen",
    "play_next": "next another different skip",
    "media": "pause resume next previous skip song track",
    "message_contact": "message send text whatsapp tell mom",
    "send_screenshot": "send screenshot whatsapp",
    "describe_screen": "screen see look showing",
    "read_screen": "screen read text ocr onscreen",
    "read_clipboard": "clipboard copied copy paste",
    "summarise_file": "summarise summarize summary pdf file document read synopsis",
    "research": "research find out news latest hackathon search events",
    "open_url": "open link url website page",
    "translate": "translate translation hindi kannada marathi tamil telugu spanish french german",
    "debug_clipboard": "explain error debug code clipboard fix bug",
    "send_to_device": "send phone laptop handoff share",
    "clip_monitor_switch": "clipboard monitor watcher",
    "research_topic": "research topic sources cited find out about",
    "open_sources": "sources links show open",
    "help_topic": "help how need topic understand learn",
    "capabilities": "features abilities capable",
    "open_palette": "palette command box",
    "close_app": "close quit exit app window",
    "switch_app": "switch focus window app",
    "minimise_window": "minimise minimize window hide",
    "open_path": "open file folder document pdf",
    "brightness": "brightness brighter dim dimmer screen",
    "open_site": "open website site go",
    "change_voice": "voice change male female british accent",
    "what_voice": "voice using",
    "list_voices": "voices installed",
    "player_control": "pause resume stop playing louder quieter forward back skip",
    "proactive_level": "chattier quieter talk more less",
    "proactive_quiet": "stop talking quiet hours",
    "set_language": "listen reply language hindi kannada english",
    "start_focus": "start focus pomodoro timer minutes",
    "start_break": "break pomodoro rest",
    "stop_focus": "stop focus timer pomodoro",
    "focus_left": "left remaining focus timer",
    "good_morning": "morning",
    "quick_note": "note inbox quick",
    "change_theme": "theme colour color change next random",
    "jarvis_stats": "stats statistics pass rate tokens usage",
    "quiz_me": "quiz question test dsa arrays trees graphs lists dp",
    "teach_me": "teach explain learn lesson",
    "study_progress": "weak topics progress study quiz",
    "roadmap_next": "roadmap next plan",
    "roadmap_done": "roadmap mark done finished complete",
    "log_today": "log today check checkin sleep walk",
    "week_summary": "week weekly summary how",
}
ALWAYS = set()
MAX_TOOLS = 3
MAX_DOC = 200
SMALL_TALK = ("hey", "hi", "hello", "good morning", "good afternoon", "good evening", "good night", "thanks", "thank you",
              "how are you", "how s it going", "how are things", "what s up", "who are you", "what is your name",
              "what s your name", "can you hear me", "do you hear me", "are you there", "are you awake",
              "are you listening", "bye", "goodbye", "nice", "cool", "great", "awesome", "tell me a joke",
              "i m bored", "i m tired", "i m stressed", "i m sad", "i m happy")


COMPLAINT = re.compile(r"^(?:no+ |nope |hey |wait |but )*(?:i (?:did not|didnt|didn t|never|don t|dont|do not|wasn t|was not) (?:ask|say|want|mean|tell)|"
                       r"(?:that|this|it) (?:is|s|was|wasn t|was not) (?:not|wrong|nonsense)|that s not|not what i|i (?:said|meant|asked for)|"
                       r"why (?:did|are|would) you|you (?:didn t|did not|are|re|got it) (?:wrong|not|misheard|mistaken)|you misheard|stop (?:saying|doing))\b")


def small_talk(text):
    """Greetings and chit-chat, and also a complaint about the last answer ("i didnt ask time"), which is conversation and never a request for a tool."""
    t = " ".join(re.findall(r"[a-z0-9]+", str(text).lower()))
    if len(t.split()) <= 14 and COMPLAINT.match(t):
        return True
    return len(t.split()) <= 8 and any(t == p or t.startswith(p + " ") for p in SMALL_TALK)


def pick_tools(text):
    """Names of the tools worth showing the brain for this sentence. Empty means plain conversation."""
    if small_talk(text):
        return []
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    from ..voice import voice
    answering = voice.LAST[0].rstrip().endswith("?")
    if len(words) <= 6 and brain.RECENT and answering:
        # a short answer such as "seven pm" belongs to the sentence before it, but only when Jarvis asked something
        words += re.findall(r"[a-z0-9]+", brain.RECENT[-1].lower())
    score = {}
    for name, trig in TRIGGERS.items():
        if name not in TOOLS:
            continue
        hits = sum(1 for t in trig.split() if any(w == t or (len(t) > 4 and w.startswith(t)) for w in words))
        if hits:
            score[name] = hits
    if not score:
        return []
    last = brain.LAST_ACTION[0]
    if answering and last in TOOLS:
        score.setdefault(last, 1)
    always = [n for n in sorted(ALWAYS) if n in TOOLS]
    ranked = [n for n in sorted(score, key=lambda n: -score[n]) if n not in always][:MAX_TOOLS - len(always)]
    return ranked + always


CATEGORIES = {
    "files": ("list_folder", "find_file", "open_file", "read_text_file", "describe_image", "summarise_file"),
    "media and volume": ("play_media", "player_control", "set_volume", "mute"),
    "reminders, tasks and notes": ("set_reminder", "add_task", "take_note", "search_docs"),
    "memory": ("recall_memory", "remember", "forget"),
    "schedule": ("next_class", "calendar_today", "whats_due"),
    "email": ("check_email", "draft_reply"),
    "web and research": ("live_answer", "research_topic", "web_search", "wiki_answer"),
    "browser control": ("browse_agent", "browse_open"),
    "coding": ("build_project", "make_website"),
    "agent team": ("team_task", "ask_agent", "dispatch_task", "team_health", "higgsfield_job"),
    "creative": ("make_image", "ascii_art", "ascii_video", "make_animation"),
    "3d models": ("make_model", "revise_model", "prepare_print", "show_model", "open_holo"),
    "study": ("quiz_me", "quiz_from_notes", "review_due"),
    "system": ("system_status", "battery", "lock_screen", "open_app"),
    "screen": ("describe_screen", "read_screen", "screenshot", "read_clipboard"),
    "phone": ("send_to_device",),
    "translation": ("translate",),
}


def categories():
    """The names of the tool groups that have at least one registered tool, with email only when a mailbox is set up."""
    out = []
    for name, tool_names in CATEGORIES.items():
        if any(t in TOOLS for t in tool_names) and (name != "email" or (config.get("GMAIL_ADDRESS") and config.get("GMAIL_APP_PASSWORD"))):
            out.append(name)
    return out


def rank_tools(text, n=6):
    """The n tools most likely to matter for a sentence, by trigger words, then by words in the tool's own name and description. Empty for small talk."""
    if small_talk(text):
        return []
    words = set(re.findall(r"[a-z0-9]+", str(text).lower()))
    score = {}
    for name, trig in TRIGGERS.items():
        if name in TOOLS:
            hits = sum(1 for t in trig.split() if any(w == t or (len(t) > 4 and w.startswith(t)) for w in words))
            if hits:
                score[name] = float(hits)
    if not score:
        return []
    for name in score:
        own = set(re.findall(r"[a-z]{4,}", name.replace("_", " ") + " " + TOOLS[name]["doc"].split(" - ", 1)[-1].lower()))
        score[name] += 0.3 * len(own & words)
    return sorted(score, key=lambda k: (-score[k], k))[:n]


def _short(doc):
    return doc if len(doc) <= MAX_DOC else doc[:MAX_DOC].rsplit(" ", 1)[0]


def prompt(names):
    lines = ["- " + _short(TOOLS[n]["doc"]) for n in names]
    lines += ['- ask: a needed detail is missing, or you want to ask the user something back; put the question in "say"',
              '- chat: answer a question or just talk, in two to four short sentences in "say"',
              '- none: the text is noise or not meant for you']
    return "\n".join(lines)


def _launch(cmd):
    if shutil.which(cmd[0]) is None:
        raise ToolError(f"{cmd[0]} is not installed.")
    subprocess.Popen(cmd, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _browser(url):
    pref = config.get("BROWSER") or config.get("JARVIS_BROWSER") or "google-chrome"
    if shutil.which(pref):
        _launch([pref, url])
    else:
        platform.open_target(url)


_STOP = {"the", "a", "an", "to", "of", "on", "in", "at", "and", "or", "my", "me", "you", "your", "i",
         "is", "it", "for", "please", "can", "could", "would", "will", "play", "send", "message",
         "say", "tell", "from", "by", "with", "some", "song", "songs", "music", "video", "videos",
         "youtube", "whatsapp", "that", "this", "her", "him", "his", "she", "he", "we", "us", "so"}


def heard_recently(text):
    """True if at least one meaningful word of text was actually said by the user."""
    said = set(re.findall(r"[a-z0-9]+", " ".join(brain.RECENT).lower()))
    words = [w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if w not in _STOP and len(w) > 1]
    return (not words) or any(w in said for w in words)


def stamped_name(text, fallback, ext):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40] or fallback
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{slug}{ext}"


def read_battery():
    for d in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            return int((d / "capacity").read_text(encoding="utf-8")), (d / "status").read_text(encoding="utf-8").strip().lower()
        except (OSError, ValueError):
            continue
    return None, ""


# ---------- system ----------
@tool("time_date", 'args {"what": "time or date"} - say the current time or date')
def time_date(args):
    now = datetime.now()
    if str(args.get("what", "time")).lower().startswith("date"):
        return f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."
    return f"It is {now.strftime('%I:%M %p').lstrip('0')}."


@tool("battery", "args {} - tell the battery level")
def battery(args):
    pct, status = read_battery()
    if pct is None:
        raise ToolError("I could not read the battery.")
    return f"Battery is at {pct} percent and {status}."


def cpu_temp():
    import psutil
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    for chip in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "acpitz"):
        for t in temps.get(chip, []):
            if t.current and t.current > 0:
                return t.current
    return None


@tool("system_status", "args {} - battery, charging, memory, processor load and temperature")
def system_status(args):
    import psutil
    parts = []
    pct, status = read_battery()
    if pct is not None:
        parts.append(f"Battery {pct} percent, {status}")
    mem = psutil.virtual_memory()
    parts.append(f"memory {mem.used / 2**30:.1f} of {mem.total / 2**30:.1f} gigabytes in use")
    load = f"processor at {psutil.cpu_percent(interval=0.3):.0f} percent"
    temp = cpu_temp()
    parts.append(load + (f" and {temp:.0f} degrees" if temp else ""))
    line = ", ".join(parts) + "."
    return line[0].upper() + line[1:]


@tool("set_volume", 'args {"percent": 0 to 100}')
def set_volume(args):
    try:
        n = max(0, min(100, int(float(args.get("percent")))))
    except (TypeError, ValueError):
        raise ToolError("What volume level do you want?")
    platform.volume_set(n)
    return f"Volume {n} percent."


def _step(args):
    try:
        return max(1, min(100, int(float(args.get("by", 10)))))
    except (TypeError, ValueError):
        return 10


@tool("volume_up", 'args {} to raise the volume a little, or {"by": percent} to raise it by that much')
def volume_up(args):
    platform.volume_change(_step(args))
    return "Louder."


@tool("volume_down", 'args {} to lower the volume a little, or {"by": percent} to lower it by that much')
def volume_down(args):
    platform.volume_change(-_step(args))
    return "Quieter."


_before_mute = [None]


def get_volume():
    return platform.volume_get()


@tool("mute", "args {} - mute the laptop sound, remembering the volume level")
def mute(args):
    level = get_volume()
    if level:
        _before_mute[0] = level
    platform.volume_set(0)
    return "Muted."


@tool("unmute", "args {} - unmute the laptop sound, or restore the volume to where it was before muting")
def unmute(args):
    level = _before_mute[0]
    if level is None:
        level = get_volume() or 40
    platform.unmute()
    platform.volume_set(level)
    _before_mute[0] = None
    return f"Sound is back at {level} percent."


@tool("screenshot", "args {} - take a screenshot of the whole screen")
def screenshot(args):
    folder = HOME / "Pictures"
    folder.mkdir(exist_ok=True)
    capture_screen(folder / datetime.now().strftime("shot-%Y%m%d-%H%M%S.png"))
    return "Screenshot saved in your Pictures folder."


def capture_screen(path):
    platform.capture_screen(path)


@tool("lock_screen", "args {} - lock the screen")
def lock_screen(args):
    platform.lock_screen()
    return "Locking the screen."


# ---------- reminders and notes ----------
@tool("set_reminder", 'args {"task": "<short phrase>", "when": "YYYY-MM-DD HH:MM"} in 24-hour local time; for in ten minutes use "in_seconds": <number> instead of when; for a repeating one add "every_minutes": <number>, and when or in_seconds only if the user said when it starts')
def set_reminder(args):
    task = str(args.get("task", "")).strip() or "reminder"
    when = None
    every = None
    try:
        mins = float(args.get("every_minutes"))
        if 1 <= mins <= 7 * 1440:
            every = int(mins * 60)
    except (TypeError, ValueError):
        pass
    if every and not args.get("in_seconds") and not str(args.get("when", "")).strip():
        when = datetime.now() + timedelta(seconds=every)
    try:
        secs = float(args.get("in_seconds"))
        if 0 < secs <= 30 * 86400:
            when = datetime.now() + timedelta(seconds=secs)
    except (TypeError, ValueError):
        pass
    raw = str(args.get("when", "")).strip()
    if when is None and raw:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
            try:
                when = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        if when is None:
            import dateparser
            when = dateparser.parse(raw, settings={"PREFER_DATES_FROM": "future"})
    if when is None:
        print(f"  (could not read the reminder time: {args})")
        raise ToolError("I could not work out the time. When should I remind you?")
    if when <= datetime.now():
        raise ToolError("That time has already passed.")
    reminders.add(task, when, every)
    if every:
        return f"Okay. I will remind you to {task} {reminders.interval(every)}, starting {reminders.friendly(when)}."
    return f"Okay. Reminder to {task}, {reminders.friendly(when)}."


@tool("cancel_reminder", 'args {"task": "<a word or two from the reminder>"} - stop one reminder, including a repeating one')
def cancel_reminder(args):
    task = str(args.get("task", "")).strip()
    if not task:
        raise ToolError("Which reminder should I stop?")
    n = reminders.cancel(task)
    if not n:
        raise ToolError(f"I could not find a reminder about {task}.")
    return f"Stopped the {task} reminder." if n == 1 else f"Stopped {n} reminders about {task}."


@tool("list_reminders", "args {} - read out the pending reminders")
def list_reminders(args):
    return reminders.describe()


@tool("clear_reminders", "args {} - delete all pending reminders")
def clear_reminders(args):
    reminders.clear()
    return "Cleared your pending reminders."


# ---------- web ----------
@tool("web_search", 'args {"query": "..."} - open a web search in the browser')
def web_search(args):
    q = str(args.get("query", "")).strip()
    if not q:
        raise ToolError("What should I search for?")
    _browser("https://duckduckgo.com/?q=" + quote(q))
    return f"Searching for {q}."


# ---------- writing and code ----------
@tool("draft_text", 'args {"title": "<2 to 4 words>", "text": "<the full draft>", "to_notes": true only if asked to save it in notes} - write an email or message draft for the user to review; never sends anything')
def draft_text(args):
    text = str(args.get("text", "")).strip()
    if not text:
        raise ToolError("There was nothing to draft.")
    title = str(args.get("title") or "draft")
    if args.get("to_notes") in (True, "true", "yes") or "in my notes" in " ".join(brain.RECENT).lower():
        note_store.save(title, text[:6000])
        print("\n" + text + "\n")
        events.emit("sys", text)
        return f"I wrote the draft and saved it in your notes under {title}."
    folder = HOME / "Documents" / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stamped_name(args.get("title", "draft"), "draft", ".txt")).write_text(text[:6000] + "\n", encoding="utf-8")
    print("\n" + text + "\n")
    events.emit("sys", text)
    copied = platform.clipboard_write(text)
    return "I wrote the draft and saved it in your drafts folder" + (" and copied it to the clipboard." if copied else ".")


# ---------- memory ----------
@tool("remember", 'args {"fact": "short statement", "key": "<two word label>"} - keep a lasting fact about the user for later; never the user\'s own name. A relative\'s or friend\'s name is fine, say who they are')
def remember(args):
    kind, message = memory.remember(args.get("fact"), args.get("key") or "")
    if kind == "reject" and not str(args.get("fact") or "").strip():
        raise ToolError(message)
    return message


# ---------- power ----------
def _power_desc(verb):
    return lambda args: f"I will {verb}."


@tool("suspend", "args {} - suspend the laptop", risk="confirm", describe=_power_desc("suspend the laptop"))
def suspend(args):
    platform.power("suspend")
    return "Suspending."


@tool("shutdown", "args {} - power the laptop off", risk="confirm", describe=_power_desc("shut the laptop down"))
def shutdown(args):
    platform.power("poweroff")
    return "Shutting down."


@tool("restart", "args {} - restart the laptop", risk="confirm", describe=_power_desc("restart the laptop"))
def restart(args):
    platform.power("reboot")
    return "Restarting."


# these modules register their tools on import, so they must load after the registry above
from . import (apps, briefing, browser, call_tools, capabilities, clipwatch, coder, creative_tools, debug, diag_tools, documents, file_tools, focus_tools, guard_tools, handoff, holo_tools, job_tools, listen_tools, mail, media, messaging,  # noqa: E402,F401
               modeler, mood_tools, notes, notes_quiz, palette_tools, play, planner_tools, proactive_tools, rag_tools, recall, ref_tools, reminder_tools, routine_tools, screen, stats, study, theme_tools, team_tools, translate, voice_tools, watches, web_agent, webproject)
from ..research import live, research, topic, wiki  # noqa: E402,F401
