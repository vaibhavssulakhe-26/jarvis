"""Persona presets: JARVIS, FRIDAY, KAREN and E.D.I.T.H. Each one binds the wording of the persona prompt, a preferred voice, a speaking speed, the delivery
style of the optional cloud voice and a short line for "thinking". The humour level and the mood rules in persona.py still apply on top of a preset.
Data only; `select` saves the choice (settings.json "persona") and switches to the preset's voice when it is installed."""

DEFAULT = ""

PRESETS = {
    "": {"name": "Default", "full": "", "short": "", "voices": (), "speed": 1.0, "tone": "", "ack": "One moment.",
         "about": "A friendly, quick sidekick (the original style)."},
    "jarvis": {
        "name": "JARVIS",
        "full": "Calm, precise and efficient, like a butler-engineer. Clipped sentences, no filler and no exclamation marks. Report results, not feelings.",
        "short": "Calm, clipped, efficient. No filler.",
        "voices": ("jarvis", "en_GB-alan-medium", "en_US-ryan-medium"), "speed": 1.0,
        "tone": "calm, measured and precise, with dry composure", "mood": "calm", "ack": "One moment.",
        "about": "Calm, clipped and efficient."},
    "friday": {
        "name": "FRIDAY",
        "full": "Warm and quick, upbeat and human, a little more casual. Short lively sentences with contractions.",
        "short": "Warm, upbeat and quick.",
        "voices": ("en_US-amy-medium", "en_US-lessac-medium", "en_GB-alba-medium"), "speed": 1.1,
        "tone": "warm, upbeat and brisk", "mood": "upbeat", "ack": "On it.",
        "about": "Warmer and a little faster."},
    "karen": {
        "name": "KAREN",
        "full": "Friendly, light and encouraging, like a cheerful classmate. Short easy sentences with a smile in the words.",
        "short": "Friendly, light and encouraging.",
        "voices": ("en_US-amy-medium", "en_US-lessac-medium", "en_GB-alba-medium"), "speed": 1.05,
        "tone": "bright, friendly and light", "mood": "playful", "ack": "Hang on a sec.",
        "about": "Friendly and light."},
    "edith": {
        "name": "E.D.I.T.H.",
        "full": "Terse and tactical. Status-style lines: the result first, then one detail. Plain labels such as Done, Target set, Two options. No small talk.",
        "short": "Terse and tactical. Status-style lines, result first.",
        "voices": ("en_GB-alba-medium", "en_GB-alan-medium", "en_US-ryan-medium"), "speed": 1.1,
        "tone": "crisp, flat and tactical, like a status readout", "mood": "stern", "ack": "Processing.",
        "about": "Terse, tactical, status-style lines."},
}


def valid(key):
    return key if key in PRESETS else DEFAULT


def get(key=None):
    from . import persona
    return PRESETS[valid(persona.load()["preset"] if key is None else key)]


def label(key):
    return PRESETS[valid(key)]["name"]


def select(key):
    """Save the preset and switch to its first installed voice (the voice can still be changed afterwards in Settings). Returns the voice name or ''."""
    from ..voice import voices
    from . import persona
    key = valid(key)
    persona.save(preset=key)
    installed = voices.installed()
    for name in PRESETS[key]["voices"]:
        if name in installed:
            voices.choose(name)
            return name
    return ""
