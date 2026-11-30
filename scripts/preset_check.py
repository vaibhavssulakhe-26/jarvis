"""Checks the persona presets (JARVIS, FRIDAY, KAREN, E.D.I.T.H.): each has its own wording, voice and speed, the choice is saved in the user's
settings, the humour and mood rules still apply on top, the default is unchanged, and the optional "thinking" line is off unless asked for and only
spoken when nothing arrives in time. Run: python scripts/preset_check.py"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-preset-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), USER_NICKNAME="Vib")
(tmp / "data").mkdir()
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from jarvis.actions import events  # noqa: E402
from jarvis.brain import brain  # noqa: E402
from jarvis.core import config, persona, presets, thinking  # noqa: E402
from jarvis.voice import tts, voices  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


keys = [k for k in presets.PRESETS if k]
check("four presets besides the default", keys == ["jarvis", "friday", "karen", "edith"] and presets.label("edith") == "E.D.I.T.H.")
check("the default is the original style", persona.load()["preset"] == "" and presets.get()["name"] == "Default")
default_full = persona.prompt("hello", "full")
default_short = persona.prompt("hello", "short")
check("the default prompt is unchanged", persona.FULL[persona.level("hello")] in default_full and persona.SHORT[persona.level("hello")] in default_short)

texts = {}
for k in keys:
    persona.save(preset=k)
    full, short = persona.prompt("hello", "full"), persona.prompt("hello", "short")
    texts[k] = full
    check(f"{k}: its own wording in both sizes", presets.PRESETS[k]["full"] in full and presets.PRESETS[k]["short"] in short and full != default_full)
    check(f"{k}: still recognised as the chat persona prompt", persona.is_prompt(full) and persona.is_prompt(short))
    check(f"{k}: the short prompt stays small", brain.estimate([{"content": short}]) < 140, str(brain.estimate([{"content": short}])))
check("the presets read differently from each other", len(set(texts.values())) == 4)
check("JARVIS is clipped and EDITH is tactical", "Clipped" in texts["jarvis"] and "tactical" in texts["edith"].lower())

# humour and mood rules still apply
persona.save(preset="friday", humour="sarcastic")
check("humour level still shapes the prompt", persona.HUMOUR_LINE["sarcastic"].split("{")[0] in persona.prompt("hello", "full"))
stressed = persona.prompt("I am so stressed about my exams", "full")
check("a stressed message still turns the jokes off", persona.MOOD_LINES["kind"].replace("{pet}", "Vib") in stressed and persona.HUMOUR_LINE["normal"].split("{")[0] in stressed)
persona.save(humour="normal")
check("normal humour allows no jokes", "No jokes" in persona.prompt("hello", "full"))

# saved per user, with the voice and speed bound
persona.save(preset="")
fake = {"en_US-ryan-medium": Path("r.onnx"), "en_GB-alba-medium": Path("a.onnx"), "en_US-amy-medium": Path("m.onnx")}
with mock.patch.object(voices, "installed", lambda: fake):
    chosen = presets.select("friday")
    check("selecting a preset switches to its first installed voice", chosen == "en_US-amy-medium" and voices.current_name() == "en_US-amy-medium", chosen)
    check("a preset whose voices are missing keeps the current voice", presets.select("jarvis") == "en_US-ryan-medium" and voices.current_name() == "en_US-ryan-medium")
    presets.select("")
check("the choice is saved in the user's settings file", json.loads((config.DATA / "settings.json").read_text(encoding="utf-8"))["persona"]["preset"] == "")
presets.select("edith")
check("and read back after a restart", persona.load()["preset"] == "edith")
os.environ["VOICE_SPEED"] = "1"
base = round(0.92 / voices.speed(), 3)
check("a faster preset speaks faster", voices.length_scale() < base and abs(voices.length_scale() - round(0.92 / (voices.speed() * 1.1), 3)) < 0.002)
persona.save(preset="")
check("the default speed is unchanged", voices.length_scale() == base)
persona.save(preset="karen")
check("the cloud voice style carries the preset's tone", presets.PRESETS["karen"]["tone"] in tts.style("normal"))
persona.save(preset="")
check("the default style is unchanged", tts.style("normal") == tts.STYLES["normal"])
persona.save(preset="not-a-preset")
check("an unknown preset falls back to the default", persona.load()["preset"] == "")

# the thinking line
said = []
a = thinking.Ack(said.append, seconds=0.2)
time.sleep(0.5)
a.stop()
check("off by default: nothing is said", said == [] and a.timer is None)
persona.save(preset="edith", ack=True)
a = thinking.Ack(said.append, seconds=0.2)
time.sleep(0.5)
a.stop()
check("on: a slow answer gets the preset's short line", said == ["Processing."], str(said))
said.clear()
a = thinking.Ack(said.append, seconds=0.3)
events.emit("stream", "Hello")
time.sleep(0.6)
a.stop()
check("a reply that starts in time cancels it", said == [])
a = thinking.Ack(said.append, seconds=0.3, busy=lambda: True)
time.sleep(0.6)
a.stop()
check("it never talks over speech already playing", said == [])
a = thinking.Ack(said.append, seconds=0.3)
a.stop()
time.sleep(0.5)
check("stopping it cancels the timer and the listener", said == [] and a.on_event not in events.listeners)
sys.exit(1 if bad else 0)
