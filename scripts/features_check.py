"""Checks the feature registry (the menu search), the colour contrast of the design tokens, the voice theme commands and what the windows mask. No window is
built. Run: python scripts/features_check.py"""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp(prefix="jarvis-features-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp))
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import features  # noqa: E402
from jarvis.actions import tools  # noqa: E402
from jarvis.core import config, main as core  # noqa: E402
from jarvis.ui import design, glass, privacy  # noqa: E402

bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


# ---- contrast ----
for name, fg, bg in design.contrast_pairs():
    check(f"contrast {name} is at least 4.5", design.contrast(fg, bg) >= design.MIN_CONTRAST, f"{design.contrast(fg, bg):.2f}")
for pick in ("#1a1aff", "#7a0000", "#222222", "#00ff00"):
    check(f"a user accent {pick} is lifted to a readable colour", design.contrast(design.readable(pick), design.BG) >= design.MIN_CONTRAST)


# ---- palette search ----
reg = features.all_features(refresh=True)
ids = [f.id for f in reg]
check("the registry has no duplicate ids", len(ids) == len(set(ids)))
check("every tool is in the registry", all("tool:" + n in ids for n in tools.TOOLS))
check("every section entry names a page the main window can open", all(f.action[1] in [t for t, _ in glass.MENU + glass.FOOTER] for f in reg if f.action[0] == "page"))
for query, want in (("change assistant voice", "tool:change_voice"), ("delete memory", "tool:forget"), ("settings", "section:settings"),
                    ("setings", "section:settings"), ("reduce motion", "setting:reduced-motion"), ("low power", "setting:low-power-mode"),
                    ("web", "section:web-search"), ("open the notes", "section:notes"), ("media player", "section:media"), ("stats", "section:stats"),
                    ("run diagnostics", "tool:run_diagnostics"), ("mute", "tool:mute"), ("home", "section:home")):
    top = features.search(query)
    check(f"search '{query}' puts {want} first", bool(top) and top[0].id == want, top[0].id if top else "nothing")
check("a nonsense query finds nothing", features.search("qqxzv wwkj") == [])
check("an empty query lists the sections", all(f.group == features.SECTION for f in features.search("")) and len(features.search("")) >= 6)
about = features.search("about jarvis")
check("a feature that is not built is listed as unavailable", about and about[0].id == "planned:about-jarvis" and not about[0].available and about[0].why)
check("Study and Jobs are unavailable while their flags are off", not next(f for f in reg if f.id == "section:study").available and not next(f for f in reg if f.id == "section:jobs").available)
with mock.patch.object(config, "flag", lambda name, default=False: name == "STUDY"):
    now = features.build()
check("Study becomes available when STUDY=on", next(f for f in now if f.id == "section:study").available and not next(f for f in now if f.id == "section:jobs").available)
t0 = time.perf_counter()
for q in ("c", "ch", "cha", "chan", "change vo", "change voic"):
    features.search(q)
check("typing is answered fast", (time.perf_counter() - t0) / 6 < 0.05)


# ---- voice and typed theme commands ----
ran = []
for phrase, want in (("change theme to red", {"theme": "red"}), ("next theme", {"theme": "next"}), ("random theme", {"theme": "random"}),
                     ("set the colour to green", {"theme": "green"})):
    with mock.patch.object(core, "run_tool", lambda a, args, s: ran.append((a, args))), mock.patch.object(core.brain, "tool_turn", side_effect=AssertionError("brain")):
        core.direct(phrase)
    check(f"{phrase!r} routes to change_theme", ran and ran[-1] == ("change_theme", want), str(ran[-1:]))
heard = []
design.listeners.append(lambda: heard.append(1))
out = tools.TOOLS["change_theme"]["fn"]({"theme": "red"})
check("a colour word sets the accent and the open windows are told", out == "Theme changed to red." and design.settings()["accent"] == "#ff6b7a" and heard)
design.apply_theme("indigo")
tools.TOOLS["change_theme"]["fn"]({"theme": "next"})
check("next theme goes to the next one", design.settings()["background"] == "ocean" and design.settings()["accent"] == design.THEMES["ocean"]["accent"], str(design.settings()))
tools.TOOLS["change_theme"]["fn"]({"theme": "forest"})
check("a theme name sets accent and background together", design.settings()["background"] == "graphite")
tools.TOOLS["change_theme"]["fn"]({"theme": "random"})
check("random theme picks another one", design.settings()["accent"] != "#4de3b0" or design.settings()["background"] != "graphite")
try:
    tools.TOOLS["change_theme"]["fn"]({"theme": "plaid"})
    check("an unknown theme is refused", False)
except tools.ToolError:
    check("an unknown theme is refused", True)

# ---- what the windows show of private details ----
check("an email is masked", privacy.show("write to me@example.com") == "write to [email]")
check("a phone number is masked and a date is not", privacy.show("call +91 98765 43210 on 2026-11-30") == "call [number] on 2026-11-30", privacy.show("call +91 98765 43210 on 2026-11-30"))
privacy.set_reveal(True)
check("the reveal switch shows them", privacy.show("me@example.com") == "me@example.com")
privacy.set_reveal(False)
check("and hides them again", privacy.show("me@example.com") == "[email]")

sys.exit(1 if bad else 0)
