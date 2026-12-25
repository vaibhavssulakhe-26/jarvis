"""The design system of the pill and the main window, in the MausBot style: flat near-black surfaces
(#121212 app, #0e0e0e panel, #1f1f1f cards/composer), hairline edges, Geist/Inter type, blue accent
#1084fe. Tokens (colour, spacing, radius, motion), the pre-rendered flat surfaces, the saved look
(accent, background, chat size) and the low power and reduced motion switches. Every colour of the
windows comes from here."""

from PyQt6.QtCore import QEasingCurve, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from ..core.errors import swallowed

# Flat dark backgrounds: the keys stay so saved settings and old choices still resolve.
# Design: a cool blue-slate "night shift" surface with a periwinkle accent, soft 10-20px radii and
# one accent colour lifted until it reads on every background. Every colour of the UI comes from here.
BG = "#0b0e14"
BG_DEPTH = "#0b0e14"
PANEL = "#0f131b"
CARD = "#161b25"
INSET = "#131822"
ROW = "#151a24"
RAISED = "#1c2230"
CONTROL = "#232b3a"
COMPOSER_RING = "#2a3345"
SURFACE_2 = "#1b2130"
EDGE = "rgba(233,237,245,0.10)"
EDGE_STRONG = "rgba(233,237,245,0.18)"
TEXT = "#e9edf5"
DIM = "#9aa6b8"
FAINT = "#76809a"
ACCENT = "#6d8dff"
ACCENT_TEXT = "#a9bcff"
FOCUS = "#8aa6ff"
ON_ACCENT = "#0b0e14"
OK = "#3ddc97"
WARN = "#ffb454"
ERROR = "#ff6b81"
OFFLINE = "#76809a"
MIN_CONTRAST = 4.5

SPACE = {"xs": 4, "s": 8, "m": 16, "l": 24, "xl": 40}
RADIUS = {"s": 10, "m": 16, "l": 20}
MOTION = {"fast": 120, "base": 240, "slow": 520}
EASE = QEasingCurve.Type.OutCubic
FONT_FAMILIES = ["Geist", "Geist Variable", "Inter", "Noto Sans", "Cantarell", "DejaVu Sans", "sans-serif"]
MIN_WIDTH, MIN_HEIGHT = 720, 460


def font(size=11, weight=QFont.Weight.Normal):
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def _lin(v):
    v = v / 255
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def luminance(colour):
    c = QColor(colour)
    return 0.2126 * _lin(c.red()) + 0.7152 * _lin(c.green()) + 0.0722 * _lin(c.blue())


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def readable(colour, background=None, ratio=MIN_CONTRAST + 0.1):
    """The colour, lightened towards white until it reads at the ratio on the background (by default on both the page and the panel colour of the
    current background). Used for any accent the user picks."""
    c = QColor(colour)
    backs = [background] if background is not None else [BG, PANEL]
    for _ in range(40):
        if all(contrast(c, b) >= ratio for b in backs):
            break
        c = QColor(int(c.red() + (255 - c.red()) * 0.1), int(c.green() + (255 - c.green()) * 0.1), int(c.blue() + (255 - c.blue()) * 0.1))
    return c


ACCENT_DEFAULT = "#6d8dff"
ACCENT_PRESETS = {"Slate": "#6d8dff", "Sky": "#6fb7ff", "Mint": "#5ce0b0", "Amber": "#ffbd6b", "Rose": "#ff8fae", "Violet": "#b48cff"}
# Flat dark backgrounds: the keys stay so saved settings and old choices still resolve.
BACKGROUNDS = {
    "indigo": {"label": "Slate", "bg": "#0b0e14", "depth": "#0b0e14", "panel": "#0f131b"},
    "graphite": {"label": "Graphite", "bg": "#0e1118", "depth": "#0e1118", "panel": "#0c0f15"},
    "ocean": {"label": "Ocean", "bg": "#0c1017", "depth": "#0c1017", "panel": "#0a0e13"},
    "plum": {"label": "Plum", "bg": "#141119", "depth": "#141119", "panel": "#11101a"},
    "black": {"label": "Black", "bg": "#08090c", "depth": "#08090c", "panel": "#06070a"},
}
THEMES = {
    "indigo": {"label": "Slate (default)", "accent": "#6d8dff", "background": "indigo", "classic": "ice"},
    "ocean": {"label": "Ocean", "accent": "#6fb7ff", "background": "ocean", "classic": "cyan"},
    "forest": {"label": "Forest", "accent": "#5ce0b0", "background": "graphite", "classic": "green"},
    "ember": {"label": "Ember", "accent": "#ffbd6b", "background": "black", "classic": "amber"},
    "rose": {"label": "Rose", "accent": "#ff8fae", "background": "plum", "classic": "pink"},
}
CHAT_SIZES = (10, 11, 12, 13, 14)
CHAT_DENSITY = ("comfortable", "compact")
DEFAULTS = {"accent": ACCENT_DEFAULT, "background": "indigo", "chat": {"size": 11, "density": "comfortable"}}
listeners = []
version = [0]


def settings():
    """The saved look (settings.json, ui2) with every key present and every value valid."""
    from ..voice import voices
    saved = voices.read_settings().get("ui2")
    saved = saved if isinstance(saved, dict) else {}
    out = {"accent": DEFAULTS["accent"], "background": "indigo", "chat": dict(DEFAULTS["chat"])}
    if isinstance(saved.get("accent"), str) and saved["accent"].startswith("#") and QColor(saved["accent"]).isValid():
        out["accent"] = QColor(saved["accent"]).name()
    if saved.get("background") in BACKGROUNDS:
        out["background"] = saved["background"]
    c = saved.get("chat") if isinstance(saved.get("chat"), dict) else {}
    if c.get("size") in CHAT_SIZES:
        out["chat"]["size"] = c["size"]
    if c.get("density") in CHAT_DENSITY:
        out["chat"]["density"] = c["density"]
    return out


def apply():
    """Make the saved look the current one: the background colours, then the accent lifted until it reads on that background. Caches are dropped."""
    global BG, BG_DEPTH, PANEL, ACCENT
    s = settings()
    bg = BACKGROUNDS[s["background"]]
    BG, BG_DEPTH, PANEL = bg["bg"], bg["depth"], bg["panel"]
    ACCENT = readable(s["accent"]).name()
    _cache["glass"].clear()
    version[0] += 1


def update(**changes):
    """Save a change to the look (accent, background, chat; chat takes a partial dict), apply it now and tell the listeners."""
    from ..voice import voices
    cur = settings()
    if "accent" in changes and QColor(str(changes["accent"])).isValid():
        cur["accent"] = QColor(str(changes["accent"])).name()
    if changes.get("background") in BACKGROUNDS:
        cur["background"] = changes["background"]
    if isinstance(changes.get("chat"), dict):
        cur["chat"].update(changes["chat"])
    data = voices.read_settings()
    data["ui2"] = cur
    voices.write_settings(data)
    apply()
    for fn in list(listeners):
        try:
            fn()
        except Exception as exc:
            swallowed("ui.design.update", exc)
    return settings()


def apply_theme(key):
    spec = THEMES[key]
    return update(accent=spec["accent"], background=spec["background"])


def pages_qss():
    """MausBot-dark surfaces for the widgets the older page style leaves white: tables, plain text
    boxes, headers, check boxes and drop-down lists."""
    return f"""
    QTableWidget, QPlainTextEdit {{ background: {INSET}; color: {TEXT}; border: 1px solid rgba(245,245,245,0.08); border-radius: {RADIUS['s']}px;
        gridline-color: rgba(245,245,245,0.06); selection-background-color: rgba(16,132,254,0.35); selection-color: {TEXT}; }}
    QTableWidget::item {{ padding: 4px 8px; }}
    QTableWidget::item:selected {{ background: rgba(16,132,254,0.35); color: {TEXT}; }}
    QHeaderView::section {{ background: transparent; color: {DIM}; border: none; border-bottom: 1px solid rgba(245,245,245,0.08); padding: 6px 8px; }}
    QTableCornerButton::section {{ background: transparent; border: none; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid rgba(245,245,245,0.45); background: transparent; }}
    QCheckBox::indicator:checked {{ background: {ACCENT}; border: 1px solid {ACCENT}; }}
    QCheckBox::indicator:focus {{ border: 2px solid {ACCENT}; }}
    QComboBox QAbstractItemView {{ background: #1f1f1f; color: {TEXT}; border: 1px solid rgba(245,245,245,0.12); selection-background-color: rgba(16,132,254,0.35); }}
    QComboBox {{ background: {INSET}; color: {TEXT}; border: 1px solid rgba(245,245,245,0.08); border-radius: {RADIUS['s']}px; padding: 5px 10px; }}
    QComboBox:focus, QPlainTextEdit:focus, QTableWidget:focus {{ border: 2px solid {ACCENT}; }}
    QSlider::groove:horizontal {{ height: 4px; background: {CONTROL}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {TEXT}; border: none; }}
    QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
    QProgressBar {{ background: {CONTROL}; border: none; border-radius: 6px; height: 12px; color: {TEXT}; }}
    QProgressBar::chunk {{ background: {ACCENT}; border-radius: 6px; }}
    """


def chat_qss():
    """Style for the chat bubbles: text size. Spacing lives in the bubble layout, set per role."""
    c = settings()["chat"]
    return f"QFrame#user QLabel, QFrame#bot QLabel {{ font-size: {c['size']}pt; }}"


def contrast_pairs():
    """(name, foreground, background) pairs that must read at MIN_CONTRAST or better."""
    pairs = []
    for bg_name, bg in (("bg", BG), ("panel", PANEL)):
        for name, fg in (("text", TEXT), ("dim", DIM), ("accent", ACCENT), ("ok", OK), ("warn", WARN), ("error", ERROR)):
            pairs.append((f"{name} on {bg_name}", fg, bg))
    pairs.append(("on-accent on accent", ON_ACCENT, ACCENT))
    pairs.append(("offline text on bg", OFFLINE, BG))
    return pairs


UI_FLAGS = ("low_power", "reduced_motion")


def ui_flags():
    """{low_power, reduced_motion} from settings.json ("ui"); anything missing is off."""
    from ..voice import voices
    saved = voices.read_settings().get("ui")
    saved = saved if isinstance(saved, dict) else {}
    return {k: bool(saved.get(k)) for k in UI_FLAGS}


def set_ui_flag(name, on):
    """Save low power or reduced motion, then tell the listeners so the windows pick up the new motion budget."""
    from ..voice import voices
    if name not in UI_FLAGS:
        return
    data = voices.read_settings()
    flags = dict(data["ui"]) if isinstance(data.get("ui"), dict) else {}
    flags[name] = bool(on)
    data["ui"] = flags
    voices.write_settings(data)
    version[0] += 1
    for fn in list(listeners):
        try:
            fn()
        except Exception as exc:
            swallowed("ui.design.set_ui_flag", exc)


def load_window():
    """The saved size of the main window, or the default."""
    from ..voice import voices
    try:
        w, h = voices.read_settings().get("glass_window", GLASS_SIZE)
        return max(MIN_WIDTH, min(4000, int(w))), max(MIN_HEIGHT, min(3000, int(h)))
    except (OSError, ValueError, TypeError):
        return GLASS_SIZE


def save_window(w, h):
    from ..voice import voices
    data = voices.read_settings()
    data["glass_window"] = [int(w), int(h)]
    voices.write_settings(data)


def low_power():
    return ui_flags()["low_power"]


def reduced_motion():
    return ui_flags()["reduced_motion"]


_cache = {"glass": {}}


def glass(w, h, radius=RADIUS["m"], hot=False):
    """A MausBot card surface: flat #1f1f1f fill with one hairline border. Rendered once per size."""
    key = (w, h, radius, hot, version[0])
    cache = _cache["glass"]
    if key in cache:
        return cache[key]
    if len(cache) > 6:
        cache.clear()
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(Qt.GlobalColor.transparent)
    if pm.isNull():  # out of memory: painting a null pixmap is a Qt fatal, an empty one is harmless
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(0.5, 0.5, w - 1, h - 1)
    p.setBrush(QColor(CARD))
    edge = QColor("#ffffff")
    edge.setAlpha(31)  # MausBot --color-edge: ink at 12%
    p.setPen(QPen(edge, 1))
    p.drawRoundedRect(r, radius, radius)
    p.end()
    cache[key] = pm
    return pm

def pill_surface(w, h, radius=24, hot=False):
    """The pill's glass tile: a translucent panel with a hairline edge, and an accent hairline on top while active."""
    key = ("pill", w, h, radius, hot, version[0])
    cache = _cache.setdefault("pill", {})
    if key in cache:
        return cache[key]
    if len(cache) > 6:
        cache.clear()
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(0.5, 0.5, w - 1, h - 1)
    p.setBrush(QColor(PANEL))
    p.setPen(QPen(QColor(EDGE_STRONG), 1))
    p.drawRoundedRect(r, radius, radius)
    if hot:
        p.setBrush(QColor(ACCENT))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(3, 3, w - 6, 3), 2, 2)
    p.end()
    cache[key] = pm
    return pm


# the edge pill and the main window: sizes and the two warning thresholds for the usage rings.
# Both surfaces are opaque, so text contrast never depends on the desktop.
PILL_SIZE = (88, 296)
GLASS_SIZE = (1200, 720)
GLASS_MENU = {"wide": 308, "narrow": 56}
RING_WARN, RING_FULL = 80, 100
GLASS_ALPHA = 255


def ring_colour(percent, capped=True):
    """Accent below 80 percent, amber from 80, red at 100; the dim colour when there is no cap to measure against."""
    if not capped:
        return DIM
    return ERROR if percent >= RING_FULL else WARN if percent >= RING_WARN else ACCENT


def glass_surface(w, h, radius=RADIUS["l"]):
    """The window body: solid MausBot app black (#121212) filling the whole window, hairline edge.
    The main window is opaque now (like MausBot's app window), so radius is ignored."""
    key = ("surface", w, h, radius, version[0])
    cache = _cache["glass"]
    if key in cache:
        return cache[key]
    if len(cache) > 6:
        cache.clear()
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(Qt.GlobalColor.transparent)
    if pm.isNull():
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRect(QRectF(0.5, 0.5, w - 1, h - 1))
    p.fillPath(path, QColor(BG))
    edge = QColor("#ffffff")
    edge.setAlpha(31)
    p.setPen(QPen(edge, 1))
    p.drawPath(path)
    p.end()
    cache[key] = pm
    return pm



def plane_pixmap(size=64, colour="#f5f5f5", accent="#1084fe"):
    """A paper plane pointing right and slightly up, the bot avatar. Drawn once per size/colour."""
    pm = QPixmap(max(1, int(size)), max(1, int(size)))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 100.0
    p.scale(s, s)

    def poly(points, colour):
        path = QPainterPath()
        path.moveTo(*points[0])
        for pt in points[1:]:
            path.lineTo(*pt)
        path.closeSubpath()
        p.fillPath(path, QColor(colour))

    poly([(6, 36), (94, 24), (38, 84), (30, 58)], colour)          # outer wing
    poly([(38, 84), (44, 54), (94, 24)], accent)                  # fold
    poly([(94, 24), (30, 58), (44, 54)], "#c9ccd4")               # inner shading
    p.end()
    return pm


def qss():
    """Chrome shared by the shell, MausBot style: flat controls, hairline borders, a clear focus ring,
    thin dark scrollbars."""
    return f"""
    QWidget {{ color: {TEXT}; font-family: "Geist", "Inter", "Noto Sans", "Cantarell", sans-serif; font-weight: 400; }}
    QPushButton, QToolButton {{ background: {CONTROL}; border: 1px solid transparent; border-radius: {RADIUS['s']}px;
        padding: 6px 14px; color: {TEXT}; }}
    QPushButton:hover, QToolButton:hover {{ background: #2c2c2c; }}
    QPushButton:pressed, QToolButton:pressed {{ background: {RAISED}; }}
    QPushButton:focus, QToolButton:focus {{ border: 2px solid {ACCENT}; padding: 5px 13px; }}
    QPushButton:disabled, QToolButton:disabled {{ color: {FAINT}; background: {INSET}; }}
    QLineEdit {{ background: {INSET}; border: 1px solid rgba(245,245,245,0.08); border-radius: 10px; padding: 8px 12px;
        color: {TEXT}; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
    QLineEdit:focus {{ border: 2px solid {ACCENT}; padding: 7px 11px; }}
    QListWidget {{ background: transparent; border: none; outline: none; }}
    QListWidget::item {{ padding: 8px 12px; border-radius: 10px; color: {TEXT}; }}
    QListWidget::item:selected {{ background: rgba(245,245,245,0.08); color: {TEXT}; border: 1px solid rgba(245,245,245,0.08); }}
    QListWidget::item:hover {{ background: rgba(245,245,245,0.04); }}
    QLabel#dim {{ color: {DIM}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: #3d3d3d; border-radius: 4px; min-height: 24px; min-width: 24px; }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: #555555; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; border: none; height: 0; width: 0; }}
    QTextEdit, QPlainTextEdit {{ background: {INSET}; border: 1px solid {EDGE}; border-radius: {RADIUS['s']}px; padding: 8px 12px;
        color: {TEXT}; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT}; }}
    QTextEdit:focus, QPlainTextEdit:focus {{ border: 2px solid {ACCENT}; padding: 7px 11px; }}
    QMenu {{ background: {PANEL}; border: 1px solid {EDGE}; border-radius: {RADIUS['m']}px; padding: 6px; }}
    QMenu::item {{ padding: 7px 24px 7px 16px; border-radius: 6px; color: {TEXT}; }}
    QMenu::item:selected {{ background: rgba(109,141,255,0.22); color: {TEXT}; }}
    QMenu::separator {{ height: 1px; background: {EDGE}; margin: 5px 8px; }}
    QDialog {{ background: {PANEL}; }}
    QDialog QLabel, QMessageBox QLabel {{ color: {TEXT}; }}
    QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {EDGE_STRONG}; padding: 5px 8px; }}
    QComboBox {{ background: {INSET}; border: 1px solid {EDGE}; border-radius: {RADIUS['s']}px; padding: 5px 10px; color: {TEXT}; }}
    QComboBox::drop-down {{ width: 22px; border: none; }}
    QComboBox QAbstractItemView {{ background: {PANEL}; color: {TEXT}; border: 1px solid {EDGE};
        selection-background-color: rgba(109,141,255,0.25); selection-color: {TEXT}; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px;
        border: 1px solid rgba(233,237,245,0.45); background: transparent; }}
    QCheckBox::indicator:checked {{ background: {ACCENT}; border: 1px solid {ACCENT}; }}
    QProgressBar {{ background: {CONTROL}; border: none; border-radius: 6px; height: 12px; color: {TEXT}; }}
    QProgressBar::chunk {{ background: {ACCENT}; border-radius: 6px; }}
    QTabWidget::pane {{ border: none; }}
    QHeaderView::section {{ background: transparent; color: {DIM}; border: none;
        border-bottom: 1px solid {EDGE}; padding: 6px 8px; }}
    QScrollArea {{ background: transparent; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    """


apply()
