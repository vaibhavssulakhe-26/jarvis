"""Checks that only real preview image paths are exempt from masking and everything else still is.
Run: python scripts/redact_check.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import redact  # noqa: E402
from jarvis.ui import privacy  # noqa: E402

bad = []


def check(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        bad.append(name)


path = "/tmp/jarvis-previews/20261207123456abcdef1234567890abcdef12/image.png"
for label, fn in (("redact", redact.mask), ("privacy", privacy.show)):
    check(f"{label}: a preview path comes through unchanged", fn(f"Image ready {path} done") == f"Image ready {path} done")
    if fn is redact.mask:
        glued = fn(f"{path}?token=sk-abcdef1234567890abcdef1234567890")
        check("redact: a key glued after the path is still masked", "sk-abcdef" not in glued and glued.startswith(path))
        check("redact: a long token in a non-image name is masked", "abcdef1234567890abcdef1234567890" not in fn("/tmp/jarvis-previews/abcdef1234567890abcdef1234567890"))
    check(f"{label}: a phone number after the path is masked", "9876543210" not in fn(f"{path} call +91 9876543210"))
    check(f"{label}: a literal control character cannot swap in a path", "\x01" not in fn("a\x01b " + path) and fn("a\x01b " + path).startswith("ab "))
check("redact: keys are masked elsewhere", "[key]" in redact.mask("key sk-abcdef1234567890abcdef1234567890"))
check("redact: emails are masked", "[email]" in redact.mask("me@example.com"))
print(f"{len(bad)} failure(s)" if bad else "all redaction checks passed")
sys.exit(1 if bad else 0)
