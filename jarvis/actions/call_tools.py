"""Starting and ending a hands-free call by a spoken or typed request. The window's Call button uses voice/call.py directly."""
from ..voice import call
from . import events
from .tools import tool


@tool("start_call", 'args {"scenario": "casual, english or character"} - start a hands-free voice call with no wake word needed; for "start a call", "let us talk"')
def start_call(args):
    key = str((args or {}).get("scenario") or "").strip().lower()
    key = {"practice": "english", "english practice": "english", "playful": "character", "chat": "casual"}.get(key, key)
    if call.active():
        return "We are already on a call. Say bye to end it."
    call.start("typed" if events.typed_turn[0] else "voice", key if key in call.SCENARIOS else None)
    label = call.SCENARIOS[call.scenario()][0].lower()
    return f"Call started, {label}. I am listening, so just talk. Say bye to end it."


@tool("end_call", 'args {} - end the hands-free voice call; for "end the call", "hang up"')
def end_call(args):
    return "Call ended." if call.end("ended by request") else "There is no call running."
