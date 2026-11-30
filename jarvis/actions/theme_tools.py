"""Voice control for the window colours: 'change theme to red', 'next theme', 'random theme'. A colour word sets the accent; a theme name sets the accent and
the background together. The accent is lifted when needed so text stays readable (see ui/design.py)."""
import random

from ..ui import design
from .tools import ToolError, tool

ACCENTS = {"cyan": "#4cc2ff", "blue": "#4cc2ff", "green": "#4de3b0", "amber": "#ffb84d", "orange": "#ffb84d", "red": "#ff6b7a", "purple": "#b48cff",
           "pink": "#ff7aa8", "white": "#e8f1ff", "indigo": "#8c9dff"}


def pick(spec, current):
    """('theme' or 'accent', name) for a spoken choice, or None. `current` is the theme key in use."""
    t = str(spec or "").strip().lower()
    if t in design.THEMES:
        return "theme", t
    if t in ACCENTS:
        return "accent", t
    keys = list(design.THEMES)
    if t in ("next", "next one", "another", "change"):
        return "theme", keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]
    if t in ("random", "any", "surprise me"):
        return "theme", random.choice([k for k in keys if k != current])
    return None


def current_key():
    s = design.settings()
    return next((k for k, v in design.THEMES.items() if v["accent"].lower() == s["accent"].lower() and v["background"] == s["background"]), "")


@tool("change_theme", 'args {"theme": "a colour (cyan, green, amber, red, purple, pink, white), a theme (indigo, ocean, forest, ember, rose), next or random"} - '
      'change the window colours; for "change theme to red", "next theme", "random theme"')
def change_theme(args):
    chosen = pick(args.get("theme"), current_key())
    if chosen is None:
        raise ToolError("I know cyan, green, amber, red, purple, pink and white, and the themes ocean, forest, ember and rose. Or say next theme.")
    kind, name = chosen
    if kind == "theme":
        design.apply_theme(name)
    else:
        design.update(accent=ACCENTS[name])
    return f"Theme changed to {name}."
