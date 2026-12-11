"""The orb: every status state has its own look, the look is plain arithmetic, painting offscreen never crashes, hidden orbs do not animate and
reduced motion gives one still look. Run: python scripts/orb_check.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="jarvis-orb-"))
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_RUNTIME_DIR=str(tmp), XDG_STATE_HOME=str(tmp), QT_QPA_PLATFORM="offscreen")
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from jarvis.ui import design, orb, status  # noqa: E402

app = QApplication([])
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


states = list(status.STATES)
looks = {s: orb.look(s, 0.5, 1.0) for s in states}
check("every status state has a look", set(looks) == set(states))
check("look values stay in bounds", all(0 <= lk.glow <= 1.0 and 0 <= lk.eyes <= 1.3 and 0 <= lk.mouth <= 1 and -1 <= lk.dx <= 1 for lk in looks.values()))
check("muted and idle eyes are nearly shut", looks["muted"].eyes < 0.2 and looks["idle"].eyes < 0.4 and looks["listening"].eyes > 1.0)
check("error uses the error tone and a sad mouth", looks["error"].tone == "error" and looks["error"].sad > 0.5)
check("offline is tilted and amber", looks["offline"].tone == "warn" and looks["offline"].tilt != 0)
check("listening glows more than waiting", orb.look("listening", 0, 1.0).glow > orb.look("waiting", 0, 1.0).glow)
check("thinking eyes shift over time", len({round(orb.look("thinking", 0, t / 4).dx, 2) for t in range(8)}) > 3)
check("thinking eyes look up", orb.look("thinking", 0, 0).dy < 0)
check("the mouth follows the speech level", orb.look("speaking", 0.9, 0).mouth > orb.look("speaking", 0.2, 0).mouth > 0)
check("with no level the speaking mouth pulses", len({round(orb.look("speaking", 0.0, t / 10).mouth, 2) for t in range(12)}) > 3)
check("the beat stays gentle", all(0 <= orb.pulse(t / 20) <= 0.75 for t in range(60)))
blinks = [orb.blink(t / 100) for t in range(0, 900)]
check("eyes blink now and then", max(blinks) > 0.9 and min(blinks) == 0 and sum(1 for b in blinks if b > 0.5) < 80)
still = {orb.look("speaking", 0.0, t, animate=False).mouth for t in (0, 1.3, 2.7)} | {orb.look("thinking", 0, t, animate=False).dx for t in (0, 1.3)}
check("reduced motion gives a still look", len({orb.look("waiting", 0, t, animate=False).eyes for t in (0, 1.3, 4.3)}) == 1 and len(still) <= 2, str(still))

w = orb.OrbWidget(160)
check("the frame rate is capped at 30", w.timer.interval() >= 33, str(w.timer.interval()))
check("a hidden orb does not run its timer", not w.timer.isActive())
for s in states:
    w.set_state(s)
    w.set_level(0.6)
    w.clock = 2.0
    img = w.grab().toImage()
    check(f"offscreen paint works: {s}", not img.isNull() and w.errors == 0)
w.show()
app.processEvents()
check("a visible orb animates", w.timer.isActive())
w.hide()
check("hiding stops the timer", not w.timer.isActive())
w.set_state("speaking")
check("the accessible text names the state, once per change", "speaking" in w.accessibleDescription().lower())
check("big and small sizes both paint", all(not orb.OrbWidget(n).grab().isNull() for n in (36, 170, 300)))

w.draw = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
w.grab()
check("a paint error is caught", w.errors >= 1)

design.set_ui_flag("reduced_motion", True)
w2 = orb.OrbWidget(120)
w2.show()
app.processEvents()
check("reduced motion starts no timer", not w2.timer.isActive() and not w2.motion)
w2.set_state("thinking")
check("reduced motion still paints", not w2.grab().isNull())
design.set_ui_flag("reduced_motion", False)
design.set_ui_flag("low_power", True)
w3 = orb.OrbWidget(120)
check("low power slows the timer", w3.timer.interval() >= 100)
design.set_ui_flag("low_power", False)
w2.hide()
print(f"{len(bad)} failure(s)" if bad else "all orb checks passed")
sys.exit(1 if bad else 0)
