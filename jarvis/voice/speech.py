"""What is safe to say out loud: strips markup and symbols, and decides when a reply is too long to read."""
import re

URL = re.compile(r"(?:https?://|www\.)\S+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
EMOJI = re.compile("[\U0001F000-\U0001FAFF←-⇿⌀-⏿☀-➿⬀-⯿️‍]")
STRUCTURED = re.compile(r"```|^\s*(?:[-*•]|\d+[.)])\s+\S|^\s*#{1,6}\s|^\s*\|.*\|\s*$|^\s*-{3,}\s*$", re.M)
SHORT_SENTENCES = 3
MAX_SENTENCES = 5
MAX_CHARS = 450
DONE = "Done, it's on your screen and copied."


class Full(str):
    """A line the user asked to hear in full, such as a file read aloud. It is cleaned but never shortened."""


# Words that end in a dot without ending the sentence. "etc", "a.m." and "p.m." may still end one when a capital letter follows.
NEVER_END = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "e.g", "i.e", "eg", "ie", "approx", "inc", "ltd", "co", "fig", "mt", "no", "cf", "viz"}
MAYBE_END = {"etc", "a.m", "p.m"}
TERMINATORS = ".!?।॥…"
CLOSERS = "\"')]}”’"


def split(text, final=True):
    """(complete sentences, the unfinished rest). A sentence ends at . ! ? … or a danda, but not inside an abbreviation (Dr., e.g., a.m.), an initial (J. K.),
    a decimal (3.5) or a link. While text is still arriving (final=False) a stop is only believed once the character after it is here."""
    text = str(text)
    out, start, i, n = [], 0, 0, len(text)
    while i < n:
        ch = text[i]
        if ch not in TERMINATORS:
            i += 1
            continue
        j = i + 1
        while j < n and (text[j] in TERMINATORS or text[j] in CLOSERS):
            j += 1
        danda = ch in "।॥"
        if j >= n and not final and not danda:
            break
        if j < n and not text[j].isspace() and not danda:
            i = j
            continue
        word = re.search(r"([\w.]+)$", text[start:i])
        tail = word.group(1) if word else ""
        plain = ch == "." and j - i == 1
        token = tail.lower().strip(".") if plain else ""
        after = text[j:].lstrip()
        if plain and (token in NEVER_END or re.fullmatch(r"[A-Z]", tail)):
            i = j
            continue
        if plain and token in MAYBE_END and after and not after[:1].isupper():
            i = j
            continue
        if (ch == "…" or text[i:j].count(".") >= 3) and after[:1].islower():
            i = j
            continue
        sentence = text[start:j].strip()
        if sentence:
            out.append(sentence)
        start, i = j, j
    rest = text[start:].strip()
    if final and rest:
        out.append(rest)
        rest = ""
    return out, rest


def sentences(text):
    return split(text, True)[0]


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINALS = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
MONTHS = "January February March April May June July August September October November December".split()
NON_LATIN = re.compile("[ऀ-ॿಀ-೿]")


def words(n):
    """A whole number in English words, up to the trillions; more than twelve digits are read one digit at a time."""
    n = int(n)
    if n < 0:
        return "minus " + words(-n)
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return ONES[n // 100] + " hundred" + (" " + words(n % 100) if n % 100 else "")
    for size, name in ((10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        if n >= size:
            return words(n // size) + " " + name + (" " + words(n % size) if n % size else "")
    return words(n)


def ordinal(n):
    w = words(n)
    head, _, last = w.rpartition(" ")
    if last in ORDINALS:
        last = ORDINALS[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return (head + " " if head else "") + last


def year(n):
    n = int(n)
    if 2000 <= n <= 2009:
        return words(n)
    hi, lo = divmod(n, 100)
    return words(hi) + (" " + ("oh " + words(lo) if 0 < lo < 10 else words(lo)) if lo else " hundred")


def _digits(m):
    return " ".join(ONES[int(c)] for c in m.group(0))


def _date(m):
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return m.group(0)
    return f"{MONTHS[mo - 1]} {ordinal(d)}, {year(y)}"


def _time(m):
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 24 or mi > 59:
        return m.group(0)
    suffix = {"am": " a m", "pm": " p m"}.get((m.group(3) or "").lower().replace(".", ""), "")
    return words(h) + (" o'clock" if mi == 0 and suffix == "" else "" if mi == 0 else (" oh " if mi < 10 else " ") + words(mi)) + suffix


def _number(m):
    raw = m.group(0)
    if "." in raw:
        whole, frac = raw.split(".", 1)
        return words(whole.replace(",", "") or 0) + " point " + " ".join(ONES[int(c)] for c in frac)
    digits = raw.replace(",", "")
    return _digits(re.match(r"\d+", digits)) if len(digits) > 12 else words(digits)


def _money(m):
    unit = ("dollar", "cent") if m.group(1) == "$" else ("rupee", "paisa")
    whole, cents = int(m.group(2).replace(",", "")), int(m.group(3) or 0)
    out = f"{words(whole)} {unit[0]}{'' if whole == 1 else 's'}"
    return out + (f" and {words(cents)} {unit[1]}{'' if cents == 1 or unit[1] == 'paisa' else 's'}" if cents else "")


def spell(text):
    """Numbers, dates, times, years and ordinals as words, so the voice reads them the way a person would. Only for Latin-script text."""
    if NON_LATIN.search(text):
        return text
    t = re.sub(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", _date, text)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s?([ap]\.?m\.?)?(?=\W|$)", _time, t, flags=re.I)
    t = re.sub(r"\b(\d{1,3})(?:st|nd|rd|th)\b", lambda m: ordinal(m.group(1)), t)
    t = re.sub(r"\b(?:in|since|from|until|by|year|of) (1[5-9]\d\d|20\d\d)\b", lambda m: m.group(0).rsplit(" ", 1)[0] + " " + year(m.group(1)), t)
    t = re.sub(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d+\.\d+\b|\b\d+\b", _number, t)
    return t


def clean(text):
    """Plain words only: no markdown, symbols, links, addresses or emoji."""
    t = str(text)
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    links = []
    t = URL.sub(lambda m: links.append(1) or " \0 ", t)
    t = t.replace("\0", "the link is on screen", 1).replace("\0", " ")
    t = EMAIL.sub(" ", t)
    t = EMOJI.sub("", t)
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"([$₹])\s?(\d[\d,]*)(?:\.(\d{2}))?(?!\d)", _money, t)
    t = t.replace("&", " and ").replace("%", " percent")
    t = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"(?<=\w)-(?=\w)", "\1", t)
    t = re.sub(r"[^\w\s.,!?;:'\"()\1ऀ-ॿಀ-೿]", " ", t).replace("\1", "-")
    t = t.replace("_", " ")
    t = re.sub(r"\s+([.,!?;:])", r"\1", t)
    return spell(re.sub(r"\s+", " ", t).strip())


def rest(spoken, limit=None):
    """The sentences `shorten` leaves out, for 'more'."""
    return sentences(spoken)[limit or SHORT_SENTENCES:]


def too_long(text):
    """True for code, lists, tables and anything past about five sentences: show those instead of speaking them."""
    t = str(text)
    return bool(STRUCTURED.search(t)) or "\n\n" in t.strip() or len(sentences(t)) > MAX_SENTENCES or len(t) > MAX_CHARS


def shorten(spoken, limit=None):
    """At most two sentences are spoken (`limit` allows more, as quality chat does); the full text stays on screen."""
    limit = limit or SHORT_SENTENCES
    parts = sentences(spoken)
    return " ".join(parts[:limit]) if len(parts) > limit else spoken
