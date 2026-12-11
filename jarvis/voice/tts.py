"""Text-to-speech engines. Piper (offline, the default) is in voice.py. gemini_tts is optional and sends the sentence to Google, so it runs only when the
engine is chosen AND "Cloud voice sends reply text to Google" is on AND the key is set, and never for text from notes, contacts, email, briefings, memory, files or
anything with a masked phone number or address (`allowed`). A failure or a wait over about 2 seconds (GEMINI_TTS_TIMEOUT_MS) falls back to Piper for that sentence. Calls and characters are counted
per day in data/tts-usage.json; a limit from .env or an HTTP 429 stops the cloud voice until tomorrow. The key is read from .env only and never logged or shown.
API shape (Gemini Interactions API, docs at aistudio.google.com/docs/speech-generation): POST /v1beta/interactions, x-goog-api-key, input text with a speech_metadata
style annotation, response_format audio, generation_config.speech_config voice; the reply holds base64 audio (24 kHz mono 16-bit WAV) in steps[].content[].data."""
import base64
import concurrent.futures
import hashlib
import shutil
import threading
import time
import wave
from datetime import datetime

from .. import redact
from ..actions import events
from ..core import config, jsonfile, lang, persona, presets
from ..core.http import ThreadSession
from . import mood

ENGINES = {"piper": "Piper (offline)", "gemini_tts": "Gemini TTS (cloud)"}
DEFAULT_ENGINE = "piper"
VOICES = ("Achird", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina",
          "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Zubenelgenubi", "Vindemiatrix",
          "Sadachbia", "Sadaltager", "Sulafat", "Zephyr")
DEFAULT_VOICE = "Achird"
DEFAULT_MODEL = "gemini-3.8-flash-lite-tts"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
TIMEOUT = min(8.0, max(0.5, config.safe_int("GEMINI_TTS_TIMEOUT_MS", 2000, 500, 8000) / 1000))  # one deadline for the whole cloud request, in seconds
CACHE_MAX_CHARS = 60
CACHE_FILES = 30
WARN_AT = 80
STYLES = {
    "normal": "friendly, clear and natural",
    "humorous": "friendly and playful, light and warm, not theatrical",
    "sarcastic": "dry, playful and friendly, a little wry, not theatrical",
}
WARNING = ("Cloud voice sends each reply sentence to Google to be turned into speech. On the free tier Google may use that content to improve its products. "
           "Notes, files, memory, email, briefings and anything with a phone number or address always use the local voice.")

_lock = threading.Lock()
_said = {"fallback": 0.0, "blocked": "", "warned": set()}
_http = ThreadSession()
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="cloud-tts")


class EngineError(Exception):
    pass


def _path():
    return config.DATA / "settings.json"


def load():
    data = jsonfile.read(_path(), {}, dict).get("tts")
    data = data if isinstance(data, dict) else {}
    return {"engine": data.get("engine") if data.get("engine") in ENGINES else DEFAULT_ENGINE,
            "gemini_voice": data.get("gemini_voice") if data.get("gemini_voice") in VOICES else DEFAULT_VOICE,
            "cloud_voice": bool(data.get("cloud_voice", False))}


def save(engine=None, gemini_voice=None, cloud_voice=None):
    cur = load()
    if engine is not None:
        cur["engine"] = engine if engine in ENGINES else DEFAULT_ENGINE
    if gemini_voice is not None:
        cur["gemini_voice"] = gemini_voice if gemini_voice in VOICES else DEFAULT_VOICE
    if cloud_voice is not None:
        cur["cloud_voice"] = bool(cloud_voice)
    data = jsonfile.read(_path(), {}, dict)
    data["tts"] = cur
    jsonfile.write(_path(), data)
    return cur


def model():
    return config.get("GEMINI_TTS_MODEL", DEFAULT_MODEL) or DEFAULT_MODEL


def key_set():
    return bool(config.get("GEMINI_API_KEY"))


def languages():
    """The reply languages the cloud voice may speak: English unless GEMINI_TTS_LANGS adds hi or kn."""
    return {x.strip() for x in (config.get("GEMINI_TTS_LANGS", "en") or "en").split(",") if x.strip()} | {"en"}


def limit(kind):
    try:
        return config.safe_int(f"GEMINI_TTS_DAILY_{kind.upper()}", 0, 0)
    except ValueError:
        return 0


def _usage_path():
    return config.DATA / "tts-usage.json"


def usage():
    """Today's {"calls", "chars"} for the cloud voice, from data/tts-usage.json (counts only, never text)."""
    row = (jsonfile.read(_usage_path(), {}, dict).get(datetime.now().strftime("%Y-%m-%d")) or {})
    return {"calls": int(row.get("calls", 0)), "chars": int(row.get("chars", 0)), "blocked": bool(row.get("blocked"))}


def _count(chars):
    with _lock:
        data = jsonfile.read(_usage_path(), {}, dict)
        row = data.setdefault(datetime.now().strftime("%Y-%m-%d"), {"calls": 0, "chars": 0})
        row["calls"] = int(row.get("calls", 0)) + 1
        row["chars"] = int(row.get("chars", 0)) + chars
        for old in sorted(data)[:-30]:
            del data[old]
        jsonfile.write(_usage_path(), data)


def percent():
    """The larger share of the daily call or character limit used today (0 when no limit is set in .env)."""
    u = usage()
    shares = [100 * u[k] / limit(n) for k, n in (("calls", "calls"), ("chars", "chars")) if limit(n)]
    return max(shares) if shares else 0


def _block(why):
    """Stop the cloud voice for the rest of the day and say so once."""
    day = datetime.now().strftime("%Y-%m-%d")
    with _lock:
        data = jsonfile.read(_usage_path(), {}, dict)
        data.setdefault(day, {"calls": 0, "chars": 0})["blocked"] = True
        jsonfile.write(_usage_path(), data)
    if _said["blocked"] != day:
        _said["blocked"] = day
        events.emit("sys", f"Cloud voice {why}, so it is off until tomorrow and Piper speaks instead.")
        from . import voice
        voice.say(f"The cloud voice {why}, so I'll use my local voice for the rest of today.")


def _warn():
    pct, day = percent(), datetime.now().strftime("%Y-%m-%d")
    if pct >= WARN_AT and (day, "w") not in _said["warned"]:
        _said["warned"].add((day, "w"))
        events.emit("sys", f"Cloud voice has used {int(pct)} percent of its daily limit.")


def style(level=None):
    """The delivery instruction for the current humour level."""
    base = STYLES.get(level or persona.spoken_level(), STYLES["normal"])
    tone = presets.get()["tone"]
    text = f"{tone}; {base}" if tone else base
    feeling = mood.style_phrase(mood.active())
    return f"{text}; {feeling}" if feeling else text


def private(text):
    """True when the text has a phone number, address, key or other masked detail."""
    return redact.mask(text) != str(text)


def allowed(text, cloud=False):
    """Whether this sentence may go to the cloud voice. `cloud` is the caller's word that the line is plain conversation (not notes, files, memory, email,
    briefings, contacts or a tool's data). Without it, or with anything private in the text, the answer is no. Language, consent, key, limits and the day's
    block are checked too."""
    if not cloud or private(text):
        return False
    cur = load()
    if cur["engine"] != "gemini_tts" or not cur["cloud_voice"] or not key_set() or config.offline():
        return False
    if lang.script(text) != "en" and lang.script(text) not in languages():
        return False
    u = usage()
    if u["blocked"] or (limit("calls") and u["calls"] >= limit("calls")) or (limit("chars") and u["chars"] + len(text) > limit("chars")):
        if not u["blocked"]:
            _block("reached its daily limit")
        return False
    return True


def parse_audio(reply):
    """WAV bytes from an Interactions reply: the last audio item in steps[].content[]. A reply without a RIFF header is wrapped as 24 kHz mono 16-bit PCM."""
    data = None
    for step in (reply.get("steps") or []) if isinstance(reply, dict) else []:
        for item in step.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "audio" and item.get("data"):
                data = item["data"]
    if not data:
        raise EngineError("the reply had no audio")
    raw = base64.b64decode(data)
    if raw[:4] == b"RIFF":
        return raw
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(24000)
        f.writeframes(raw)
    return buf.getvalue()


def request_body(text, voice, level=None):
    return {"model": model(),
            "input": [{"type": "user_input", "content": [{"type": "text", "text": text, "annotations": [{"type": "speech_metadata", "style": style(level)}]}]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]}}


def _request(text, voice, budget):
    r = _http.post(URL, headers={"x-goog-api-key": config.get("GEMINI_API_KEY"), "Content-Type": "application/json"},
                   json=request_body(text, voice), timeout=(min(1.0, budget), budget))
    if r.status_code == 429:
        raise EngineError("limit")
    if r.status_code >= 400:
        raise EngineError(f"answered HTTP {r.status_code}")
    return parse_audio(r.json())


def _call(text, voice):
    """One request on a pooled thread (so its HTTP session is reused), bounded by one monotonic deadline of TIMEOUT seconds in total. A late answer
    is dropped: nothing it does can touch the caller. Returns WAV bytes or raises EngineError."""
    budget = float(TIMEOUT)
    end = time.monotonic() + budget
    future = _pool.submit(_request, text, voice, budget)
    try:
        return future.result(timeout=max(0.05, end - time.monotonic()))
    except concurrent.futures.TimeoutError:
        future.cancel()
        raise EngineError(f"timed out after {budget:g} seconds")
    except EngineError:
        raise
    except Exception as e:
        raise EngineError(type(e).__name__)


def _cache_dir():
    d = config.RUNTIME / "tts-cache"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _cache_name(text, voice):
    return _cache_dir() / (hashlib.sha1(f"{model()}|{voice}|{style()}|{text}".encode("utf-8")).hexdigest() + ".wav")


def _cache_trim():
    files = sorted(_cache_dir().glob("*.wav"), key=lambda p: p.stat().st_mtime)
    for p in files[:-CACHE_FILES]:
        p.unlink(missing_ok=True)


def _fallback(why):
    if time.time() - _said["fallback"] > 60:
        _said["fallback"] = time.time()
        events.emit("sys", f"Cloud voice {why}, so Piper spoke this sentence.")


def cloud_wav(text, wav_path):
    """Write the sentence as speech through Gemini. True on success; False after a fallback line (the caller then uses Piper)."""
    voice = load()["gemini_voice"]
    cached = _cache_name(text, voice) if len(text) <= CACHE_MAX_CHARS else None
    if cached is not None and cached.exists():
        shutil.copyfile(cached, wav_path)
        return True
    try:
        audio = _call(text, voice)
    except EngineError as e:
        if str(e) == "limit":
            _block("hit Google's rate limit")
        else:
            _fallback(str(e) if str(e).startswith(("timed", "answered")) else f"failed ({e})")
        return False
    with open(wav_path, "wb") as f:
        f.write(audio)
    _count(len(text))
    _warn()
    if cached is not None:
        shutil.copyfile(wav_path, cached)
        _cache_trim()
    return True


def engine_name(used_cloud):
    return "Gemini TTS" if used_cloud else "Piper"


def doctor_lines():
    cur = load()
    return {"engine": ENGINES[cur["engine"]], "key": "set" if key_set() else "not set", "cloud_voice": "on" if cur["cloud_voice"] else "off",
            "model": model(), "voice": cur["gemini_voice"]}
