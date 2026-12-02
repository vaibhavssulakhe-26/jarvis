"""focus_check and schedule_check must not depend on the real clock. Each is run in a child process whose clock has been moved to an awkward moment
(the last seconds of a day, of a month, of a year, and a leap day) and keeps running from there, so a check that read the real hour or date, or crossed
midnight halfway, would fail here. Run: python scripts/clock_check.py"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
MOMENTS = ("2026-12-31 23:59:57", "2027-01-01 00:00:02", "2028-02-29 23:59:58", "2026-03-11 03:00:00")
CHECKS = ("focus_check", "schedule_check")
HARNESS = ("import runpy, sys\nfrom datetime import datetime\nsys.path.insert(0, 'scripts')\nfrom fakes import clock\n"
           "clock.shift(datetime.fromisoformat(sys.argv[1]))\nsys.argv = [sys.argv[2]]\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
bad = []

for check_name in CHECKS:
    for moment in MOMENTS:
        scratch = tempfile.mkdtemp(prefix="jarvis-clock-")
        env = {**os.environ, "JARVIS_NO_ENV": "1", "JARVIS_DATA": scratch, "XDG_STATE_HOME": scratch, "XDG_RUNTIME_DIR": scratch, "QT_QPA_PLATFORM": "offscreen"}
        out = subprocess.run([sys.executable, "-c", HARNESS, moment, f"scripts/{check_name}.py"], cwd=root, env=env, capture_output=True, text=True, timeout=180)
        ok = out.returncode == 0
        print(("ok   " if ok else "FAIL ") + f"{check_name} with the clock at {moment}")
        if not ok:
            bad.append((check_name, moment))
            print("\n".join((out.stdout + out.stderr).splitlines()[-12:]))
print("failures:", len(bad))
sys.exit(1 if bad else 0)
