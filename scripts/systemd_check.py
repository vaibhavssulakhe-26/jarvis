"""The systemd units in systemd/: every ExecStart names a module that exists, paths are %h-relative (nothing absolute to one machine), and systemd-analyze
accepts them. The units point at %h/Documents/JARVIS/.venv/bin/python, which does not exist on a CI runner, so the copy that is verified has this checkout and
the running interpreter swapped in. systemd-analyze is skipped (and said so) where it is not installed. Run: python scripts/systemd_check.py"""
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:300] if detail and not ok else ""))
    if not ok:
        bad.append(name)


units = sorted((root / "systemd").glob("*.service")) + sorted((root / "systemd").glob("*.timer"))
check("there are units to check", len(units) >= 2, str(units))
try:
    # systemd-analyze rejects very long paths (its own socket path is built from the directory), so the
    # copies live in the short /tmp when that works and fall back to the default temp directory.
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-systemd-", dir="/tmp"))
except OSError:
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-systemd-"))
for unit in units:
    text = unit.read_text(encoding="utf-8")
    check(f"{unit.name} has no absolute home path", not re.search(r"/home/[a-z]", text), "use %h")
    for line in text.splitlines():
        if line.startswith("ExecStart="):
            parts = line.split("=", 1)[1].split()
            check(f"{unit.name} starts the project's own interpreter", parts[0] == "%h/Documents/JARVIS/.venv/bin/python", parts[0])
            module = parts[parts.index("-m") + 1] if "-m" in parts else ""
            check(f"{unit.name} runs a module that exists ({module})", bool(module) and importlib.util.find_spec(module) is not None)
    fixed = text.replace("%h/Documents/JARVIS/.venv/bin/python", sys.executable).replace("%h/Documents/JARVIS", str(root))
    (tmp / unit.name).write_text(fixed, encoding="utf-8")

for timer in (root / "systemd").glob("*.timer"):
    service = timer.with_suffix(".service")
    check(f"{timer.name} has its service", service.exists())

analyze = shutil.which("systemd-analyze")
if analyze:
    out = subprocess.run([analyze, "--user", "verify", *sorted(str(p) for p in tmp.iterdir())], capture_output=True, text=True, timeout=60)
    lines = [ln for ln in (out.stdout + out.stderr).splitlines() if ln.strip()]
    check("systemd-analyze verify accepts the units", out.returncode == 0 and not lines, "\n".join(lines[:6]))
else:
    print("skip systemd-analyze is not installed here; the paths and modules above were still checked")

print("failures:", len(bad))
sys.exit(1 if bad else 0)
