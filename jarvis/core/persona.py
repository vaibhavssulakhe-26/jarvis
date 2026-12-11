"""How Jarvis talks: one persona text in three humour levels and three sizes (full, cloud, short for the small local model), plus the rule-based mood
check that turns the jokes off. Saved in data/settings.json under "persona": {"humour": ..., "cloud": ...}. No model call decides any of this."""
import re
import time

from . import config, jsonfile, presets, profile
from .errors import swallowed

LEVELS = {"normal": "Normal", "humorous": "Humorous", "sarcastic": "Sarcastic-friendly"}
DEFAULT_LEVEL = "sarcastic"
listeners = []
last = {"level": None, "at": 0.0}

STRESS = re.compile(r"\b(?:exams?|tests?|tired|exhausted|stress(?:ed|ful)?|anxious|anxiety|worried|worry|panic(?:king)?|overwhelmed|sad|depressed|lonely|"
                    r"crying|cry|upset|failing|failed|fail|can'?t sleep|cannot sleep|no sleep|burn(?:ed|t)? out|burnout|hopeless|give up|stuck and|i hate my)\b", re.I)
SERIOUS = re.compile(r"\b(?:exams?|marks|grades?|results?|family|mom|mum|mother|dad|father|parents?|brother|sister|grand(?:ma|pa|mother|father)|"
                     r"health|sick|ill(?:ness)?|doctor|hospital|medicine|medication|pain|fever|surgery|cancer|"
                     r"money|salary|rent|loan|debt|fees?|bills?|broke|afford)\b", re.I)

FULL = {
    "sarcastic": ("Talk like a close, witty friend: warm, quick, a little sarcastic, never mean. Short spoken sentences, contractions. "
                  "At most one light joke or playful jab per reply, then the real answer."),
    "humorous": ("Talk like a close, funny friend: warm, quick, playful, never mean. Short spoken sentences, contractions. "
                 "At most one light joke per reply, then the real answer."),
    "normal": ("Talk like a close friend: warm, quick and plain. Short spoken sentences, contractions. "
               "No jokes or jabs unless {pet} makes one first."),
}
TAIL = ("No emojis. Short spoken sentences; brief lists/code on screen where useful. No jokes if stressed/sad, or on exams/family/health/money. "
        "Say when unsure. Answer completely - every needed step/number, length follows the question. Don't just agree: name the strongest point, "
        "main flaw/risk and verdict; if flawed/vague, say what's missing, propose better, ask one question. DO tool tasks and report results; never say tools cannot.")
SHORT = {
    "sarcastic": "Warm and quick, a little cheeky at most, never mean. At most one light joke, then the real answer.",
    "humorous": "Warm and quick, a little playful, never mean. At most one light joke, then the real answer.",
    "normal": "Warm, quick and plain. No jokes unless {pet} jokes first.",
}
SHORT_TAIL = ("Short sentences as needed. No emojis/markdown. Kind if stressed; no jokes on exams/family/health/money. "
              "Say when unsure. Be complete. Don't just agree: name flaw/verdict. Do tool tasks.")
# with a preset the preset describes the voice and these lines only set how much humour it may use
HUMOUR_LINE = {"sarcastic": "A little dry wit is welcome: at most one light jab per reply, never mean, then the real answer.",
               "humorous": "At most one light joke per reply, then the real answer.", "normal": "No jokes unless {pet} makes one first."}
SHORT_HUMOUR = {"sarcastic": "At most one light jab, never mean.", "humorous": "At most one light joke.", "normal": "No jokes unless {pet} jokes first."}
MOOD_LINES = {
    "kind": "{pet} sounds stressed or sad right now: be kind and direct this turn, with no jokes and no sarcasm.",
    "serious": "This topic is serious: no jokes and no sarcasm this turn.",
}


def _path():
    return config.DATA / "settings.json"


def load():
    data = jsonfile.read(_path(), {}, dict).get("persona")
    data = data if isinstance(data, dict) else {}
    level = data.get("humour")
    return {"humour": level if level in LEVELS else DEFAULT_LEVEL, "cloud": bool(data.get("cloud", False)), "preset": presets.valid(data.get("preset", "")),
            "ack": bool(data.get("ack", False))}


def save(humour=None, cloud=None, preset=None, ack=None):
    cur = load()
    if humour is not None:
        cur["humour"] = humour if humour in LEVELS else DEFAULT_LEVEL
    if cloud is not None:
        cur["cloud"] = bool(cloud)
    if preset is not None:
        cur["preset"] = presets.valid(preset)
    if ack is not None:
        cur["ack"] = bool(ack)
    data = jsonfile.read(_path(), {}, dict)
    data["persona"] = cur
    jsonfile.write(_path(), data)
    for fn in list(listeners):
        try:
            fn(cur)
        except Exception as exc:
            swallowed("core.persona.save", exc)
    return cur


def cloud_allowed():
    """'Personality uses cloud': humour-heavy chat may go to the cloud model. Off unless the user turned it on."""
    return load()["cloud"]


def mood(text):
    """'kind' when the message has stress words, 'serious' when the topic is exams, family, health or money, else ''. Words only, no model."""
    t = str(text or "")
    if STRESS.search(t):
        return "kind"
    return "serious" if SERIOUS.search(t) else ""


def level(text=""):
    """The humour level for this turn: the saved one, or normal when the mood rule says no jokes, or when the saved personality is a formal or concise one."""
    if mood(text) or profile.load()["personality"] in ("formal", "concise", "coach"):
        return "normal"
    return load()["humour"]


def heavy(text=""):
    """True when this turn is meant to be funny (a humour level above normal and no mood rule): the only chat that may use the cloud."""
    return level(text) != "normal"


def pet():
    return config.PET_NAME or config.SHORT_NAME or "the user"


def prompt(text="", tier="full"):
    """The persona paragraph for a prompt. tier: 'full' and 'cloud' use the whole text, 'short' (the local model) is about 100 tokens with humour capped at light."""
    name, who = config.ASSISTANT, pet()
    lvl = level(text)
    last.update(level=lvl, at=time.time())
    preset = presets.get()
    if tier == "short":
        style = f"{preset['short']} {SHORT_HUMOUR[lvl]}" if preset["short"] else SHORT[lvl]
        body = f"You are {name}, {who}'s sidekick. " + style + " " + SHORT_TAIL
    else:
        style = f"{preset['full']} {HUMOUR_LINE[lvl]}" if preset["full"] else FULL[lvl]
        body = f"You are {name}, {who}'s sidekick. " + style + " " + TAIL
    kind = mood(text)
    if kind:
        body += " " + MOOD_LINES[kind]
    return body.replace("{pet}", who)


def is_prompt(content):
    """True for a system text that starts with the persona paragraph (plain chat), as opposed to a tool plan or another task."""
    return str(content).startswith(f"You are {config.ASSISTANT}, ") and "sidekick." in str(content)[:120]


def spoken_level():
    """The humour level of the reply being spoken: the one the last prompt used (a mood turn is normal), else the saved level."""
    return last["level"] if last["level"] and time.time() - last["at"] < 300 else load()["humour"]
