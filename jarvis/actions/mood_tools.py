"""Spoken or typed requests for a delivery mood: "talk excited", "be stern", "talk normal"."""
from ..voice import mood
from .tools import ToolError, tool


@tool("set_mood", 'args {"mood": "calm, upbeat, stern, playful or normal"} - change how the voice sounds for this session; for "talk excited", "be stern", "sound calm", "talk normal"')
def set_mood(args):
    wanted = str((args or {}).get("mood") or "").strip().lower()
    wanted = mood.WORDS.get(wanted, wanted)
    if wanted not in mood.MOODS and wanted != "normal":
        raise ToolError("I can sound calm, upbeat, stern or playful, or go back to normal.")
    if not mood.enabled():
        raise ToolError("Mood voices are switched off. Turn them on in Settings, Customization, or put MOOD_VOICE=on in the .env file.")
    mood.set_session(wanted)
    return "Back to my normal voice." if wanted == "normal" else f"Okay, I will sound {wanted}."
