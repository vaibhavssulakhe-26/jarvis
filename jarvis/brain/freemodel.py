"""The free Nemotron model on OpenRouter, for coding requests only.

It is never the default and never used for chat, notes, mail, messages or anything that carries memory. The provider logs the prompts
of free models, so every prompt is masked first (`clean`). The option exists only when OpenRouter's own model list contains the slug;
the list is the cached one the Models page loads, so nothing is assumed.
"""
import time

from .. import redact
from ..core import config, jsonfile

SLUG = "nvidia/nemotron-3-ultra-550b-a55b:free"
LABEL = "free, provider logs prompts, about 50 requests a day"
PAUSE_SECONDS = 300
_rest = {"until": 0.0}


def _settings_path():
    return config.DATA / "settings.json"


def _usage_path():
    return config.DATA / "free-model-usage.json"


def listed():
    """True when the cached OpenRouter model list (loaded on the Models page) contains the slug."""
    cached = jsonfile.read(config.DATA / "openrouter-models.json", {}, dict)
    return any(isinstance(m, dict) and m.get("id") == SLUG for m in cached.get("models") or [])


def selected():
    return bool(jsonfile.read(_settings_path(), {}, dict).get("free_coding"))


def set_selected(on):
    """Save the choice. Turning it on needs the slug in OpenRouter's list; the answer says why when it is not."""
    if on and not listed():
        raise ValueError("OpenRouter's model list does not include " + SLUG + ", so the option stays off. Press Load OpenRouter models to refresh the list.")
    data = jsonfile.read(_settings_path(), {}, dict)
    data["free_coding"] = bool(on)
    jsonfile.write(_settings_path(), data)
    return selected()


def cap():
    return config.safe_int("FREE_MODEL_DAILY", 45, 0, 100000)


def used_today():
    row = jsonfile.read(_usage_path(), {}, dict)
    return int(row.get("count", 0)) if row.get("day") == time.strftime("%Y-%m-%d") else 0


def count():
    jsonfile.write(_usage_path(), {"day": time.strftime("%Y-%m-%d"), "count": used_today() + 1})


def pause():
    _rest["until"] = time.time() + PAUSE_SECONDS


def usable():
    """May a coding request go to the free model right now?"""
    if config.offline() or not config.get("OPENROUTER_API_KEY"):
        return False
    if not selected() or not listed() or time.time() < _rest["until"]:
        return False
    return not (cap() and used_today() >= cap())


def clean(messages):
    """The messages with every text masked (keys, phone numbers, addresses), because the provider keeps free-model prompts."""
    out = []
    for m in messages:
        content = m.get("content")
        out.append({**m, "content": redact.mask(content) if isinstance(content, str) else content})
    return out


def state():
    """What the Models page shows: whether the option is offered, on, and how many of today's requests are left."""
    if not listed():
        return {"offered": False, "on": False, "note": "The free Nemotron coding model is not in OpenRouter's list right now, so the option is hidden."}
    left = max(0, cap() - used_today()) if cap() else None
    return {"offered": True, "on": selected(), "label": LABEL, "left": left,
            "note": f"Nemotron ({LABEL}). Coding only, never chat, notes, mail, messages or memory."}


def strip(models):
    """A model list without the coding-only slug, so it can never join the chat chain."""
    return [m for m in models if m != SLUG]
