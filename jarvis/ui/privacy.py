"""What the dashboard shows of private details: phone numbers and email addresses are masked unless the reveal switch is on.
Only the display changes; files, the chat thread and what Jarvis does keep the real text."""
import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{6,}\d(?![\w])")
PREVIEW_PATH = re.compile(r"/[\w./-]*jarvis-previews/[\w./-]+\.(?:png|jpg|gif|svg|mp4)(?![\w/-])")
state = {"reveal": False}


def _phone(m):
    text = m.group(0)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}", text.strip()):
        return text
    return "[number]" if sum(c.isdigit() for c in text) >= 7 else text


def show(text):
    """The text as it may be displayed right now. Chat preview paths are exempt: masking the timestamp
    inside them would point the in-chat image preview at a folder that does not exist."""
    text = str(text)
    if state["reveal"]:
        return text
    text = text.replace("\x01", "")
    previews = []
    text = PREVIEW_PATH.sub(lambda m: previews.append(m.group(0)) or "\x01", text)
    text = PHONE.sub(_phone, EMAIL.sub("[email]", text))
    for p in previews:
        text = text.replace("\x01", p, 1)
    return text


def set_reveal(on):
    state["reveal"] = bool(on)
