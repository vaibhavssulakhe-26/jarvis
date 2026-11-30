"""No tracked file may match .env* except .env.example, and a new profile env file must be ignored. Needs git; skips outside a work tree.
Run: python scripts/secrets_check.py"""
import fnmatch
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
bad = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        bad.append(name)


def git(*args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")


if git("rev-parse", "--is-inside-work-tree").returncode != 0:
    print("skip  not a git work tree")
    sys.exit(0)

tracked = git("ls-files").stdout.splitlines()
env_files = [f for f in tracked if fnmatch.fnmatch(Path(f).name, ".env*") and Path(f).name != ".env.example"]
check("no tracked file matches .env* except .env.example", not env_files, ", ".join(env_files))
check(".env.example is tracked", ".env.example" in tracked)
for name in (".env", ".env.sister", ".env.work"):
    check(f"{name} is ignored", git("check-ignore", "-q", name).returncode == 0)
check(".env.example is not ignored", git("check-ignore", "-q", ".env.example").returncode != 0)
sys.exit(1 if bad else 0)
