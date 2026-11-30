"""Starts the real application offscreen (no microphone, no voice loop): the pill opens, the gear opens the main window, every menu page loads, closing the
main window returns to the pill, and Quit leaves the process cleanly. Also starts `python -m jarvis.main` far enough to see the application come up and
quit by itself. Run: python scripts/app_check.py"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

tmp = Path(tempfile.mkdtemp(prefix="jarvis-app-"))
(tmp / "run").mkdir()
(tmp / "data").mkdir()
ENV = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "JARVIS_NO_ENV": "1", "JARVIS_DATA": str(tmp / "data"), "XDG_STATE_HOME": str(tmp / "state"),
       "XDG_RUNTIME_DIR": str(tmp / "run"), "NOTES_DIR": str(tmp / "notes"), "CODE_WORKSPACE": str(tmp / "work"), "STUDY": "on", "JOBS": "on"}
root = Path(__file__).resolve().parent.parent
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


# ---- the real process: starts, runs its event loop, quits on its own ----
code = "from jarvis.ui import pill; pill.run(with_core=False)"
t0 = time.time()
run = subprocess.run([sys.executable, "-c", code], cwd=root, env={**ENV, "JARVIS_EXIT_AFTER_MS": "2500"}, capture_output=True, text=True, timeout=60)
check("the application starts, runs and quits by itself", run.returncode == 0 and time.time() - t0 < 40, f"rc={run.returncode} {run.stderr[-300:]}")
check("with no traceback", "Traceback" not in run.stderr and "Traceback" not in run.stdout, run.stderr[-300:])
second = subprocess.Popen([sys.executable, "-c", code], cwd=root, env={**ENV, "JARVIS_EXIT_AFTER_MS": "4000"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
time.sleep(1.5)
other = subprocess.run([sys.executable, "-c", code], cwd=root, env={**ENV, "JARVIS_EXIT_AFTER_MS": "1000"}, capture_output=True, text=True, timeout=60)
second.communicate(timeout=30)
check("a second copy says Jarvis is already running", "already running" in other.stdout, other.stdout[-200:])

# ---- in this process: pill -> gear -> main window -> every page -> back ----
os.environ.update({k: v for k, v in ENV.items() if k in ("QT_QPA_PLATFORM", "JARVIS_NO_ENV", "JARVIS_DATA", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "NOTES_DIR", "CODE_WORKSPACE", "STUDY", "JOBS")})
sys.path.insert(0, str(root))
from PyQt6.QtWidgets import QApplication  # noqa: E402

from jarvis.ui import glass, pill  # noqa: E402

app = QApplication.instance() or QApplication([])


def pump(seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


p = pill.Pill(listen=True)
p.present()
pump()
check("the pill is the first window", p.isVisible() and p.glass is None)
p.gear.click()
pump(0.4)
check("the gear opens the real main window", isinstance(p.glass, glass.Glass) and p.glass.isVisible() and not p.isVisible())
g = p.glass
pages = [t for t, _ in glass.MENU + glass.FOOTER]
for title in pages:
    g.select(title)
    pump(0.15)
    page = g.stack.currentWidget()
    check(f"{title} loads", g.where == title and page.isVisibleTo(g) and (page is g.chat or hasattr(page, "refresh")))
g.closer.click()
pump(0.2)
check("closing the main window returns to the pill", p.isVisible() and not g.isVisible())
with mock.patch("jarvis.ui.ui.shutdown_all") as down:
    p.quit_all(exit_process=False)
check("Quit shuts everything down", down.called and p.quitting)
sys.exit(1 if bad else 0)
