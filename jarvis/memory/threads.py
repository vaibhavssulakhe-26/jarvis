"""Chat threads: one shared conversation for typed and spoken messages, saved redacted in data/chats/<id>.json.
`attach()` listens to the event bus ("you", "jarvis", "tier"), so anything said or typed lands in the current thread."""
import re
import threading
import time
from datetime import datetime

from .. import redact
from ..actions import events
from ..core import config, jsonfile
from ..core.errors import swallowed

KEEP = 400
SUMMARY_CHARS = 500
_lock = threading.RLock()
_cur = {"id": None, "tier": "", "pending": None}
_unsaved = {}  # blank threads not yet written to disk (no message yet): kept in memory only, never listed
changed = []


def folder():
    return config.DATA / "chats"


def _path(tid):
    return folder() / f"{tid}.json"


def _stamp():
    return datetime.now().isoformat(timespec="seconds")


def _blank():
    tid = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return {"id": tid, "title": "New chat", "created": _stamp(), "updated": _stamp(), "extracted": 0, "messages": []}


def _notify(kind, **info):
    for fn in list(changed):
        try:
            fn(kind, info)
        except Exception as exc:
            swallowed("memory.threads._notify", exc)


def save(thread):
    thread["updated"] = _stamp()
    jsonfile.write(_path(thread["id"]), thread)
    _unsaved.pop(thread["id"], None)


def load(tid):
    if tid in _unsaved:
        return _unsaved[tid]
    data = jsonfile.read(_path(tid), None, dict)
    return data if data and isinstance(data.get("messages"), list) else None


def listing():
    """[{id, title, updated, count}] newest first."""
    rows = []
    try:
        names = sorted(folder().glob("*.json"))
    except OSError:
        return rows
    for p in names:
        t = jsonfile.read(p, None, dict)
        if t and "messages" in t:
            rows.append({"id": t.get("id", p.stem), "title": t.get("title", "Chat"), "updated": t.get("updated", ""), "count": len(t["messages"])})
    return sorted(rows, key=lambda r: r["updated"], reverse=True)


def current():
    """The thread being written to: the last one used, or a new one when there is none yet."""
    with _lock:
        t = load(_cur["id"]) if _cur["id"] else None
        if t is None:
            rows = listing()
            t = load(rows[0]["id"]) if rows else None
        if t is None:
            t = _blank()
            _unsaved[t["id"]] = t
        _cur["id"] = t["id"]
        return t


def new_chat():
    """Start an empty thread (kept in memory only until its first message, so abandoned new chats
    never clutter the listing as "New chat (0)"). The one being left is mined for facts first (see facts.extract_thread)."""
    with _lock:
        old = current()
        t = _blank()
        _cur["id"] = t["id"]
        _unsaved[t["id"]] = t
    _notify("new", id=t["id"], old=old["id"])
    return t


def switch(tid):
    with _lock:
        t = load(tid)
        if t is None:
            return None
        _cur["id"] = tid
    _notify("switch", id=tid)
    return t


def delete(tid):
    with _lock:
        _unsaved.pop(tid, None)
        try:
            _path(tid).unlink()
        except OSError:
            pass
        if _cur["id"] == tid:
            _cur["id"] = None
    _notify("delete", id=tid)


def _day(thread):
    """The date of the last message, or of the thread's creation when it has none."""
    stamp = thread["messages"][-1]["at"] if thread["messages"] else thread.get("created", "")
    try:
        return datetime.fromisoformat(stamp).date()
    except ValueError:
        return datetime.now().date()


def rollover(now=None):
    """Start a new chat when the current one has messages from an earlier day, so each day has its own thread. Returns True when it did."""
    with _lock:
        t = current()
        today = (now or datetime.now()).date()
        if t["messages"] and _day(t) < today:
            new_chat()
            return True
    return False


ERROR_REPLY = re.compile(r"\b(?:could not|couldn't|can't|cannot|did not work|something broke|failed|is down|not reachable|no brain|timed out|"
                         r"warming up|rate limited|out of memory|refused|try again|not set up|not installed)\b", re.I)


def is_error_reply(text):
    """True for a reply that reports a fault: the request being answered was marked failed, or the words say so."""
    from .. import traces
    return traces.current_failed() or bool(ERROR_REPLY.search(str(text)))


def add(role, text, via="spoken", tier="", error=False):
    """Append one message (redacted) and return it. Empty text is ignored. An error reply identical to the last assistant message is not added
    again: that message gets a count instead (`count`, shown as a multiplier), and listeners hear an "update"."""
    text = redact.mask(str(text)).strip()
    if not text:
        return None
    with _lock:
        rollover()
        t = current()
        if role == "assistant" and error:
            prev = next((m for m in reversed(t["messages"]) if m["role"] == "assistant"), None)
            if prev and prev.get("error") and prev["text"] == text:
                prev["count"] = int(prev.get("count", 1)) + 1
                prev["at"] = _stamp()
                save(t)
                _notify("update", id=t["id"], message=prev)
                return prev
        msg = {"role": role, "text": text, "at": _stamp(), "via": via}
        if error and role == "assistant":
            msg["error"] = True
        if tier:
            msg["tier"] = tier
        t["messages"].append(msg)
        del t["messages"][:-KEEP]
        if t["title"] == "New chat" and role == "user":
            t["title"] = text[:48]
        save(t)
    _notify("message", id=t["id"], message=msg)
    return msg


def on_event(kind, text):
    if kind == "tier":
        _cur["tier"] = text
    elif kind == "you":
        via = events.via[0]
        events.via[0] = "spoken"
        add("user", text, via)
    elif kind == "jarvis":
        tier, _cur["tier"] = _cur["tier"], ""
        add("assistant", text, tier=tier, error=is_error_reply(text))


def attach():
    if on_event not in events.listeners:
        events.listeners.append(on_event)


def active():
    """True when the thread recorder is listening, so chat history comes from the thread."""
    return on_event in events.listeners




def summary(old):
    """A plain summary of older messages: what the user said, one clipped phrase each. No model call."""
    bits = []
    for m in old:
        if m["role"] == "user":
            line = " ".join(m["text"].split())[:70]
            bits.append(line)
    text = "; ".join(bits)
    while len(text) > SUMMARY_CHARS and bits:
        bits.pop(0)
        text = "; ".join(bits)
    return text


def context(turns=12, per_message=700, skip_last=None):
    """Messages for the model: the last `turns` turns (user and assistant pairs, 2 * turns messages) and, when the thread is longer, a
    one-line summary of what came before. `skip_last` drops the final user message when it is the question being answered now."""
    msgs = [m for m in current()["messages"] if m["role"] in ("user", "assistant") and not m.get("error")]
    if skip_last and msgs and msgs[-1]["role"] == "user" and msgs[-1]["text"].strip() == redact.mask(str(skip_last)).strip():
        msgs = msgs[:-1]
    keep = msgs[-2 * turns:]
    old = msgs[:-2 * turns]
    out = []
    if old:
        out.append({"role": "system", "content": "Earlier in this conversation the user said: " + summary(old)})
    out += [{"role": m["role"], "content": m["text"][:per_message]} for m in keep]
    return out


def user_texts(thread=None, start=0):
    t = thread or current()
    return [m["text"] for m in t["messages"][start:] if m["role"] == "user"]


def idle_seconds():
    t = current()
    if not t["messages"]:
        return 0.0
    try:
        return time.time() - datetime.fromisoformat(t["messages"][-1]["at"]).timestamp()
    except ValueError:
        return 0.0
