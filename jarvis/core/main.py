"""Jarvis: puts the ears, the brain, the tools and the voice together."""
import atexit
import difflib
import json
import re
import signal
import sys
import threading
import time
from datetime import datetime, timedelta

from ..actions import apps, browser, events, web_agent, capabilities, clipwatch, coder, files, mail, modeler, mpvctl, play, procs, study, tools
from ..brain import advanced, agent, brain, companion
from . import config, refs, state, thinking
from .errors import Ask
from .. import holo, telegram, traces
from ..research import live as research_live, topic as research_topic, wiki as research_wiki
from ..jobs import interview
from ..routines import find as routines_find, runner as routine_runner
from ..memory import facts, memory, rag, threads
from ..scheduling import digest, guard, monitor, pomodoro, proactive, reminders
from ..voice import call, dictate, filler, ptt, stream as voice_stream, voice

PENDING = {}
REMOTE = threading.local()  # .gate is set while a command from the phone runs (see telegram.Gate)
SLOW = re.compile(r"\b(and|then|also|after|before|remind|reminder|draft|email|write|note|find|search|"
                  r"research|create|shut|shutdown|restart|suspend|play|pause|message|send)\b")
MUTE = re.compile(r"(?:please )?mute(?: the| my)?(?: sound| volume| audio| laptop| speakers)?(?: please)?")
UNMUTE = re.compile(r"(?:please )?(?:unmute(?: the| my)?(?: sound| volume| audio| laptop| speakers)?"
                    r"|(?:restore|bring back) (?:the |my )?(?:sound|volume|audio))(?: please)?")
UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
        "eighty": 80, "ninety": 90}


def find_number(text):
    m = re.search(r"\b(\d{1,3})\b", text)
    if m:
        return min(int(m.group(1)), 100)
    total, found = 0, False
    for tok in text.split():
        if tok in UNITS:
            total += UNITS[tok]
            found = True
        elif tok in TENS:
            total += TENS[tok]
            found = True
        elif tok == "hundred":
            total = max(total, 1) * 100
            found = True
    return min(total, 100) if found else None


NUMW = "|".join(list(UNITS) + list(TENS))
COUNT = rf"(?:\d+|an?|(?:{NUMW})(?: (?:{NUMW}))?)"
UNIT = r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)"


def count(word):
    word = word.lower()
    if word.isdigit():
        return int(word)
    if word in ("a", "an"):
        return 1
    return sum(UNITS.get(w) or TENS.get(w) or 0 for w in word.split())


def seconds(num, unit):
    return count(num) * (1 if unit.lower().startswith("sec") else 3600 if unit.lower().startswith("h") else 60)


def clock(hour, minute, ampm, tomorrow=False):
    """'YYYY-MM-DD HH:MM' for the next time it is hour:minute; None when am or pm is needed and missing."""
    h, mi = int(hour), int(minute or 0)
    if ampm:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ampm.lower() == "pm" else 0)
    elif 0 < h <= 12:
        return None
    if h > 23 or mi > 59:
        return None
    due = datetime.now().replace(hour=h, minute=mi, second=0, microsecond=0)
    if tomorrow or due <= datetime.now():
        due += timedelta(days=1)
    return due.strftime("%Y-%m-%d %H:%M")


def remind_at(m):
    when = clock(m.group(2), m.group(3), m.group(4), bool(m.group(5)))
    return {"task": m.group(1), "when": when} if when else None


LAUNCH = {"open_app", "open_folder", "play_media", "open_url", "web_search"}
_recent = {}




AGENTS = {
    "coder": ("build_project", "run_project", "fix_last_error", "add_feature", "edit_file", "find_bugs", "explain_file", "git_init_project",
              "install_deps", "apply_edit", "make_website", "preview_site", "stop_preview", "export_site"),
    "research": ("research", "research_topic", "help_topic", "open_sources"),
    "notes": ("search_docs", "reindex_notes", "take_note", "quick_note", "read_notes", "append_to_note", "summarise_file", "ask_about_file", "search_notes"),
    "study": ("quiz_from_notes", "review_due", "weak_note_topics", "quiz_me", "teach_me", "study_progress", "roadmap_next", "roadmap_done", "log_today", "week_summary"),
}


def agent_of(action):
    if action.startswith("browse") or action in ("new_tab", "close_tab", "confirm_download"):
        return "browser"
    return next((g for g, names in AGENTS.items() if action in names), "")


def do_tool(action, args, spoken=""):
    if action in LAUNCH:
        key = (action, json.dumps({k: v for k, v in args.items() if not str(k).startswith("_")},
                                  sort_keys=True, default=str))
        if time.time() - _recent.get(key, 0.0) < 20:
            voice.say("That one is already open.")
            return
        _recent[key] = time.time()
    gate = getattr(REMOTE, "gate", None)
    if gate and gate.blocked(action):
        voice.say(gate.blocked(action))
        return
    group = agent_of(action)
    events.agent_start(group)
    traces.note(tool=action)
    chip = action.replace("_", " ")
    try:
        result = tools.TOOLS[action]["fn"](args)
    except tools.ToolError as e:
        traces.fail(str(e), tool=action)
        events.emit("tool", f"{chip}: failed")
        voice.say(str(e))
        return
    except Exception as e:
        print(f"  (tool failed: {type(e).__name__})")
        traces.fail("tool crashed: " + type(e).__name__, tool=action)
        events.emit("tool", f"{chip}: failed")
        voice.say("Oops, that did not work. Something broke on my side.")
        return
    finally:
        events.agent_end(group)
    events.emit("tool", f"{chip}: done")
    voice.say(result or spoken or "Done.")


def run_tool(action, args, spoken):
    t = tools.TOOLS[action]
    gate = getattr(REMOTE, "gate", None)
    if gate and t["risk"] == "confirm":
        if gate.blocked(action):
            voice.say(gate.blocked(action))
            return
        try:
            voice.say(gate.ask(action, args, t["describe"](args)))
        except tools.ToolError as e:
            voice.say(str(e))
        return
    if t["risk"] == "confirm":
        skip = False
        if t["skip"]:
            try:
                skip = bool(t["skip"](args))
            except Exception:
                skip = False
        if not skip:
            try:
                question = t["describe"](args)
            except tools.ToolError as e:
                voice.say(str(e))
                return
            PENDING.clear()
            PENDING.update({"action": action, "args": args, "until": time.time() + 60})
            _log_confirm(action, "asked")
            if action in IRREVERSIBLE:
                voice.say(question + f" This cannot be undone. Say yes, {IRREVERSIBLE[action][0]}, to go ahead, or no.")
            else:
                voice.say(question + " Say yes or no.")
            return
    do_tool(action, args, spoken)


YES_WORDS = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "proceed"}
NO_START = {"no", "nope", "cancel", "stop", "never", "abort"}
EXTRA_FILLER = YES_WORDS | {"go", "ahead", "do", "it", "please", "sir", "save", "this", "that", "as", "a", "note", "the", "jarvis"}
_last_confirm = [0.0]
# Actions that cannot be taken back. A bare "yes" is not enough for these: the answer must also name the action (any of the words), so a stray
# "yes" or a misheard word cannot trigger them. The first word is the one Jarvis suggests.
IRREVERSIBLE = {
    "shutdown": ("shut down", "shut", "shutdown", "power"), "restart": ("restart", "reboot"), "delete_note": ("delete", "remove"),
    "forget": ("forget", "delete", "remove"), "message_contact": ("send", "message"), "send_screenshot": ("send", "screenshot"),
    "browse_click": ("click", "submit", "buy", "pay", "order", "place", "send", "delete"),
}


def _log_confirm(action, outcome):
    """Every confirmation asked, given, refused or left to expire is logged with the tool name only; the arguments may hold names or message text."""
    print(f"  (confirmation {outcome}: {action})")
    traces.note(confirm=f"{action}:{outcome}")
    events.emit("sys", f"confirmation {outcome}: {action}")


def _verdict(words):
    if not words:
        return None
    if words[0] in NO_START or words[:2] in (["don", "t"], ["do", "not"]) or "cancel" in words[:4]:
        return "no"
    head = words[:4]
    if set(head) & YES_WORDS or head[:2] == ["go", "ahead"] or (len(words) <= 6 and "ahead" in words):
        return "yes"
    return None


def check_pending(text):
    """True if this sentence answered a pending yes or no question. A yes or no uses the question up. Text that is neither leaves the question open
    until it times out (a cough, a misheard word or a new command must not cancel it, and must not confirm it). An irreversible action needs the
    action named in the yes."""
    if not PENDING or getattr(REMOTE, "gate", None):
        return False
    if time.time() > PENDING["until"]:
        _log_confirm(PENDING.get("action", "?"), "expired")
        PENDING.clear()
        return False
    words = re.findall(r"[a-z]+", text.lower())
    verdict = _verdict(words)
    action, args = PENDING["action"], PENDING["args"]
    verb = str(action).split("_")[0]
    if verdict is None and verb and verb in words[:3] and not set(words) - {verb, "it", "this", "that", "window", "the", "please", "now", "do"}:
        verdict = "yes"
    if verdict is None:
        return False
    if verdict == "yes" and action in IRREVERSIBLE and not set(IRREVERSIBLE[action]) & set(words) and not any(w in " ".join(words) for w in IRREVERSIBLE[action]):
        PENDING["until"] = time.time() + 30
        _log_confirm(action, "needs the action named")
        voice.say(f"That cannot be undone, so say it with the action: yes, {IRREVERSIBLE[action][0]}. Or say no.")
        return True
    PENDING.clear()
    _last_confirm[0] = time.time()
    _log_confirm(action, "given" if verdict == "yes" else "refused")
    if verdict == "no":
        browser.forget_downloads()
        voice.say("Okay, cancelled.")
        return True
    if action == "advanced_confirm":
        advanced.replay(args["text"])
        _handle(args["text"], via_wake=False)
        return True
    do_tool(action, args)
    return True


def _waiting():
    return reminders.active() is not None


LANG_VERBS = ("speak", "talk", "reply", "respond", "answer", "write", "chat")


def _concept(rest):
    return re.sub(r"^\s*(?:of|about|:|-)\s*", "", rest or "").strip()


def _video_args(m):
    if re.search(r"\b(app|website|web ?page|player|editor|tool|gui|script)\b", m.group(0).lower()):
        return None
    return {"concept": _concept(m.group(1))}


DIRECT = [
    (re.compile(r"^(?:please )?(?:start|begin|open|make|let'?s (?:have|do)|let us (?:have|do)) (?:a |an )?(?:(english practice|practice|playful|casual) )?(?:voice |hands.?free )?(?:call|conversation mode)(?: with you| mode)?$", re.I),
     "start_call", lambda m: {"scenario": (m.group(1) or "").lower()}),
    (re.compile(r"^(?:please )?(?:end|stop|finish) (?:the |this |our )?(?:voice |hands.?free )?call$|^(?:please )?hang up$", re.I), "end_call", lambda m: {}),
    (re.compile(r"^(?:please )?(?:talk|speak|sound|be|get|go|voice)(?: more| a bit| a little)?(?: in a)? (calm|relaxed|upbeat|excited|happy|cheerful|stern|serious|strict|playful|cheeky|fun|normal|default|neutral)(?: mood| voice| tone)?$", re.I),
     "set_mood", lambda m: {"mood": m.group(1).lower()}),
    (re.compile(r"^(?:please )?(?:activate|run|open|make|create|generate)?\s*higgsfield\b(.*)$", re.I), "higgsfield_job",
     lambda m: {"prompt": m.group(0)}),
    (re.compile(r"^(?:please )?ask (codex|grok|claude|opencode|hermes|ollama) to (.+)$", re.I), "ask_agent",
     lambda m: {"agent": m.group(1).lower(), "goal": m.group(2)}),
    (re.compile(r"^(?:please )?(?:make|create|generate) (?:an? )?ascii (?:video|animation)(.*)$", re.I), "ascii_video",
     lambda m: {"text": _concept(m.group(1))}),
    (re.compile(r"^(?:please )?(?:draw|make|create|generate) (?:an? |the )?(?:image|picture|poster|thumbnail|logo|wallpaper)\b(.*)$", re.I), "make_image",
     lambda m: {"prompt": ("image" + (m.group(1) or "")).strip()}),
    (re.compile(r"^(?:please )?(?:make|create|generate) (?:an? )?(?:animation|video|reel|movie|short)\b(.*)$", re.I), "make_animation",
     _video_args),
    (re.compile(r"^(?:which|what) engines?\b.*$|^engines? (?:ready|status|health)\b.*$|^(?:please )?(?:how (?:to|do i|can i) (?:activate|start|run|enable|use)|(?:activate|start|run|enable) (?:the )?engines?)\b.*$", re.I), "team_health",
     lambda m: {}),
    (re.compile(r"^(?:please )?(?:(?:switch|change|go|swap) (?:over )?to|(?:use|enable|start|turn on|activate|open|launch|ask|is|are you using)) (?:the )?hermes"
                r"(?: agent| provider| brain| mode| fallback| on| enabled)?$", re.I), "hermes_info", lambda m: {}),
    (re.compile(r"^(?:please )?(?:(?:can you |could you |will you )?(?:speak|talk|reply|respond|answer|write|chat)(?: to me| back)? (?:in|using)|"
                r"(?:switch|change) (?:the |your )?(?:reply |response |answer )?(?:language )?to|(?:use|speak|reply|answer) only)"
                r" (hindi|kannada|english)(?: (?:from now on|please|only|now|again|always))*$", re.I),
     "set_language", lambda m: {"mode": "reply", "language": m.group(1).lower()}),
    (re.compile(r"^(?:please )?(hindi|kannada|english)(?: only| please)$|^(?:please )?(?:speak|talk)(?: to me)? (hindi|kannada|english)$", re.I),
     "set_language", lambda m: {"mode": "reply", "language": (m.group(1) or m.group(2)).lower()}),
    (re.compile(r"^(?:please )?(?:open|start|launch|turn on) (?:the )?(?:holo|hologram|holo ?gram viewer|holo viewer)$", re.I), "open_holo", lambda m: {}),
    (re.compile(r"^(?:please )?(?:close|stop|turn off|shut down|exit) (?:the )?(?:holo|hologram|holo viewer)$", re.I), "close_holo", lambda m: {}),
    (re.compile(r"^(?:please )?reset (?:the )?(?:holo|hologram|holo view|hologram view)$", re.I), "reset_holo", lambda m: {}),
    (re.compile(r"^(?:please )?(?:(?:open|show|view|display|load|put)(?: me)? (?:it|that|this)(?: up| again)?|(?:pull|bring) (?:it|that|this) up|"
                r"(?:view|show|open) (?:the )?model)(?: (?:on|in|with) (?:the )?(?:holo|hologram|holo ?gram viewer))?$", re.I),
     "open_last", lambda m: {"holo": bool(re.search(r"holo", m.group(0), re.I))}, lambda: refs.latest() is not None),
    (re.compile(r"^(?:please )?(?:show|display|put|open|load) (?:me )?(.+?)(?: (?:on|in) (?:the )?(?:holo|hologram|holo viewer))?$", re.I),
     "show_model", lambda m: {"name": m.group(1)} if holo.wants(m.group(1), "holo" in m.group(0).lower()) else None),
    (re.compile(r"^(.+)$"), "make_model", lambda m: modeler.take_answer(m.group(1)), modeler.asking),
    (re.compile(r"^(?:please )?(?:make|design|create|model) (?:me )?(?:a |an |the )?(?:3d|three d|three-d) (?:model|design)(?: of| for)? ?(.*)$|"
                r"^(?:please )?(?:design|model|3d model) (?:me )?(?:a |an )(.+)$", re.I),
     "make_model", lambda m: {"request": m.group(1) or m.group(2) or ""}),
    (re.compile(r"^(?:please )?(?:this is good|that is good|that's good|that looks good|looks good|this looks good|i approve|approved|it is approved|"
                r"(?:let's|lets|let us) print (?:it|this|that)|print (?:it|this|that)|ready to print|prepare (?:it )?for (?:print|printing)|open (?:it )?in the slicer|send (?:it )?to the slicer)$", re.I),
     "prepare_print", lambda m: {}, modeler.recent),
    (re.compile(r"^(?:please )?((?:make|set) (?:it|the (?:model|part)) .*?(?:taller|shorter|wider|narrower|thicker|thinner|longer|bigger|smaller|deeper|higher|lower).*|"
                r"make (?:it )?(?:\d+(?:\.\d+)? ?(?:mm|millimeters?|cm|centimeters?) )?(?:taller|shorter|wider|narrower|thicker|thinner|longer|bigger|smaller|deeper|higher|lower)(?: by .*)?|"
                r"add (?:a |an |two |three |four |some )?(?:\w+ )?(?:holes?|slots?|chamfers?|fillets?|rounded corners?|ribs?|lips?|feet|notch(?:es)?)(?: .*)?|"
                r"remove (?:the |a )?(?:\w+ )?(?:holes?|slots?|ribs?|lips?|feet|notch(?:es)?)(?: .*)?)$", re.I),
     "revise_model", lambda m: {"change": m.group(1)}, modeler.recent),
    (re.compile(r"^(?:please )?(?:use|open) (?:the |my )?browser to (.+)$|^(?:please )?(?:go online|search online|browse the web) and (.+)$|^(?:please )?do this (?:in|on) the browser:? (.+)$", re.I),
     "browse_agent", lambda m: {"goal": m.group(1) or m.group(2) or m.group(3)}),
    (re.compile(r"^(?:please )?what (?:do you|did you|have you) remember(?:ed)?(?: about)? (.+)$", re.I), "recall_memory",
     lambda m: {"topic": m.group(1)}),
    (re.compile(r"^(?:please )?show (?:me )?my memor(?:y|ies)$|^(?:please )?what (?:do you|have you) remember$", re.I), "show_memory", lambda m: {}),
    (re.compile(r"^(?:please )?forget (?:everything |all )?(?:about )?(.+)$", re.I), "forget",
     lambda m: {"what": m.group(1)} if m.group(1).lower() not in ("it", "that", "this", "me") and (facts.search(m.group(1), 1) or memory.find_facts(m.group(1), 1)) else None),
    (re.compile(r"^(?:please )?(?:turn |switch )?crowd mode (on|off)$|^(?:please )?(?:turn|switch) (on|off) crowd mode$", re.I),
     "crowd_mode", lambda m: {"on": (m.group(1) or m.group(2)).lower() == "on"}),
    (re.compile(r"^(?:please )?(?:look up|search wikipedia for|ask wikipedia(?: about)?|wikipedia|wiki|offline wiki) (.+)$", re.I), "wiki_answer", lambda m: {"query": m.group(1)}),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|what are|who is|who was|tell me about|explain) (?:an? |the )?(.+)$", re.I), "wiki_answer",
     lambda m: {"query": m.group(1)} if len(m.group(1).split()) <= 5 and not research_live.is_live(m.group(1)) else None, lambda: config.offline() and research_wiki.ready()),
    (re.compile(r"^(.+)$"), "play_media", lambda m: play.answer(m.group(1)), play.asking),
    (re.compile(r"^(.+)$"), "live_answer", lambda m: {"query": m.group(1)} if research_live.is_live(m.group(1)) else None),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|whats|is there anything|anything) (?:important|urgent|new)(?: in| on)? (?:my )?(?:e-?mail|mail|inbox)s?$", re.I),
     "check_email", lambda m: {}),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|whats|when(?:'| i)?s|when is) (?:my |the )?next class$|^next class$|^(?:what|which) class (?:do i have |is )?next$", re.I),
     "next_class", lambda m: {}),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|whats|show me|read) (?:my )?(?:today(?:'| i)?s|today s) (?:schedule|classes|timetable)$|"
                r"^(?:please )?(?:what(?:'| i)?s|what is|whats) (?:my )?(?:schedule|classes|timetable)(?: for)? today$|^what classes do i have(?: today)?$|"
                r"^(?:please )?(?:what(?:'| i)?s|what is|whats|show me) (?:my )?timetable$", re.I), "today_schedule", lambda m: {}),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|whats|what do i have) due(?: this week| soon| today)?$|^(?:please )?(?:show|list|read)(?: me)?(?: my| the)? deadlines$|"
                r"^(?:any|my) deadlines(?: this week)?$", re.I), "whats_due", lambda m: {}),
    (re.compile(r"^(?:please )?add (?:a )?deadline:? (.+?) (?:on|for|by|due) (.+)$", re.I), "add_deadline", lambda m: {"item": m.group(1), "on": m.group(2)}),
    (re.compile(r"^(?:please )?add (?:a )?class:? (.+)$", re.I), "add_class", lambda m: {"text": m.group(1)}),
    (re.compile(r"^(?:please )?(?:add (?:a )?task|new task)[:,-]? (.+)$|^(?:please )?task[:,-] ?(.+)$", re.I), "add_task", lambda m: {"text": m.group(1) or m.group(2)}),
    (re.compile(r"^(?:please )?(?:list|show|read)(?: out)?(?: my)?(?: open)? tasks$|^what(?:'| i)?s? (?:are )?my tasks$|^what(?:'| i)?s? my tasks$", re.I), "list_tasks", lambda m: {}),
    (re.compile(r"^(?:please )?(?:done|finished|complete|completed) (?:with )?(?:task )?(?:number )?(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten)$|"
                r"^(?:please )?(?:mark )?task (?:number )?(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten) (?:as )?(?:done|finished|complete|completed)$", re.I),
     "task_done", lambda m: {"number": m.group(1) or m.group(2)}),
    (re.compile(r"^(?:please )?clear (?:the |my )?(?:done|finished|completed)(?: tasks)?$", re.I), "clear_done_tasks", lambda m: {}),
    (re.compile(r"^(?:please )?(?:show|list|read)(?: me)?(?: my| the)? alerts$|^(?:any|what) alerts(?: do i have)?$", re.I), "show_alerts", lambda m: {}),
    (re.compile(r"^(?:please )?clear (?:the |my )?alerts$", re.I), "clear_alerts", lambda m: {}),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|whats|show me|read) (?:on |in )?my (?:calendar|schedule|agenda)(?: for)?\s*(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)?$", re.I),
     "calendar_today", lambda m: {"day": m.group(1) or "today"}),
    (re.compile(r"^(?:please )?(?:what(?:'| i)?s|what is|whats) (?:on|in) (?:the )?calendar(?: (today|tomorrow))?$", re.I), "calendar_today", lambda m: {"day": m.group(1) or "today"}),
    (re.compile(r"^(?:please )?(?:list|show|read)(?: out)?(?: my| the)? routines$|^what routines do i have$", re.I), "list_routines", lambda m: {}),
    (re.compile(r"^(?:please )?add (?:a )?routine\s*(.*)$", re.I), "add_routine", lambda m: {"text": m.group(1)}),
    (re.compile(r"^(?:please )?run (?:the |my )?(.+?)(?: routine)? now$", re.I), "run_routine", lambda m: {"name": m.group(1)} if routines_find(m.group(1)) else None),
    (re.compile(r"^(?:please )?draft (?:a |the )?(?:reply|response|answer) (?:to|for) (?:the )?(?:email |mail |message )?(?:from )?(.+)$", re.I),
     "draft_reply", lambda m: {"to": m.group(1)}),
    (re.compile(r"^(?:please )?(?:run (?:the )?(?:diagnostics|a diagnostic|diagnostic|doctor|self[- ]check)|diagnose yourself|check your health)$", re.I),
     "run_diagnostics", lambda m: {}),
    (re.compile(r"^(?:please )?(?:show|list|what were) (?:me )?(?:my |the )?(?:failures|failed requests|mistakes)$|^what (?:did you )?fail(?:ed)?(?: on)?$", re.I),
     "show_failures", lambda m: {}),
    (re.compile(r"^(?:please )?(?:which|what) (?:offline )?(?:model|brain)(?: are you| is that| do you)(?: using| use)?$", re.I), "which_model", lambda m: {}),
    (re.compile(r"^(?:please )?run (?:the )?benchmark$", re.I), "run_benchmark", lambda m: {}),
    (re.compile(r"^(?:please )?add (?:a |this |the )?job(?: (?:at|for))?\s*(.*)$", re.I), "add_job", lambda m: {"text": m.group(1)}),
    (re.compile(r"^(?:please )?(?:update|change|mark) (.+?) (?:to|as) (saved|applied|interview(?:ing)?|offer(?:ed)?|rejected|rejection)$", re.I),
     "update_job", lambda m: {"company": m.group(1), "status": m.group(2)}),
    (re.compile(r"^what (?:jobs )?(?:did|have) i appl(?:y|ied) (?:to|for)? ?this week$|^jobs? applied this week$", re.I), "jobs_this_week", lambda m: {}),
    (re.compile(r"^(?:what|which)(?: jobs)? needs? (?:a )?follow-?[ ]?up$|^which jobs need (?:a )?follow-?[ ]?up$", re.I), "jobs_follow_up", lambda m: {}),
    (re.compile(r"^(?:please )?analy[sz]e (?:this|the|that) (?:job|posting|job posting|job description|role)$|^analy[sz]e (?:the )?job (?:from )?(?:my )?clipboard$", re.I),
     "analyse_job", lambda m: {}),
    (re.compile(r"^(?:please )?draft (?:a )?follow-?[ ]?up(?: email)? (?:to|for) (.+)$", re.I), "draft_followup", lambda m: {"company": m.group(1)}),
    (re.compile(r"^(?:please )?draft (?:a )?cover letter(?: for (?:this|the|that) job)?$", re.I), "draft_cover_letter", lambda m: {}),
    (re.compile(r"^(?:please )?(?:apply|confirm)(?: the)? job (?:mail )?updates$", re.I), "job_mail_updates", lambda m: {}),
    (re.compile(r"^(?:please )?(?:practice|start) (?:an |a )?(?:mock )?interview(?: for (?:a |an |the )?(.+))?$|^mock interview(?: for (?:a |an |the )?(.+))?$", re.I),
     "practice_interview", lambda m: {"role": m.group(1) or m.group(2) or ""}),
    (re.compile(r"^what are my (?:weak|weakest) interview (?:areas|spots|topics)$", re.I), "interview_weak_areas", lambda m: {}),
    (capabilities.ASK, "capabilities", lambda m: {}),
    (capabilities.CAN, "capabilities", lambda m: {"question": m.group(0)} if capabilities.is_generic_can(m.group(0)) else None),
    (re.compile(r"^(?:please )?(?:next(?: one| video| song| track)?|another(?: one)?|not this one|something else|play (?:the )?next(?: one| video| song)?)$", re.I),
     "play_next", lambda m: {}, play.active),
    (re.compile(r"^(?:please )?pause(?: it| the (?:video|music|song))?$", re.I), "player_control", lambda m: {"do": "pause"}, mpvctl.running),
    (re.compile(r"^(?:please )?(?:resume|continue|unpause|play)(?: it| the (?:video|music|song))?$", re.I), "player_control", lambda m: {"do": "resume"}, mpvctl.running),
    (re.compile(r"^(?:please )?stop (?:playing|playback|the (?:video|music|song))$", re.I), "player_control", lambda m: {"do": "stop"}, mpvctl.running),
    (re.compile(r"^(?:please )?(?:volume up|louder|turn it up)$", re.I), "player_control", lambda m: {"do": "louder"}, mpvctl.running),
    (re.compile(r"^(?:please )?(?:volume down|quieter|turn it down)$", re.I), "player_control", lambda m: {"do": "quieter"}, mpvctl.running),
    (re.compile(r"^(?:please )?(?:skip|jump|go) (?:forward|ahead)(?: (?:by )?(?:30|thirty) seconds)?$", re.I), "player_control", lambda m: {"do": "forward"}, mpvctl.running),
    (re.compile(r"^(?:please )?(?:go back|rewind|skip back)(?: (?:by )?(?:30|thirty) seconds)?$", re.I), "player_control", lambda m: {"do": "back"}, mpvctl.running),
    (re.compile(r"^(?:please )?play (?!pause\b)(.+)$", re.I), "play_media", lambda m: {"query": m.group(0), "_heard": True}),
    (re.compile(r"^(?:ok|okay|done|got it|thanks|thank you|i did it|noted|i(?:'| )m on it)$", re.I), "ack_reminder", lambda m: {}, _waiting),
    (re.compile(r"^snooze(?: it| this| that)?(?: for)?\s*(.*)$", re.I), "snooze_reminder", lambda m: {"for": m.group(1)}, _waiting),
    (re.compile(r"^remind me again\s*(.*)$", re.I), "snooze_reminder", lambda m: {"until": m.group(1)}, _waiting),
    (re.compile(r"^stop repeating(?: this| that| it)?(?: one)?$", re.I), "stop_repeating", lambda m: {}, _waiting),
    (re.compile(r"^(?:please )?remember that (.+)$", re.I), "remember", lambda m: {"fact": m.group(1)}),
    (re.compile(r"^(?:please )?remember ((?:my|i|i'm|i am|we|our)\b.+)$", re.I), "remember", lambda m: {"fact": m.group(1)}),
    (re.compile(r"^(?:please )?forget (?:about |that |what i said about )?(.+)$", re.I), "forget", lambda m: {"what": m.group(1)}),
    (re.compile(r"^what do you (?:know|remember) about me$", re.I), "what_do_you_know", lambda m: {}),
    (re.compile(r"^in (?:your|my) notes,? (?:can you |could you |please )?(?:update|add|write|put|save) (?:the |that )?(.+)$", re.I),
     "append_to_note", lambda m: {"topic": "jarvis features" if "feature" in m.group(1).lower() else "general",
                                  "text": capabilities.full_list()[:1500] if "feature" in m.group(1).lower() else m.group(1)}),
    (re.compile(r"^(?:please )?(?:update|add to) (?:(?:your|my|the) )?notes?(?: (?:with|about|that|on))?\s*[:,-]?\s*(.+)$", re.I),
     "append_to_note", lambda m: {"topic": "general", "text": m.group(1)}),
    (re.compile(r"^(?:please )?(?:make|take|add|write|save) (?:me )?a note(?: (?:about|on|for) ([\w ]{1,30}?))?\s*[:,-]\s*(.+)$", re.I),
     "take_note", lambda m: {"topic": m.group(1) or "", "text": m.group(2)}),
    (re.compile(r"^what did i (?:note|save)(?: down)?(?: about| on) (.+)$", re.I), "read_notes", lambda m: {"topic": m.group(1)}),
    (re.compile(r"^what did i (?:write|wrote)(?: down)?(?: about| on) (.+)$", re.I), "search_docs", lambda m: {"query": m.group(1)}),
    (re.compile(r"^(?:please )?re-?index (?:my )?(?:notes|documents|files)$", re.I), "reindex_notes", lambda m: {}),
    (re.compile(r"^(?:list|show|read)(?: out)? (?:my )?notes$", re.I), "list_notes", lambda m: {}),
    (re.compile(r"^search (?:my )?(?:notes|documents|pdfs) for (.+)$", re.I), "search_docs", lambda m: {"query": m.group(1)}),
    (re.compile(r"^(?:delete|remove) (?:my )?notes? (?:about|on) (.+)$", re.I), "delete_note", lambda m: {"topic": m.group(1)}),
    (re.compile(r"^what (?:does|did) (?:it|that|the file|the document|the pdf) say about (.+)$", re.I),
     "ask_about_file", lambda m: {"question": m.group(1), "path": ""}),
    (re.compile(r"^read (?:it|that|the file) (?:again|aloud|out loud|out)$", re.I), "read_aloud_file", lambda m: {"path": ""}),
    (re.compile(r"^(?:please )?(?:summari[sz]e|summary of) (it|that|this)$", re.I), "summarise_file", lambda m: {"path": ""}),
    (re.compile(r"^(?:please )?(?:summari[sz]e|summary of) (?!what i copied|my clipboard|the clipboard|this page)(?:the |my )?(.+)$", re.I),
     "summarise_file", lambda m: {"path": m.group(1)}),
    (re.compile(r"^(?:please )?(?:make|build|create|generate) (?:me )?(?:a |an )?(?:static |simple |responsive )?(?:web ?site|web ?page|landing page|site)(?: for| about| on| of) (.+)$", re.I),
     "make_website", lambda m: {"topic": m.group(1)}),
    (re.compile(r"^(?:please )?preview (?:it|the (?:site|website|page)|my (?:site|website))$|^(?:please )?(?:serve|show) (?:the |my )?(?:site|website) locally$", re.I),
     "preview_site", lambda m: {}),
    (re.compile(r"^(?:please )?stop (?:the )?(?:site |website )?preview$", re.I), "stop_preview", lambda m: {}),
    (re.compile(r"^(?:please )?export (?:it|the (?:site|website)|my (?:site|website))$", re.I), "export_site", lambda m: {}),
    (re.compile(r"^(?:please )?(?:quiz|test) me (?:from|on|using) my (?:notes|pdfs?|syllabus)(?: (?:on|about) (?:the )?(.+))?$", re.I), "quiz_from_notes",
     lambda m: {"topic": m.group(1) or ""}),
    (re.compile(r"^(?:please )?(?:review|revise|go over) (?:my )?(?:due )?(?:questions|cards|flash ?cards)$|^(?:please )?review due questions$", re.I), "review_due", lambda m: {}),
    (re.compile(r"^(?:which|what) (?:note )?topics (?:am i|are my) (?:weak|weakest)(?: (?:on|in) (?:my )?notes)?$|^my weak (?:note )?topics$", re.I), "weak_note_topics", lambda m: {}),
    (re.compile(r"^(?:please )?quiz me(?: (?:on|about) (?:the )?(.+))?$", re.I), "quiz_me", lambda m: {"topic": m.group(1) or ""}),
    (re.compile(r"^(?:another|next) question$", re.I), "quiz_me", lambda m: {"topic": study._last["topic"]}, lambda: bool(study._last["topic"])),
    (re.compile(r"^(?:please )?teach me (?:about |how )?(.+)$", re.I), "teach_me", lambda m: {"topic": m.group(1)}),
    (re.compile(r"^(?:what are |what'?s |what s |whats )?my (?:weak|weakest) (?:topics?|areas?|spots?)$|^where am i weak$", re.I), "study_progress", lambda m: {}),
    (re.compile(r"^(?:what'?s|what s|what is|whats) next on my (?:roadmap|plan)$|^what should i (?:study|learn) next$|^next on my roadmap$", re.I), "roadmap_next", lambda m: {}),
    (re.compile(r"^(?:please )?mark (.+?) (?:as )?(?:done|complete|completed|finished)$", re.I), "roadmap_done", lambda m: {"item": m.group(1)}),
    (re.compile(r"^(?:please )?(?:log (?:today|my day)|daily check-?in)(?:[:,]? (.+))?$", re.I), "log_today", lambda m: {"text": m.group(1) or ""}),
    (re.compile(r"^how was my week$|^(?:my )?weekly (?:summary|review)$|^week summary$", re.I), "week_summary", lambda m: {}),
    (re.compile(r"^(?:good morning,? )?(?:give me )?(?:my |the )?(?:morning (?:briefing|digest)|what s my day|what is my day|what'?s my day)$", re.I),
     "morning_briefing", lambda m: {}),
    (re.compile(r"^(?:watch|monitor) (?=.*\b(?:every|changes|for the word)\b)(.+?)(?: every (\d+|an?|one|two|five|ten|fifteen|thirty) ?(minutes?|mins?|hours?|hrs?))?"
                r"(?: (?:and )?(?:tell|let) me when (?:it|that|this) changes)?(?: for the word (\w+))?$", re.I),
     "add_watch", lambda m: {"target": m.group(1), "every": {"a": 1, "an": 1, "one": 1, "two": 2, "five": 5, "ten": 10,
                             "fifteen": 15, "thirty": 30}.get((m.group(2) or "").lower(), m.group(2)),
                             "unit": m.group(3), "word": m.group(4) or ""}),
    (re.compile(r"^(?:list|show) (?:my )?watch(?:es| list)$", re.I), "list_watches", lambda m: {}),
    (re.compile(r"^pause (?:the )?watch (.+)$", re.I), "pause_watch", lambda m: {"watch": m.group(1)}),
    (re.compile(r"^resume (?:the )?watch (.+)$", re.I), "resume_watch", lambda m: {"watch": m.group(1)}),
    (re.compile(r"^(?:remove|stop|delete) (?:the )?watch (.+)$", re.I), "remove_watch", lambda m: {"watch": m.group(1)}),
    (re.compile(r"^(?:please )?(?:check|read|any|show)(?: me)?(?: my| the)? (?:new )?(?:emails?|mail|inbox)(?: please)?$", re.I), "check_email", lambda m: {}),
    (re.compile(r"^(?:please )?check (?:my |the )?spam(?: folder)?$", re.I), "check_spam", lambda m: {}),
    (re.compile(r"^open (?:my )?(?:email|e-mail|gmail|inbox|mail)$", re.I), "open_email", lambda m: {"which": "inbox"}),
    (re.compile(r"^open (that one|the (?:first|second|third|fourth|fifth|sixth) one)$", re.I), "open_email", lambda m: {"which": m.group(1)},
     lambda: bool(mail.SESSION["items"])),
    (re.compile(r"^(that|the (?:first|second|third|fourth|fifth|sixth)) (?:one)?\s*(is not|isn'?t|isn t|'s not|s not|is|'s) important$", re.I),
     "rate_sender", lambda m: {"which": m.group(1), "important": m.group(2) in ("is", "'s")},
     lambda: bool(mail.SESSION["items"])),
    (re.compile(r"^that sender is (not )?important$", re.I), "rate_sender", lambda m: {"which": "that", "important": not m.group(1)},
     lambda: bool(mail.SESSION["items"])),
    (re.compile(r"^(?:please )?(turn on|turn off|enable|disable|start|stop) (?:the |my )?(?:distraction |focus )?guard$", re.I),
     "guard_switch", lambda m: {"on": m.group(1).lower() in ("turn on", "enable", "start")}),
    (re.compile(r"^(?:please )?turn it off$", re.I), "guard_switch", lambda m: {"on": False}, guard.enabled),
    (re.compile(r"^(?:please )?open (?:google chrome|chrome|the browser|a browser|my browser|firefox) (?:and|then) (?:search|google|look up) (?:for )?(.+)$", re.I),
     "browse_search", lambda m: {"query": m.group(1), "site": ""}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?open (?:google chrome|chrome|the browser|a browser|my browser|firefox) (?:and|then) (?:search|google|look up) (?:for )?(.+)$", re.I),
     "web_search", lambda m: {"query": m.group(1)}),
    (re.compile(r"^(?:.*?\b)?open (google|youtube|github|wikipedia) (?:and|then) search (?:for )?(.+)$", re.I), "browse_search",
     lambda m: {"query": m.group(2), "site": m.group(1).lower()}, lambda: browser.ready()),
    (re.compile(r"^(?:.*?\b)?open (google|youtube|github|wikipedia) (?:and|then) search (?:for )?(.+)$", re.I), "web_search",
     lambda m: {"query": m.group(2) + " " + m.group(1)}),
    (re.compile(r"^(?:please )?search (.+?) on (duck ?duck ?go|google|youtube|github)$", re.I), "browse_search",
     lambda m: {"query": m.group(1), "site": m.group(2).lower().replace(" ", "")}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?(?:browser search|search the browser|search in the browser) (?:for )?(.+)$", re.I), "browse_search",
     lambda m: {"query": m.group(1), "site": ""}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?(?:open (?:that|this|the page) in my (?:normal|real|main) browser|open (?:that|this) externally)$", re.I), "browse_external", lambda m: {},
     lambda: browser.active()),
    (re.compile(r"^(?:please )?(?:go to|browse to|browse|visit) ((?:google|youtube|github|wikipedia|stack ?overflow|[a-z0-9-]+(?:\.[a-z0-9-]+)+))$", re.I), "browse_open", lambda m: {"target": m.group(1)}),
    (re.compile(r"^(?:please )?open ([a-z0-9-]+(?:\.[a-z0-9-]+)+)$", re.I), "browse_open", lambda m: {"target": m.group(1)}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?click (?:on )?(.+)$", re.I), "browse_click", lambda m: {"text": m.group(1)}, lambda: browser.active()),
    (re.compile(r"^(?:please )?(?:type|enter) (.+?) (?:into|in) (?:the )?(.+?)(?: box| field)?$", re.I), "browse_type",
     lambda m: {"text": m.group(1), "field": m.group(2)}, lambda: browser.active()),
    (re.compile(r"^(?:please )?scroll (down|up)$", re.I), "browse_scroll", lambda m: {"direction": m.group(1).lower()}, lambda: browser.active()),
    (re.compile(r"^(?:please )?(?:read|summari[sz]e) (?:this|the) (?:page|article|site|website)$", re.I), "browse_read", lambda m: {}, lambda: browser.active()),
    (re.compile(r"^(?:please )?(?:go back|back)$|^browser back$|^go back a page$", re.I), "browse_back", lambda m: {},
     lambda: browser.active() and not mpvctl.running()),
    (re.compile(r"^(?:please )?(?:open|start) (?:a )?(?:new )?tab (?:with|to|for|on) ((?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?)$", re.I), "browse_open", lambda m: {"target": m.group(1)}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?(?:open|start) (?:a )?(?:new )?tab (?:with|to|for|on) (google|youtube|github|wikipedia|stack ?overflow)$", re.I), "browse_open", lambda m: {"target": m.group(1)}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?(?:open|start) (?:a )?(?:new )?tab (?:with|to|for|on) (.+)$", re.I), "browse_search", lambda m: {"query": m.group(1), "site": ""}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?(?:new|open a new) tab$", re.I), "new_tab", lambda m: {}, lambda: browser.ready()),
    (re.compile(r"^(?:please )?close (?:the |this )?tab$", re.I), "close_tab", lambda m: {}, lambda: browser.active()),
    (re.compile(r"^(?:please )?close (?:the )?browser$", re.I), "close_browser", lambda m: {}, lambda: browser.active()),
    (re.compile(r"^(?:please )?(?:take a )?screenshot of (?:this|the) (?:page|browser|tab)$", re.I), "browse_screenshot", lambda m: {}, lambda: browser.active()),
    (re.compile(r"^(?:please )?close (?:the )?(.+?)(?: app| window)?$", re.I), "close_app", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:please )?switch to (?!(?:a |an |the )?(?:male|female|british|english|american) voice)(?!.*\bvoice$)(?:the )?(.+?)(?: app| window)?$", re.I), "switch_app", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:please )?minimi[sz]e(?: this| it| the window| this window)?$", re.I), "minimise_window", lambda m: {}),
    (re.compile(r"^(?:please )?(?=.*\bbrightness\b)(.{0,40})$", re.I), "brightness", lambda m: {"text": m.group(1)}),
    (re.compile(r"^(?:please )?open (?:the |my )?(?:file|folder|document|pdf) (.+)$", re.I), "open_path", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:please )?open ([a-z0-9-]+(?:\.[a-z]{2,})+)$", re.I), "open_site", lambda m: {"site": m.group(1)}),
    (re.compile(r"^(?:please )?(?:search|google)(?: the web| online)?(?: for)? (?!my\b|notes\b)(.+)$", re.I), "web_search", lambda m: {"query": m.group(1)}),
    (re.compile(rf"^(?:please )?remind me (?:to )?(.+?) in ({COUNT}) {UNIT}$", re.I), "set_reminder",
     lambda m: {"task": m.group(1), "in_seconds": seconds(m.group(2), m.group(3))}),
    (re.compile(rf"^(?:please )?remind me in ({COUNT}) {UNIT} (?:to )?(.+)$", re.I), "set_reminder",
     lambda m: {"task": m.group(3), "in_seconds": seconds(m.group(1), m.group(2))}),
    (re.compile(rf"^(?:please )?remind me to (.+?) every (?:({COUNT}) )?{UNIT}$", re.I), "set_reminder",
     lambda m: {"task": m.group(1), "every_minutes": seconds(m.group(2) or "a", m.group(3)) / 60}),
    (re.compile(r"^(?:please )?remind me to (.+?) (?:at|by) (\d{1,2})(?::(\d{2}))? ?(am|pm)?(?: (tomorrow))?$", re.I),
     "set_reminder", remind_at),
    (re.compile(r"^(?:what are|list|show|read)(?: out)?(?: me)? my (?:pending |upcoming )?reminders$", re.I), "list_reminders", lambda m: {}),
    (re.compile(r"^(?:please )?change (?:your |the )?voice$", re.I), "change_voice", lambda m: {"which": "next"}),
    (re.compile(r"^(?:please )?(?:use|switch to|try) (?:a |an |the )?(male|female|british|english|american) voice$", re.I),
     "change_voice", lambda m: {"which": m.group(1)}),
    (re.compile(r"^(?:please )?(?:use|switch to|try) (?:a |an |the )?([a-z]+) voice$", re.I), "change_voice", lambda m: {"which": m.group(1)}),
    (re.compile(r"^(?:please )?(listen|reply|answer)(?: to me)? in (hindi|kannada|english|auto|automatic|any language|my language)(?: mode)?$", re.I),
     "set_language", lambda m: {"mode": "reply" if m.group(1).lower() != "listen" else "listen", "language": m.group(2)}),
    (re.compile(r"^(?:please )?(?:be )?(chattier|more talkative|quieter)$|^(?:please )?(talk more|talk less)$", re.I), "proactive_level",
     lambda m: {"change": "more" if (m.group(1) or m.group(2)).lower() in ("chattier", "more talkative", "talk more") else "less"}),
    (re.compile(r"^(?:please )?stop talking for (.+)$", re.I), "proactive_quiet", lambda m: {"for": m.group(1)}),
    (re.compile(r"^what voice are you using$|^which voice (?:are you|is this)(?: using)?$", re.I), "what_voice", lambda m: {}),
    (re.compile(r"^(?:please )?open (?:the )?(?:command )?palette$", re.I), "open_palette", lambda m: {}),
    (re.compile(r"^(?:please )?translate (.+?) (?:to|into|in) ([a-z]+)$", re.I), "translate",
     lambda m: {"text": m.group(1), "language": m.group(2)}),
    (re.compile(r"^(?:please )?(?:explain (?:this|the|that) error|explain the error on my clipboard)$", re.I),
     "debug_clipboard", lambda m: {"kind": "error"}),
    (re.compile(r"^(?:please )?(?:debug|fix|find bugs in|check) (?:the |this )?code(?: on my clipboard| i copied)?$", re.I),
     "find_bugs", lambda m: {"file": "clipboard"}),
    (re.compile(r"^(?:please )?(?:find bugs in|debug|fix|check) (?:the |my )?(?:file )?([\w./~-]+\.\w{1,5})$", re.I),
     "find_bugs", lambda m: {"file": m.group(1)}),
    (re.compile(r"^(?:please )?(?:edit|change|modify|update) (?:the )?(?:file )?([\w./~-]+\.\w{1,5}),? (?:to |so that |and )?(.+)$", re.I),
     "edit_file", lambda m: {"file": m.group(1), "change": m.group(2)}),
    (re.compile(r"^(?:please )?add (.+?) to (?:the )?(?:file )?([\w./~-]+\.\w{1,5})$", re.I),
     "edit_file", lambda m: {"file": m.group(2), "change": "add " + m.group(1)}),
    (re.compile(r"^(?:please )?run (?:it|this|the (?:project|program|code|app|file))$", re.I), "run_project", lambda m: {}),
    (re.compile(r"^(?:please )?fix (?:the |that |this )?(?:last )?error$", re.I), "fix_last_error", lambda m: {}),
    (re.compile(r"^(?:please )?add (.+?) to (?:the |my )?([\w -]+?)(?: project| app| site| website)?$", re.I), "add_feature",
     lambda m: {"feature": m.group(1), "project": m.group(2)} if coder.find_project(m.group(2)) else None),
    (re.compile(r"^(?:please )?explain (?:this|the|that) (?:file|code)$", re.I), "explain_file", lambda m: {"file": ""}),
    (re.compile(r"^(?:please )?explain ([\w./~-]+\.\w{1,5})$", re.I), "explain_file", lambda m: {"file": m.group(1)}),
    (re.compile(r"^(?:please )?git init(?:iali[sz]e)?(?: this| the| my)?(?: project)?$|^initiali[sz]e git(?: here| for this project)?$", re.I),
     "git_init_project", lambda m: {"project": ""}),
    (re.compile(r"^(?:please )?(?:build|create|make|write)(?: me)? "
                r"(?!(?:a |an |some )?(?:note|reminder|message|e-?mail|letter|text|essay|paragraph|poem|story|joke|list|summary|draft|call|folder)\b)(?:a |an |some )?(.{6,})$", re.I),
     "build_project", lambda m: {"request": m.group(0)}),
    (re.compile(r"^(?:please )?send (this|it|.+?) to my (phone|mobile|laptop|computer|pc)$", re.I), "send_to_device",
     lambda m: {"what": "" if m.group(1).lower() in ("this", "it") else m.group(1), "device": m.group(2)}),
    (re.compile(r"^(?:please )?(turn on|turn off|enable|disable) (?:the |my )?clipboard (?:monitor|watcher|watch)$", re.I),
     "clip_monitor_switch", lambda m: {"on": m.group(1).lower() in ("turn on", "enable")}),
    (re.compile(r"^(?:please )?(?:research|find out about) (?!.*\b(?:hackathons?|events?|news)\b)(.+)$", re.I), "research_topic",
     lambda m: {"topic": m.group(1)}),
    (re.compile(r"^(?:show me(?: the sources)?|open (?:the )?sources|show me the links)$", re.I), "open_sources", lambda m: {},
     lambda: research_topic.has_sources()),
    (re.compile(r"^(?:i need help with|help me with|help me understand) (.+)$", re.I), "help_topic", lambda m: {"topic": m.group(1)}),
    (re.compile(r"^(how (?:do|can|should) (?:i|we) .+)$", re.I), "help_topic", lambda m: {"topic": m.group(1)}),
    (re.compile(r"^(?:please )?start (?:a )?focus(?: timer| session)?(?: (?:for )?(\d{1,3}|(?:" + NUMW + r")(?: (?:" + NUMW + r"))?)(?: minutes?| mins?)?)?$", re.I), "start_focus",
     lambda m: {"minutes": (find_number(m.group(1).lower()) or "") if m.group(1) else ""}),
    (re.compile(r"^(?:please )?(?:(?:take|start) a )?break(?: (?:for )?(\d{1,2}|(?:" + NUMW + r")(?: (?:" + NUMW + r"))?)(?: minutes?| mins?)?)?$", re.I), "start_break",
     lambda m: {"minutes": (find_number(m.group(1).lower()) or "") if m.group(1) else ""}),
    (re.compile(r"^(?:please )?(?:stop|end|cancel) (?:the )?(?:focus|pomodoro|timer|focus timer|break)$", re.I), "stop_focus", lambda m: {}),
    (re.compile(r"^how (?:long|much time) (?:is )?left$|^time left$", re.I), "focus_left", lambda m: {}, pomodoro.status),
    (re.compile(r"^(?:please )?(?:change|set|switch) (?:the |my )?(?:dashboard )?(?:theme|colou?rs?) to ([a-z ]+)$", re.I), "change_theme", lambda m: {"theme": m.group(1)}),
    (re.compile(r"^(?:please )?(next|random) (?:theme|colou?r)$", re.I), "change_theme", lambda m: {"theme": m.group(1)}),
    (re.compile(r"^(?:show (?:me )?)?(?:jarvis )?stats$|^jarvis stats$", re.I), "jarvis_stats", lambda m: {}),
    (re.compile(r"^good morning(?:,? jarvis)?$", re.I), "good_morning", lambda m: {}),
    (re.compile(r"^note\s*[:,-]\s*(.+)$", re.I), "quick_note", lambda m: {"text": m.group(1)}),
    (re.compile(r"^(?:end|stop|turn off) focus mode$", re.I), "focus_mode", lambda m: {"end": True}),
    (re.compile(r"^(?:start |turn on )?focus mode(?: for (.+))?$", re.I), "focus_mode", lambda m: {"for": m.group(1) or ""}),
    (re.compile(r"^i(?:'m| m| am) on a break$", re.I), "take_break", lambda m: {}),
    (re.compile(r"^leave me alone(?: for (.+))?$", re.I), "take_break", lambda m: {"for": m.group(1) or ""}),
    (re.compile(r"^(?:what s|what is|whats|what'?s) my screen time$|^how did i spend my time(?: today)?$", re.I), "screen_time", lambda m: {}),
    (re.compile(r"^what did we (?:talk|speak|chat|discuss)(?: about)?\s*(.*)$", re.I), "recall_day", lambda m: {"when": m.group(1)}),
    (re.compile(r"^(?:please )?(?:watch|show me)(?: a| an| the)? (?:video|videos) (?:of|on|about|for) (.+)$", re.I), "play_media",
     lambda m: {"query": "play a video on " + m.group(1), "_heard": True}),
    (re.compile(r"^(?:please )?watch (?!the (?:sources|links)\b|my\b|this\b|that\b|it\b|out\b|for\b|every\b)(.+)$", re.I), "play_media",
     lambda m: {"query": "play a video of " + m.group(1), "_heard": True}),
    (re.compile(r"^(?:please )?show me (?!(?:the |my |all |some |any |me |what |how |where |when |why |which |a list|that|this|it\b|reminders?\b|notes?\b|e-?mails?\b|mail\b|files?\b|screen\b|unread\b|clipboard\b))(.+)$", re.I), "play_media",
     lambda m: {"query": "play a video of " + m.group(1), "_heard": True}),
]


LOCAL_PHRASES = {
    "be chattier": ("proactive_level", {"change": "more"}), "talk more": ("proactive_level", {"change": "more"}),
    "be more talkative": ("proactive_level", {"change": "more"}),
    "dont be chatty": ("proactive_level", {"change": "less"}), "be quiet": ("proactive_level", {"change": "less"}),
    "be quieter": ("proactive_level", {"change": "less"}), "talk less": ("proactive_level", {"change": "less"}),
    "change your voice": ("change_voice", {"which": "next"}),
    "what voices do you have": ("list_voices", {}), "which voices do you have": ("list_voices", {}),
    "list the voices": ("list_voices", {}),
}
LANGUAGES = ("hindi", "kannada", "english", "auto")
STOP = re.compile(r"^(?:please )?(?:stop(?: talking| speaking| it)?|quiet|enough|shut up|bas|ruko|रुको|रुक|चुप(?: रहो| हो जाओ)?)$")
STOP_MUSIC = re.compile(r"^(?:please )?(?:stop(?: it| the (?:music|song|video|player))?|stop music|stop playing|"
                        r"quiet|enough|shut up|bas|ruko|रुको|रुक|चुप(?: रहो| हो जाओ)?)$")
PAUSE_MUSIC = re.compile(r"^(?:please )?pause(?: it| the (?:music|song|video|player)| music)?$")


def close(word, options, cutoff=0.75):
    got = difflib.get_close_matches(word, list(options), 1, cutoff)
    return got[0] if got else None


def fuzzy(text):
    """Control phrases that survive small mishearings, matched here without the brain."""
    words = [w for w in re.sub(r"[^a-z ]", "", text.lower().replace("'", "")).split() if w != "please"]
    plain = " ".join(words)
    action = args = None
    hit = close(plain, LOCAL_PHRASES, 0.82)
    if hit:
        action, args = LOCAL_PHRASES[hit]
    elif len(words) >= 4 and close(" ".join(words[:2]), ["stop talking"], 0.8) and words[2] == "for":
        action, args = "proactive_quiet", {"for": " ".join(words[3:])}
    elif len(words) == 3 and words[1] == "in" and close(words[0], ["listen"], 0.8) and close(words[2], LANGUAGES, 0.7):
        action, args = "set_language", {"mode": "listen", "language": close(words[2], LANGUAGES, 0.7)}
    elif len(words) in (2, 3) and close(words[0], LANG_VERBS, 0.75) and (len(words) == 2 or words[1] == "in") and close(words[-1], LANGUAGES[:3], 0.72):
        action, args = "set_language", {"mode": "reply", "language": close(words[-1], LANGUAGES[:3], 0.72)}
    elif len(words) >= 3 and words[0] in ("use", "switch", "try") and words[-2] not in ("a", "an", "the") \
            and close(words[-1], ["voice"], 0.8):
        action, args = "change_voice", {"which": words[-2]}
    if action not in tools.TOOLS:
        return False
    print("  [direct command]")
    events.emit("tier", "local")
    run_tool(action, args, "")
    return True


def direct(text):
    """Phrases that map straight to one tool, without asking the brain."""
    t = " ".join(text.strip().rstrip(".?!,").split())
    t = re.sub(r"^(?:(?:so|well|okay|ok|now|and|then|alright|hey)\b[ ,]*)+", "", t, flags=re.I) or t
    for pattern, action, make, *when in DIRECT:
        m = pattern.match(t)
        if m and action in tools.TOOLS and (not when or when[0]()):
            args = make(m)
            if args is None:
                continue
            print("  [direct command]")
            events.emit("route", "direct " + action)
            events.emit("tier", "local")
            run_tool(action, args, "")
            return True
    return fuzzy(t)


def fast_path(text):
    """Short, unambiguous commands run at once, without asking the brain."""
    t = re.sub(r"[^a-z0-9% ]", " ", text.lower())
    t = re.sub(r"\s+", " ", t).strip()
    if not t or len(t.split()) > 8 or SLOW.search(t):
        return False
    action, args = None, {}
    if re.fullmatch(r"(?:what s |what is |tell me )?(?:the )?(?:current )?time(?: is it)?(?: now| please)?|what time is it(?: now)?", t):
        action, args = "time_date", {"what": "time"}
    elif re.fullmatch(r"(?:what s |what is |tell me )?(?:the |today s )?(?:current )?date(?: today)?|what day is it(?: today)?|what is today s date", t):
        action, args = "time_date", {"what": "date"}
    elif re.search(r"\bbattery\b", t):
        action = "battery"
    elif re.search(r"\b(system status|how s my (system|laptop|computer)|how is my (system|laptop|computer))\b", t):
        action = "system_status"
    elif re.search(r"\b(screenshot|screen shot|green shot|screen grab)\b", t):
        action = "screenshot"
    elif re.search(r"\bclipboard\b", t):
        action = "read_clipboard"
    elif re.search(r"\b(read|what s on|what is on|whats on) (my |the )?screen\b", t):
        action = "read_screen"
    elif re.search(r"\b(on|read|describe|at|see) (my |the )?screen\b", t):
        action = "describe_screen"
    elif re.search(r"\block\b", t) and re.search(r"\b(screen|laptop|computer)\b", t):
        action = "lock_screen"
    elif UNMUTE.fullmatch(t):
        action = "unmute"
    elif MUTE.fullmatch(t):
        action = "mute"
    elif re.search(r"\b(volume|sound)\b", t):
        n = find_number(t)
        by = {"by": n} if n else {}
        if re.search(r"\b(up|increase|raise|louder|higher)\b", t):
            action, args = "volume_up", by
        elif re.search(r"\b(down|decrease|lower|quieter|softer|reduce)\b", t):
            action, args = "volume_down", by
        elif n is not None:
            action, args = "set_volume", {"percent": n}
    else:
        m = re.match(r"^(?:please )?(?:open|launch|start)(?: up)? (?:the |my )?(.+?)(?: app| application| folder)?$", t)
        if m:
            name = m.group(1).strip()
            if name in apps.FOLDERS:
                action, args = "open_folder", {"name": name}
            elif apps.find_app(name):
                action, args = "open_app", {"name": name}
    if action is None:
        return False
    print("  [quick command]")
    events.emit("route", "quick " + action)
    events.emit("tier", "local")
    do_tool(action, args)
    return True


def execute(plan, addressed=False, streamed=0):
    action = str(plan.get("action", "chat"))
    args = plan.get("args")
    if not isinstance(args, dict):
        args = {}
    spoken = str(plan.get("say") or "").strip()
    if action in ("ask", "chat"):
        if spoken:
            voice.say(spoken, skip=streamed, limit=say_limit(action == "chat"))
    elif action == "none":
        if addressed:
            traces.fail("not understood")
            voice.say("Sorry, I missed that. Could you say it once more?")
        else:
            print("  (not for me)")
    elif action in tools.TOOLS:
        run_tool(action, args, spoken)
    else:
        traces.fail("unknown action")
        voice.say("I cannot do that one yet, sorry.")


_handle_lock = threading.Lock()


def collapse_repeats(text):
    """'Stop playing. Stop playing' and 'next next' become one phrase, so the direct command path still matches."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?,;])\s+", text.strip()) if p.strip()]
    key = [re.sub(r"[^\w\s]", "", p.lower()).strip() for p in parts]
    if len(parts) > 1 and len(set(key)) == 1 and key[0]:
        return parts[0].rstrip(".!?,; ")
    words = text.split()
    plain = [re.sub(r"[^\w']", "", w.lower()) for w in words]
    for size in range(1, min(4, len(words) // 2) + 1):
        if len(words) % size == 0 and plain[:size] * (len(words) // size) == plain and all(plain[:size]):
            return " ".join(words[:size]).rstrip(".!?,; ")
    return text


def say_limit(chat):
    """How many sentences a reply may speak: three in a call, the quality limit for chat, else the default."""
    if call.active():
        return call.SENTENCES
    return brain.QUALITY_SENTENCES if chat and brain.quality() else None


def handle(text, via_wake=True):
    with _handle_lock:
        brain.begin_turn(text)
        voice.turn_begin()
        traces.begin(text, answering=bool(PENDING) or files.waiting() or play.asking() or study.waiting() or coder.asking() or interview.waiting())
        try:
            return _handle(text, via_wake)
        except Exception:
            traces.fail("crashed")
            raise
        finally:
            brain.end_turn()
            traces.end()


MORE = re.compile(r"^(?:please )?(?:more|go on|keep going|carry on|continue|go ahead|tell me more|and then|aur batao|aur)$")
WEB_STOP = re.compile(r"^(?:please )?(?:stop|cancel|abort|end) (?:the |that )?(?:web |browser )?(?:task|agent|browsing|job)$")
APP_STOP = re.compile(r"^(?:please )?(?:(?:stop|kill|close) (?:the (?:app|server|project|website|site))|stop running)$")
APP_STOP_IT = re.compile(r"^(?:please )?(?:stop|kill) it$")


def stop_media(plain):
    """Stop or pause mpv for a stop word, whenever it is running. Returns True if the player was touched."""
    pause = bool(PAUSE_MUSIC.match(plain)) or plain in ("quiet", "please quiet")
    if not (pause or STOP_MUSIC.match(plain)) or not mpvctl.running():
        return False
    if pause:
        if mpvctl.playing():
            mpvctl.pause(True)
    else:
        mpvctl.stop()
    return True


def _handle(text, via_wake=True):
    """Returns True when Jarvis expects an answer from you, so it keeps listening."""
    text = collapse_repeats(text)
    plain = re.sub(r"[!-/:-@\[-`{-~।]", "", text.lower()).strip()
    spoke = voice.SPEAKING.is_set()
    if procs.alive() and (APP_STOP.match(plain) or (APP_STOP_IT.match(plain) and not spoke)):
        do_tool("stop_project", {})
        return False
    if stop_media(plain):
        if spoke:
            voice.stop()
        PENDING.clear()
        state.update(touched_at=time.time())
        return False
    if web_agent.running() and (STOP.match(plain) or WEB_STOP.match(plain)):
        web_agent.abort()
        voice.stop()
        return False
    if STOP.match(plain) and (spoke or not PENDING):
        voice.stop()
        PENDING.clear()
        study.cancel()
        return False
    if voice.has_more() and not PENDING and MORE.match(plain):
        voice.more()
        return False
    if check_pending(text):
        return bool(PENDING)
    reply = study.take(text)
    if reply is not None:
        voice.say(reply)
        return study.waiting()
    reply = interview.take(text)
    if reply is not None:
        voice.say(reply)
        return interview.waiting()
    spec = coder.take_spec(text)
    if spec:
        run_tool("build_project", {"request": "build me " + spec}, "")
        return False
    if time.time() - _last_confirm[0] < 20 and _verdict(re.findall(r"[a-z]+", text.lower())) == "yes" \
            and not set(re.findall(r"[a-z]+", text.lower())) - EXTRA_FILLER:
        return False
    choice = files.take_choice(text)
    if choice:
        run_tool(choice[0], choice[1], "")
        return bool(PENDING) or files.waiting()
    held = files.hold_choice(text)
    if held:
        voice.say(held)
        return True
    state.update(activity="thinking", activity_at=time.time(), touched_at=time.time())
    ack = None
    chatting = call.active() and not call.is_command(text)
    try:
        if not chatting and direct(text):
            return bool(PENDING) or files.waiting() or play.asking() or study.waiting() or coder.asking() or interview.waiting()
        if not chatting and fast_path(text):
            return False
        t0 = time.time()
        ack = thinking.Ack(voice.say, busy=voice.SPEAKING.is_set)
        filler_t = filler.Filler(ready=lambda: voice.SPEAKING.is_set() or voice._turn["first"] is not None)
        names = [] if chatting else agent.pick(text)
        remote = getattr(REMOTE, "gate", None)
        asked = False
        try:
            if names:
                line = agent.turn(text, names)
            else:
                events.emit("route", "brain chat")
                streamer = None if remote else voice_stream.Streamer(limit=say_limit(True), cloud=lambda: not brain.private_turn[0])
                try:
                    plan = brain.chat(text, on_delta=streamer.feed if streamer else None)
                finally:
                    if streamer:
                        streamer.finish()
                line = None if plan is None else str(plan.get("say") or "")
                asked = bool(line) and line.rstrip().endswith("?")
                if line is not None and streamer and streamer.spoken:
                    voice.say(line, skip=streamer.spoken, limit=say_limit(True), cloud=not brain.private_turn[0], gen=streamer.gen)
                    line = ""
                elif line is not None:
                    voice.say(line, limit=say_limit(True), cloud=not brain.private_turn[0],
                              gen=streamer.gen if streamer else None)
                    line = ""
        except Ask as e:
            line = str(e)
        ack.stop()
        filler_t.stop()
        print(f"  [brain {time.time() - t0:.1f}s ~{brain.take_tokens()} tokens]")
        if line is None:
            traces.fail("no brain")
            voice.say(brain.outage_line())
            return False
        if line:
            voice.say(line)
        return bool(PENDING) or files.waiting() or asked or line.rstrip().endswith("?")
    finally:
        if ack:
            ack.stop()
        if not voice.SPEAKING.is_set():
            state.update(activity="idle", activity_at=time.time())


def greet():
    """At start only what is useful: today's reminders, if there are any."""
    now = datetime.now()
    today = [r for r in reminders.pending() if datetime.fromisoformat(r["due"]).date() == now.date()]
    if today:
        voice.say(f"You have {len(today)} reminder{'s' if len(today) > 1 else ''} today.")


def _on_signal(signum, frame):
    sys.exit(0)


def start(watch_reminders=True):
    state.update(paused=False)
    threads.attach()
    threads.changed.append(facts.on_new_chat)
    threads.rollover()
    facts.watch()
    atexit.register(brain.finish)
    atexit.register(mpvctl.stop)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _on_signal)
    if watch_reminders:
        reminders.watch(reminders.notify)
        digest.watch(lambda text: voice.say(voice.Full(text)))
        monitor.watch()
    rag.start()
    telegram.start()
    routine_runner.start(lambda text: voice.say(voice.Full(text)))
    pomodoro.resume()
    dictate.start(voice.say)
    ptt.start()
    web_agent.start_hotkey()
    companion.start()
    proactive.start()
    if guard.enabled():
        guard.start()
    clipwatch.start()
    threading.Thread(target=command_loop, daemon=True).start()
    threading.Thread(target=brain.warm, daemon=True).start()
    threading.Thread(target=lambda: (brain.ollama_model_in_use(), brain.preload_local()), daemon=True).start()
    voice.warm()


def check_stop_key(seen):
    """Kill mpv when the STOP button, Ctrl+. or voice --stop set a newer stop_at. Returns the newest stop_at seen."""
    at = float(state.read()["stop_at"] or 0)
    if at > seen:
        mpvctl.stop()
        web_agent.abort()
        return at
    return seen


def command_loop():
    """Runs commands typed into the palette, which sends them through the shared state file."""
    last = 0.0
    stopped = float(state.get("stop_at") or 0)
    while True:
        time.sleep(0.5)
        st = state.read()
        stopped = check_stop_key(stopped)
        if st["command"] and st["command_at"] > last:
            last, text = st["command_at"], st["command"]
            state.update(command="")
            try:
                handle(text)
            except Exception as e:
                print(f"  (palette command failed: {type(e).__name__})")


def listen():
    greet()
    voice.wait()
    from ..voice.ears import Ears
    Ears(handle).run()


def utf8_streams():
    """Printing Hindi, Kannada or a smart quote must never crash a log line, whatever the terminal's locale says."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


HELP = """usage: python -m jarvis.main [option]

  (no option)  open the edge pill: status, usage rings and a gear that opens the main window
  --text       type commands in the terminal instead of speaking
  --no-ui      run without a window (voice only)
  --help       show this text
"""


def main():
    if "--help" in sys.argv or "-h" in sys.argv:
        print(HELP)
        return
    utf8_streams()
    if "--text" not in sys.argv and "--no-ui" not in sys.argv:
        from ..ui import app as ui_app
        from ..ui.glass import Glass
        return ui_app.run(lambda: Glass(None))
    start()
    if "--text" in sys.argv:
        print("text mode: type a command, Ctrl+C to stop")
        while True:
            try:
                text = input("\nYou: ")
            except (KeyboardInterrupt, EOFError):
                print("\nbye")
                return
            if text.strip():
                handle(text.strip())
                voice.wait()
    listen()


if __name__ == "__main__":
    main()
