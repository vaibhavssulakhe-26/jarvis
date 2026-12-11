"""WhatsApp messages and screenshots to saved contacts, sent through a virtual keyboard."""
import difflib
import re
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote

from .. import platform
from ..core import config, jsonfile
from ..voice import voice
from .tools import ToolError, _browser, capture_screen, heard_recently, tool

CONTACTS = config.DATA / "contacts.json"
CONTACT_ALIASES = {"mom": {"mum", "mummy", "mother", "mama", "amma", "ma"},
                   "dad": {"daddy", "father", "papa", "appa", "pa"}}


def _contacts():
    return jsonfile.read(CONTACTS, {}, dict)


def _find_contact(spoken):
    name = re.sub(r"[^a-z ]", "", str(spoken).lower()).strip()
    book = _contacts()
    if name in book:
        return name, book[name]
    for key, alts in CONTACT_ALIASES.items():
        if name == key or name in alts:
            for cand in (key, *alts):
                if cand in book:
                    return cand, book[cand]
    close = difflib.get_close_matches(name, list(book), n=1, cutoff=0.8)
    if close:
        return close[0], book[close[0]]
    return None, None


def _prepare_message(args, check=True):
    name, entry = _find_contact(args.get("contact", ""))
    if not entry or not str(entry.get("phone", "")).isdigit():
        known = ", ".join(_contacts()) or "nobody yet"
        raise ToolError(f"I do not have a number saved for {args.get('contact') or 'that contact'}. "
                        f"Saved contacts: {known}.")
    text = str(args.get("text") or "").strip()[:500]
    if not re.search(r"\w", text):
        raise ToolError("What should the message say? I will not send an empty message or just punctuation.")
    if check and not heard_recently(text):
        raise ToolError(f"I did not hear what the message to {name} should say. What should I write?")
    return name, entry["phone"], text


def _describe_message(args):
    name, phone, text = _prepare_message(args)
    args["_checked"] = True
    return f'I will send {name} this exact message on WhatsApp: "{text}".'


def _trusted(args):
    try:
        trusted = {x.strip().lower() for x in config.get("JARVIS_TRUSTED_CONTACTS").split(",") if x.strip()}
        name, entry = _find_contact(args.get("contact", ""))
        return bool(name and name in trusted and len(str(args.get("text", ""))) <= 120
                    and heard_recently(args.get("text", "")))
    except Exception:
        return False


PASTE_SETTLE = 0.8


def _focus_whatsapp(name):
    """Bring a WhatsApp/browser window forward if the window tools can see one. Best effort only."""
    try:
        for _ in range(8):
            aw = platform.active_window(max_age=0)
            if aw and any(w in f"{aw[0]} {aw[1]}".lower() for w in ("whatsapp", "chrome", "chromium")):
                return True
            try:
                ids = platform.window_find(("chrome", "Chrome", "Chromium"))
                if ids:
                    platform.window_activate(ids[0])
                    return True
            except Exception:
                pass
            time.sleep(1.0)
    except Exception:
        pass
    return False


def _verify_sent(text):
    """'sent' if the words are in the chat history area of a fresh screenshot, 'unsent' if they are
    only in the input box at the bottom, 'unknown' when OCR cannot tell. Never raises.
    The screenshot is deleted as soon as it has been read, whatever the outcome."""
    path = None
    try:
        import csv
        import io as _io
        import shutil as _shutil
        if not _shutil.which("tesseract"):
            return "unknown"
        path = config.runtime_file("whatsapp-verify.png")
        if not platform.capture_screen(path):
            return "unknown"
        data = Path(path).read_bytes()
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            return "unknown"
        screen_h = int.from_bytes(data[20:24], "big") or 1
        done = subprocess.run(["tesseract", str(path), "stdout", "-l", "eng", "tsv"],
                              capture_output=True, text=True, timeout=40)
        words = [(re.sub(r"[^a-z0-9]", "", row["text"].lower()), (int(row["top"]) + int(row["height"]) / 2) / screen_h)
                 for row in csv.DictReader(_io.StringIO(done.stdout), delimiter="\t")
                 if row.get("level") == "5" and row.get("text", "").strip() and float(row.get("conf") or -1) > 25]
        want = [w for w in (re.sub(r"[^a-z0-9]", "", w.lower()) for w in str(text).split()) if len(w) > 1][:5]
        cleaned = [(w, y) for w, y in words if w]
        if len(want) < 2 or not cleaned:
            return "unknown"
        hits = [cleaned[i][1] for i in range(len(cleaned) - len(want) + 1)
                if [w for w, _ in cleaned[i:i + len(want)]] == want]
        if any(y < 0.90 for y in hits):
            return "sent"
        return "unsent" if hits else "unknown"
    except Exception:
        return "unknown"
    finally:
        if path:
            config.discard(path)


def _deliver(delay, name, text, paste):
    """Paste or pre-filled text, focus WhatsApp, press Enter, then LOOK: screenshot OCR decides
    whether the message reached the chat history. One retry only when the words are still sitting
    in the input box. Text outside ASCII is pasted, never typed key by key."""
    time.sleep(delay)
    try:
        if paste:
            if not platform.clipboard_write(text):
                return f"I could not put the message on the clipboard, so I did not send anything to {name}."
            _focus_whatsapp(name)
            platform.send_paste()
            time.sleep(PASTE_SETTLE)
        else:
            _focus_whatsapp(name)
        platform.send_enter()
    except Exception as e:
        return f"I could not finish pressing the keys, {type(e).__name__}. I cannot tell whether anything reached {name}, so please check WhatsApp."
    time.sleep(1.5)
    verdict = _verify_sent(text)
    if verdict == "unsent":
        try:
            _focus_whatsapp(name)
            platform.send_enter()
        except Exception:
            verdict = "unknown"
        else:
            time.sleep(1.5)
            verdict = _verify_sent(text)
            if verdict == "unsent":
                return ("I typed the message but could not confirm it sent - it still looks unsent in the WhatsApp "
                        "message box. Press Enter there yourself; I stopped instead of retrying blindly.")
    if verdict == "sent":
        return f"Sent to {name} - I checked the chat on screen and your message is there."
    return f"I pressed send for {name}, but I cannot verify that it went through. Please look at the chat."


def _send_later(delay, name, text, paste):
    threading.Thread(target=lambda: voice.say(_deliver(delay, name, text, paste)), daemon=True).start()


@tool("message_contact", 'args {"contact": "<name as said, for example mom>", "text": "<the message>"} - send a WhatsApp message to a saved contact; the program types it and presses send after the user confirms',
      risk="confirm", describe=_describe_message, skip=_trusted)
def message_contact(args):
    name, phone, text = _prepare_message(args, check=not args.get("_checked"))
    paste = not text.isascii()
    if paste and not platform.clipboard_write(text):
        raise ToolError("I need a clipboard tool to send a message in Hindi or Kannada, so I did not send it.")
    try:
        delay = max(5.0, min(40.0, float(config.get("JARVIS_SEND_DELAY", "6"))))
    except ValueError:
        delay = 6.0
    _browser(f"https://web.whatsapp.com/send?phone={phone}" + ("" if paste else f"&text={quote(text)}"))
    _send_later(delay, name, text, paste)
    return (f"Opening WhatsApp for {name}. I will {'paste' if paste else 'fill in'} this message and press send: {text}. "
            "I cannot check that it arrives, so I will tell you only what I pressed. Please do not touch the keyboard or switch windows until I confirm.")


def _copy_image(path):
    platform.clipboard_write_image(path)


def _paste_and_send(delay, name, path):
    def go():
        time.sleep(delay)
        try:
            _focus_whatsapp(name)
            platform.send_paste()
            time.sleep(3.0)
            platform.send_enter()
            voice.say(f"I pasted the screenshot and pressed send for {name}. Take a quick look to make sure it went through.")
        except Exception as e:
            voice.say(f"I could not send the picture, {type(e).__name__}. It is still on your clipboard, so you can paste it yourself.")
        finally:
            config.discard(path)
    threading.Thread(target=go, daemon=True).start()


def _describe_screenshot(args):
    name, phone, _ = _prepare_message({**args, "text": "screenshot"}, check=False)
    return f"I will take a screenshot of your screen and send it to {name} on WhatsApp."


@tool("send_screenshot", 'args {"contact": "<name as said, for example mom>"} - take a screenshot of the screen and send it as a picture to a saved contact on WhatsApp; the program pastes it into the chat and presses send after the user confirms',
      risk="confirm", describe=_describe_screenshot)
def send_screenshot(args):
    name, phone, _ = _prepare_message({**args, "text": "screenshot"}, check=False)
    path = config.runtime_file("whatsapp-shot.png")
    capture_screen(path)
    try:
        _copy_image(path)
    except (ToolError, subprocess.SubprocessError):
        config.discard(path)
        raise ToolError("I could not put the screenshot on the clipboard.")
    try:
        delay = max(5.0, min(40.0, float(config.get("JARVIS_SEND_DELAY", "6"))))
    except ValueError:
        delay = 6.0
    _browser(f"https://web.whatsapp.com/send?phone={phone}")
    _paste_and_send(delay, name, path)
    return f"Sending a screenshot to {name}. Please keep your hands off the keyboard for a few seconds."
