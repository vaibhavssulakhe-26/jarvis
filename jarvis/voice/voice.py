"""Jarvis's voice: text to speech with Piper, kept loaded in memory."""
import atexit
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from contextlib import contextmanager

from .. import platform
from ..actions import events
from ..core import config, lang, state
from . import call, captions, mood, speech, tts, voices

SPEAKING = threading.Event()
LAST = [""]
SAID = [0]  # how many lines have been said, so a caller can tell whether a command said anything new
_queue = queue.Queue()
_ready = queue.Queue(maxsize=2)
_hold = [0]
_voice = [None, None]
_gen = [0]
_proc = [None]
Full = speech.Full

MORE = []
TAIL_SECONDS = 0.35
FILES = 4
_turn = {"t0": None, "first": None, "n": 0, "engines": [], "tier": "", "logged": True}
_tier = [""]


class Spoken(str):
    """Text queued for speech. `cloud` is the caller's word that it is plain conversation, which the cloud voice may speak (see tts.allowed)."""
    cloud = False


events.listeners.append(lambda kind, value: _tier.__setitem__(0, value) if kind == "tier" else None)

PRONOUNCE = [(r"\bVibe\b", "Vyb"), (r"\bVibeo\b", "Vybee")]
_player = []
_cap = threading.local()


@contextmanager
def capture():
    """Inside this block say() on the same thread collects its lines in the list instead of printing and speaking them
    (replies that go to the phone)."""
    lines = []
    _cap.lines = lines
    try:
        yield lines
    finally:
        _cap.lines = None


def pronounce(text):
    for pattern, spoken in PRONOUNCE:
        text = re.sub(pattern, spoken, text)
    return text


def _load(path=None):
    path = path or voices.current_path()
    if path is None:
        raise FileNotFoundError("no voice installed")
    if _voice[0] is None or _voice[1] != path:
        from piper import PiperVoice
        _voice[0], _voice[1] = PiperVoice.load(str(path)), path
    return _voice[0]


def piper_synth(text, wav_path):
    """Write text as speech to wav_path with Piper. Returns True on success."""
    path = voices.path_for(text)
    moody = mood.piper_values(mood.active())
    try:
        voice = _load(path)
        scale = voices.length_scale() * (moody[0] if moody else 1.0)
        with wave.open(wav_path, "wb") as f:
            if hasattr(voice, "synthesize_wav"):
                from piper import SynthesisConfig
                extra = {"noise_scale": moody[1], "noise_w_scale": moody[2]} if moody else {}
                voice.synthesize_wav(text, f, syn_config=SynthesisConfig(length_scale=scale, **extra))
            else:
                voice.synthesize(text, f)
        return True
    except Exception as e:
        print(f"  (fast voice failed: {type(e).__name__}, using the slower one)")
    try:
        cmd = [sys.executable, "-m", "piper", "-m", str(path), "--length-scale", str(voices.length_scale() * (moody[0] if moody else 1.0))]
        if moody:
            cmd += ["--noise-scale", str(moody[1]), "--noise-w-scale", str(moody[2])]
        r = subprocess.run(cmd + ["-f", wav_path], input=text.encode(), capture_output=True)
        return r.returncode == 0
    except OSError:
        return False


def synth(text, wav_path, cloud=False):
    """Speech for one sentence in wav_path. Returns (ok, engine name). The cloud voice is tried only when tts.allowed says so; any failure falls back to Piper."""
    mood.use(str(text))
    if tts.allowed(str(text), cloud) and tts.cloud_wav(str(text), wav_path):
        return True, tts.engine_name(True)
    return piper_synth(text, wav_path), tts.engine_name(False)


def player():
    if not _player:
        _player.append(next((p for p in platform.audio_players() if shutil.which(p)), None))
    return _player[0]


def envelope(wav_path, step=0.05):
    """Loudness of the file every 50 ms, 0 to 1, so the window can ripple with what is being said."""
    try:
        import numpy as np
        with wave.open(wav_path, "rb") as f:
            raw = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            size = max(1, int(f.getframerate() * step))
        n = len(raw) // size
        if n == 0:
            return []
        rms = np.sqrt((raw[: n * size].reshape(n, size) ** 2).mean(axis=1))
        return [float(min(1.0, v * 6)) for v in rms]
    except Exception:
        return []


def play(wav_path, gen):
    """Play a file; stop() or the stop key cuts it off at once."""
    cmd = player()
    if cmd is None:
        return False
    started = time.time()
    env = envelope(wav_path)
    proc = subprocess.Popen([cmd, wav_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _proc[0] = proc
    while proc.poll() is None:
        i = int((time.time() - started) / 0.05)
        events.set_out_level(env[i] if i < len(env) else 0.0)
        if gen != _gen[0]:
            proc.kill()
        elif float(state.get("stop_at") or 0) > started:
            stop()
        time.sleep(0.05)
    events.set_out_level(0.0)
    return True


def generation():
    return _gen[0]


def busy():
    """True while anything is queued, being made, waiting to play, playing, or held open by a reply that is still streaming in. The echo gate and the
    microphone treat all of it as Jarvis speaking."""
    return bool(_queue.unfinished_tasks or _ready.unfinished_tasks or _hold[0])


def _refresh():
    if busy():
        if not SPEAKING.is_set():
            SPEAKING.set()
            state.update(activity="speaking", activity_at=time.time())
    elif SPEAKING.is_set():
        SPEAKING.clear()
        state.update(activity="idle", activity_at=time.time())


def hold():
    """A streamed reply has started speaking and more sentences may follow: stay 'speaking' through any gap between them."""
    _hold[0] += 1
    _refresh()


def release():
    _hold[0] = max(0, _hold[0] - 1)
    _refresh()


def _drain(q):
    n = 0
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return n
        q.task_done()
        n += 1


def stop():
    """Cut the speech now and drop everything queued, made or held. Harmless when nothing is playing; True if something was cut."""
    was = busy()
    _gen[0] += 1
    _drain(_queue)
    _drain(_ready)
    _hold[0] = 0
    MORE.clear()
    proc = _proc[0]
    if proc is not None and proc.poll() is None:
        proc.kill()
    _refresh()
    return was


def turn_begin():
    """A new request: the clock for 'time to first audio' starts now."""
    _turn.update(t0=time.time(), first=None, n=0, engines=[], logged=False)
    _tier[0] = ""


def _note_enqueued():
    if _turn["t0"] is None or _turn["logged"]:
        _turn.update(t0=time.time(), first=None, n=0, engines=[], logged=False)


def _report():
    """One Activity line for a turn that was spoken: time to first audio, sentences, engine and tier."""
    if _turn["logged"] or not _turn["n"]:
        return
    _turn["logged"] = True
    first = _turn["first"]
    events.emit("sys", "Voice: " + (f"first audio {first:.1f} s after the request, " if first is not None else "") + f"{_turn['n']} sentence{'s' if _turn['n'] != 1 else ''}, "
                + (" and ".join(dict.fromkeys(_turn["engines"])) or "no engine") + (", " + _tier[0] if _tier[0] else "") + (", call turn" if call.active() else ""))


def _paths():
    base = config.runtime_file(f"say_{os.getpid()}.wav")
    paths = [str(base).replace(".wav", f"_{i}.wav") for i in range(FILES)]
    for p in paths:
        atexit.register(config.discard, p)
    return paths


def _synth_worker():
    """Takes queued text, splits it into sentences and makes each one's audio, up to two ahead of the one playing."""
    paths, n = _paths(), 0
    while True:
        gen, text = _queue.get()
        try:
            cloud = bool(getattr(text, "cloud", False))
            parts = speech.sentences(pronounce(str(text))) if gen == _gen[0] else ()
            for part in parts:
                if gen != _gen[0]:
                    break
                path = paths[n % FILES]
                n += 1
                try:
                    ok, engine = synth(part, path, cloud)
                except Exception as e:
                    print(f"  (voice error: {type(e).__name__})")
                    ok, engine = False, "Piper"
                if gen != _gen[0]:
                    break
                _ready.put((gen, path if ok else None, part, engine))
        except Exception as e:
            print(f"  (voice error: {type(e).__name__})")
        finally:
            _queue.task_done()
            _refresh()


def _play_worker():
    while True:
        gen, path, part, engine = _ready.get()
        try:
            if gen == _gen[0] and path:
                if _turn["first"] is None and _turn["t0"] is not None:
                    _turn["first"] = time.time() - _turn["t0"]
                _turn["n"] += 1
                _turn["engines"].append(engine)
                call.said(part)
                try:
                    captions.begin(part, path, force=captions.forced[0])
                except Exception as e:
                    print(f"  (caption error: {type(e).__name__})")
                play(path, gen)
            if gen == _gen[0] and _ready.empty() and _queue.unfinished_tasks == 0 and not _hold[0]:
                time.sleep(TAIL_SECONDS)
        except Exception as e:
            print(f"  (voice error: {type(e).__name__})")
        finally:
            _ready.task_done()
            _refresh()
            if not busy():
                _report()
                captions.end()


threading.Thread(target=_synth_worker, daemon=True).start()
threading.Thread(target=_play_worker, daemon=True).start()


def _no_kannada(text):
    """No Kannada voice is installed: the text stays on screen and goes to the clipboard, and the spoken part is English."""
    from ..actions.screen import write_clip
    copied = write_clip(text)
    say("I cannot speak Kannada yet, so the text is on screen" + (" and on your clipboard." if copied else "."))


def speak_part(text, cloud=False, gen=None):
    """Queue text to be spoken now, without printing it or adding it to the chat: a sentence of a streamed reply. True if queued.
    `gen` is the generation the caller started in; after a barge-in (stop) the text is dropped instead of spoken."""
    text = str(text).strip()
    if gen is not None and gen != _gen[0]:
        return False
    if getattr(_cap, "lines", None) is not None or not text or state.get("muted") or voices.current_path() is None or lang.script(text) == "kn":
        return False
    _note_enqueued()
    item = Spoken(text)
    item.cloud = cloud
    _queue.put((_gen[0], item))
    _refresh()
    return True


def say(text, skip=0, limit=None, cloud=False, gen=None):
    """Print a line and speak it, unless Jarvis is muted. Long or structured text stays on screen and is copied.
    `skip` sentences were already spoken (see stream.Streamer); `limit` is how many sentences may be spoken in all; the rest can be had by saying more.
    `cloud` says the line is plain conversation that the cloud voice may speak; `gen` drops the speech (not the text) after a barge-in."""
    full = isinstance(text, speech.Full)
    said = str(getattr(text, "spoken", "") or "").strip()
    text = str(text).strip()
    if not text:
        return
    if getattr(_cap, "lines", None) is not None:
        _cap.lines.append(text)
        return
    LAST[0] = text
    SAID[0] += 1
    MORE.clear()
    print(f"  {text}")
    events.emit("jarvis", text)
    if said:
        text = said
    if lang.script(text) == "kn" and voices.for_language("kn") is None:
        _no_kannada(text)
        return
    if full:
        spoken = speech.clean(text)
    elif speech.too_long(text):
        from ..actions.screen import write_clip
        spoken = speech.DONE if write_clip(text) else "Done, it's on your screen."
        skip = 0
    else:
        cleaned = speech.clean(text)
        spoken = speech.shorten(cleaned, limit)
        MORE.extend(speech.rest(cleaned, limit))
    if skip and spoken:
        spoken = " ".join(speech.sentences(spoken)[skip:])
    if not spoken or state.get("muted") or voices.current_path() is None or (gen is not None and gen != _gen[0]):
        if gen is not None and gen != _gen[0]:
            MORE.clear()
        return
    _note_enqueued()
    item = Spoken(spoken)
    item.cloud = cloud and not full
    _queue.put((_gen[0], item))
    _refresh()


def has_more():
    return bool(MORE)


def more(count=None):
    """Speak the next few sentences of the last reply that were left out. True if there was something to say."""
    if not MORE:
        return False
    count = count or speech.SHORT_SENTENCES
    chunk, rest = MORE[:count], MORE[count:]
    MORE[:] = rest
    speak_part(" ".join(chunk))
    return True


def wait():
    while SPEAKING.is_set() or busy():
        time.sleep(0.1)


def warm():
    """Load the voice in the background so the first sentence is not slow."""
    def go():
        try:
            _load()
        except Exception as e:
            print(f"  (could not load the voice: {type(e).__name__})")
    threading.Thread(target=go, daemon=True).start()


if __name__ == "__main__":
    if sys.argv[1:] == ["--stop"]:
        state.update(stop_at=time.time())
        from ..actions import mpvctl
        mpvctl.stop()
        sys.exit(0)
    say(" ".join(sys.argv[1:]) or "Hello, I am Jarvis. This is my fresh start.")
    wait()
