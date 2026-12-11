"""Paths and settings. Secrets come from the .env file, never from the code."""
import os
import re
from pathlib import Path

from .. import platform

ROOT = Path(__file__).resolve().parent.parent.parent
MODELS = ROOT / "models"
ENV_DIR = Path(os.environ.get("JARVIS_ENV_DIR") or ROOT)
ENV_FILE = ENV_DIR / ".env"


# JARVIS_NO_ENV=1 (set by the check runner) skips the automatic read of .env files; JARVIS_ENV_DIR moves them to another folder
NO_ENV = os.environ.get("JARVIS_NO_ENV", "") not in ("", "0")


def _read_env(path):
    """Set variables from an env file without overriding the real environment."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _profile_name():
    """JARVIS_PROFILE from the environment, or from the base .env. Letters, digits, dash and underscore only."""
    name = os.environ.get("JARVIS_PROFILE", "")
    if not name and not NO_ENV:
        try:
            m = re.search(r"^JARVIS_PROFILE\s*=\s*(\S+)", ENV_FILE.read_text(encoding="utf-8"), re.M)
            name = m.group(1).strip("\"'") if m else ""
        except OSError:
            name = ""
    return name if re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name) else ""


PROFILE = _profile_name()


def load_env():
    """A profile's own file (.env.<profile>) is read first, so its USER_NAME and the like win over the shared .env."""
    if NO_ENV:
        return
    if PROFILE:
        _read_env(ENV_DIR / f".env.{PROFILE}")
    _read_env(ENV_FILE)


load_env()
_base_data = platform.data_dir(ROOT)
DATA = Path(os.environ.get("JARVIS_DATA") or (_base_data / "profiles" / PROFILE if PROFILE else _base_data))


def get(name, default=""):
    """Read a setting. JARVIS_* names fall back to the older ANA_* name."""
    value = os.environ.get(name)
    if value is None and name.startswith("JARVIS_"):
        value = os.environ.get("ANA_" + name[len("JARVIS_"):])
    return (default if value is None else value).strip()


def safe_int(name, default, lo=None, hi=None):
    """An integer setting that never raises: a missing, empty or malformed value gives the default, and the result is kept within lo and hi."""
    try:
        value = int(float(get(name, str(default)) or default))
    except (TypeError, ValueError):
        value = int(default)
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


# every numeric setting read with safe_int: name -> (default, lowest, highest). The doctor lists any that are set to something that is not a number.
NUMERIC = {
    "JARVIS_BUSY_SECONDS": (15, 5, 3600), "JARVIS_OFFLINE_SECONDS": (15, 5, 3600), "REQUEST_DEADLINE": (45, 10, 300), "MAX_RETRY_WAIT": (300, 5, 3600),
    "CHAT_HISTORY_TURNS": (4, 1, 50), "AGENT_HISTORY_TURNS": (6, 1, 50), "HISTORY_MESSAGE_CHARS": (400, 50, 5000), "OLLAMA_FIRST_COLD": (60, 5, 600),
    "OLLAMA_FIRST_WARM": (30, 5, 600), "OLLAMA_GAP": (15, 3, 300), "ADVANCED_DAILY": (40, 0, 100000), "GROQ_TPM": (8000, 0, 10 ** 7),
    "OPENROUTER_TPM": (20000, 0, 10 ** 7), "HERMES_TPM": (4000, 0, 10 ** 7), "HERMES_TIMEOUT": (12, 2, 60), "HERMES_MAX_CHARS": (6000, 500, 50000),
    "TELEGRAM_RATE": (20, 1, 1000), "TELEGRAM_POLL": (25, 1, 50), "MPV_VOLUME": (50, 0, 100), "MAIL_FETCH": (25, 1, 50), "AGENT_MAX_STEPS": (12, 1, 100),
    "DISTRACTION_LIMIT_MIN": (25, 1, 1440),
    "TEAM_TIMEOUT": (600, 60, 1800), "TEAM_MAX_CALLS": (12, 1, 60), "TEAM_MAX_CHARS": (12000, 1000, 50000),
    "TEAM_MIN_FREE_MB": (700, 50, 4000), "TEAM_DAILY_CLOUD": (200, 0, 100000), "TEAM_CREW_WORKERS": (3, 1, 4), "FREE_MODEL_DAILY": (45, 0, 100000),
    "CALL_SILENCE_SECONDS": (20, 5, 600), "CALL_LOW_RAM_GB": (4, 1, 64),
}


def bad_numbers():
    """Names from NUMERIC that are set to a value that is not a number (they fall back to their default, but it is probably a typo)."""
    bad = []
    for name in NUMERIC:
        raw = get(name)
        if raw:
            try:
                float(raw)
            except ValueError:
                bad.append(name)
    return bad


def stt_cloud():
    """True when speech recognition should use Groq. STT or JARVIS_STT, and g / groq / cloud all count."""
    value = (get("STT") or get("JARVIS_STT", "local")).lower()
    return value in ("groq", "g", "cloud") and not offline()


def brain_mode():
    """'local_first' (the default: the local model answers, the cloud only when asked or for heavy work), 'hybrid' (cloud first, local backup)
    or 'offline' (cloud providers are never called). A mode chosen in the window (settings.json "brain_mode", see set_brain_mode) wins;
    else BRAIN_MODE sets it; the older BRAIN=offline still works."""
    saved = str(_settings().get("brain_mode") or "").lower().replace("-", "_")
    if saved in ("offline", "local_first", "hybrid"):
        return saved
    mode = get("BRAIN_MODE").lower().replace("-", "_")
    if mode in ("offline", "local_first", "hybrid"):
        return mode
    return "offline" if get("BRAIN").lower() in ("offline", "local") else "local_first"


def set_brain_mode(mode):
    """Save the brain mode chosen in the window (settings.json) and apply it now. Like a model picked on the
    Models page, the saved choice wins over the .env default from then on."""
    mode = str(mode or "").lower().replace("-", "_")
    if mode not in ("offline", "local_first", "hybrid"):
        raise ValueError(mode)
    path = DATA / "settings.json"
    data = _settings()
    data["brain_mode"] = mode
    import json
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    os.environ["BRAIN_MODE"] = mode
    return mode


def offline():
    return brain_mode() == "offline"


def flag(name, default=False):
    raw = get(name, "true" if default else "false").lower()
    return raw in ("1", "true", "yes", "on")


ASSISTANT = get("ASSISTANT_NAME", "Jarvis")
NICKNAME = get("USER_NICKNAME") or get("USER_NAME")
PET_NAME = get("USER_NICKNAME") or get("USER_PET_NAME") or get("USER_NAME")
SHORT_NAME = get("USER_SHORT_NAME") or get("USER_NAME")
FULL_NAME = get("USER_FULL_NAME") or SHORT_NAME
GOD_NAME = get("USER_GOD_NAME")
_env_names = (FULL_NAME, SHORT_NAME, NICKNAME, PET_NAME)


def _settings():
    """data/settings.json as a dict (read with the standard library, because this module cannot import the helpers that import it)."""
    import json
    try:
        data = json.loads((DATA / "settings.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def set_names(full="", preferred="", nickname=""):
    """Apply the saved profile. A name left empty goes back to its .env value, so an empty profile changes nothing."""
    global FULL_NAME, SHORT_NAME, NICKNAME, PET_NAME
    env_full, env_short, env_nick, env_pet = _env_names
    SHORT_NAME = preferred or env_short
    FULL_NAME = full or (preferred if preferred else env_full)
    NICKNAME = nickname or preferred or env_nick
    PET_NAME = nickname or preferred or env_pet


def split_models(value):
    """A model list from a saved value: a list as it is, or text with commas or line breaks between names. No empty names, no repeats."""
    parts = value if isinstance(value, (list, tuple)) else re.split(r"[,\n]", str(value or ""))
    out = []
    for p in parts:
        p = str(p).strip()
        if p and p not in out:
            out.append(p)
    return out


def chosen_list(provider):
    """Every model picked for a provider on the Models page, in order. OpenRouter keeps a list; the other providers keep one name."""
    models = _settings().get("models")
    return split_models(models.get(provider)) if isinstance(models, dict) else []


def chosen(provider):
    """The model picked for a provider on the Models page (settings.json "models"), or '' to use the .env default. With a list, the first one."""
    picked = chosen_list(provider)
    return picked[0] if picked else ""


def migrate_models():
    """An older settings.json kept the OpenRouter choice as one comma-separated string, which was sent as a single (invalid) model name.
    Turn it into a list once."""
    import json
    path = DATA / "settings.json"
    data = _settings()
    models = data.get("models")
    if not isinstance(models, dict) or not isinstance(models.get("openrouter"), str):
        return False
    models["openrouter"] = split_models(models["openrouter"])
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        return False
    return True


migrate_models()
_saved_profile = _settings().get("profile")
if isinstance(_saved_profile, dict):
    set_names(str(_saved_profile.get("full_name") or "").strip(), str(_saved_profile.get("preferred_name") or "").strip(),
              str(_saved_profile.get("nickname") or "").strip())
RUNTIME = platform.runtime_dir() / PROFILE if PROFILE else platform.runtime_dir()
_old_projects = Path.home() / "ana-projects"
PROJECTS = Path.home() / ("ana-projects" if _old_projects.is_dir() and not (Path.home() / "jarvis-projects").is_dir()
                          else "jarvis-projects")


def runtime_file(name):
    """A path for scratch audio that other users cannot read."""
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    return RUNTIME / name


def discard(path):
    try:
        os.remove(path)
    except OSError:
        pass


BUNDLED_WAKE = ("alexa", "hey_jarvis", "hey_mycroft", "hey_rhasspy", "timer", "weather")


def wake_files():
    """The models named by WAKE_WORD (comma separated; an .onnx path or a name matching a file in models/), plus any custom
    wake model dropped into models/ that is not one of the bundled ones."""
    shared = {"embedding_model", "melspectrogram", "silero_vad"}
    files = sorted(p for p in MODELS.glob("*.onnx") if p.stem not in shared)
    chosen = []
    for wanted in [w.strip() for w in get("WAKE_WORD", "alexa").split(",") if w.strip()]:
        path = Path(wanted).expanduser()
        if path.suffix == ".onnx" and path.is_file():
            chosen.append(path)
        else:
            chosen += [p for p in files if p.stem.lower().startswith(wanted.lower())]
    if not chosen:
        return files
    chosen += [p for p in files if not p.stem.lower().startswith(BUNDLED_WAKE)]
    return list(dict.fromkeys(chosen))


def wake_names():
    return [re.sub(r"_v[0-9].*$", "", p.stem).replace("_", " ") for p in wake_files()]


def wake_label():
    return " / ".join(n.upper() for n in wake_names()) or "NONE"
