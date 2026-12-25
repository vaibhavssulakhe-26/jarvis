"""The main window, MausBot-style: a frameless dark app window with an icon rail and bot sidebar on the left
(inbox, engine bots, tasks/threads, pages) and the page on the right (slim header with bot + engine pill, an
optional inspector panel, Home and Chat here: the conversation, the streamed reply, the ADVANCED badge, the exact
failure line, the @ mode picker, files dropped or attached, the mic, Talk and STOP; every other destination is a
page from `ui/pages` or the settings screen, built the first time it is opened). Closing this window returns to
the edge pill; the pill quits Jarvis.

While the window is hidden nothing in it is touched: events only update the model (the conversation log and the records the pages read), and the
widgets are brought up to date when it is shown. Updating a hidden widget makes the accessibility bridge complain about an invalid interface."""
import re
import shutil
import threading
from pathlib import Path
import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QKeySequence, QMovie, QPainter, QPalette, QPixmap, QShortcut
from PyQt6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSizeGrip, QSizePolicy, QStackedWidget,
                             QFileDialog, QToolButton, QVBoxLayout, QWidget)

from .. import alerts, features, platform
from ..actions import attach, events, mpvctl
from ..core import config, lang, state
from ..memory import threads
from . import design, markdown, privacy, status
from .call_view import CallView
from .captions import CaptionBar
from .orb import OrbWidget
from .pages.common import ConfirmBar, Ctx
from .shared import Bridge, Entry, Handle, ReplyState, announce, dispatch, first_available, mode_label, mode_text, modes_for, step_mode
from ..core.errors import swallowed
from ..voice import call

POLL_MS, POLL_LOW_MS = 500, 1000
PAGE_MS = 2000
SLOW_EVERY = 10
LOG_LIMIT = 60
LONG_MESSAGE = 600  # chars: longer chat messages collapse to a preview with a Show more button
# Requests Jarvis's own tools do better than a one-shot engine shortcut, even with an engine bot selected:
LOCAL_TOOL_RE = re.compile(r"(3d|stl|openscad|make (?:a|an|the)?.{0,30}model|image|picture|draw|website|web ?site|animation|video|gif|screenshot|screen|tab|browser|email|reminder)", re.I)

# (title, glyph); the menu column, then the footer. Study and Jobs show only when their switch is on.
MENU = (("Home", "⌂"), ("Chat", "✉"), ("Notes", "✎"), ("Models", "◎"), ("3D", "◇"), ("Media", "♪"), ("Code", "⌘"), ("Web", "⊕"), ("Study", "✓"), ("Jobs", "☰"), ("Team", "⚐"),
        ("Settings", "⚙"))
FOOTER = (("Activity", "≋"), ("Stats", "▤"))
GATED = {"Study": "STUDY", "Jobs": "JOBS", "Team": "TEAM"}
OWN = ("Home", "Chat")
# menu item -> settings section, for the two items that open the settings screen
SETTINGS_ITEMS = {"Models": "models", "Settings": "general"}


def build_page(title, ctx):
    """The page widget for a menu title (imported on first use, so the window opens fast and a page costs nothing until it is visited)."""
    if title == "3D":
        from .pages.models3d import Models3D
        return Models3D(ctx)
    module, name = {"Notes": ("notes", "Notes"), "Media": ("media", "Media"), "Code": ("code", "Code"), "Web": ("web", "Web"), "Study": ("study", "Study"),
                    "Jobs": ("jobs", "Jobs"), "Team": ("team", "Team"), "Activity": ("activity", "Activity"), "Stats": ("stats", "Stats"),
                    "Apps": ("apps", "Apps")}[title]
    import importlib
    return getattr(importlib.import_module(f".pages.{module}", __package__), name)(ctx)


class MenuItem(QPushButton):
    """One MausBot menu row: a glyph and a label (or the glyph alone when the column is narrow). The active row is a filled
    #f5f5f5-at-8% rounded row (--color-menu-active); a count (the alerts, on Activity) is drawn as a small badge and is also
    in the tooltip and the accessible name."""

    def __init__(self, title, glyph, nav):
        super().__init__()
        self.title, self.glyph, self.nav = title, glyph, nav
        self.active = False
        self.count = 0
        self.narrow = False
        self.setObjectName("menuitem")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.set_collapsed(False)

    def set_count(self, n):
        self.count = n
        word = f"{n} alert{'s' if n != 1 else ''}"
        self.setAccessibleName(f"{self.title}, {word}" if n else self.title)
        self.setToolTip(word if n and not self.narrow else (f"{self.title}, {word}" if n else (self.title if self.narrow else "")))
        self.update()

    def set_collapsed(self, narrow):
        self.narrow = narrow
        self.setText(self.glyph if narrow else f"{self.glyph}    {self.title}")
        self.setToolTip(self.title if narrow else "")
        align = "center" if narrow else "left"
        colour = design.TEXT if self.active else design.DIM
        self.setStyleSheet(f"QPushButton#menuitem {{ text-align: {align}; padding: 7px {4 if narrow else 12}px; border: 1px solid transparent; "
                           f"background: transparent; color: {colour}; font-size: 13px; border-radius: 10px; }} "
                           f"QPushButton#menuitem:hover {{ background: rgba(245,245,245,0.06); color: {design.TEXT}; }} "
                           f"QPushButton#menuitem:focus {{ border: 2px solid {design.ACCENT}; padding: 6px {3 if narrow else 11}px; }}")
        self.set_count(self.count)

    def set_active(self, on):
        self.active = on
        self.set_collapsed(self.narrow)  # refresh the text colour for the active row
        self.update()

    def paintEvent(self, ev):
        try:
            self._paint(ev)
        except Exception:
            pass  # a paint failure must never take the whole app down

    def _paint(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.active:
            tint = QColor("#f5f5f5")
            tint.setAlpha(20)  # MausBot --color-menu-active
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        p.end()
        super().paintEvent(ev)
        if self.count > 0:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            text = str(min(self.count, 99))
            w = 12 + 7 * len(text)
            box = QRectF(self.width() - w - (2 if self.narrow else 6), 4 if self.narrow else (self.height() - 20) / 2, w, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(design.ACCENT))
            p.drawRoundedRect(box, 10, 10)
            p.setPen(QColor(design.ON_ACCENT))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            p.end()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.nav(self, -1 if ev.key() == Qt.Key.Key_Up else 1)
        else:
            super().keyPressEvent(ev)


def copy_text(text):
    """Put text on the clipboard through the platform layer, else Qt's own clipboard. True when one of them took it."""
    try:
        from .. import platform
        platform.clipboard_write(text)
        return True
    except Exception:
        try:
            QApplication.clipboard().setText(text)
            return True
        except Exception:
            return False


COUNT_SUFFIX = re.compile(r"  \(\u00d7\d+\)$")


class Glass(QWidget):
    def __init__(self, pill=None, listen=True):
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("JARVIS Main")
        self.setWindowIcon(QIcon(design.plane_pixmap(64)))
        self.setAutoFillBackground(True)
        _pal = self.palette()
        _pal.setColor(QPalette.ColorRole.Window, QColor(design.BG))
        self.setPalette(_pal)
        self.setAcceptDrops(True)
        self.setMinimumSize(design.MIN_WIDTH, design.MIN_HEIGHT)
        self._desired = design.load_window()
        self.resize(*self._desired)
        self.pill = pill
        self.quitting = False
        self.collapsed = False
        self.where = "Home"
        self.sender = dispatch
        self.rs = ReplyState()
        self.ctx = Ctx(lambda text: self.sender_run(text))
        self.state_key = ""
        self.modes, self.found = [], []
        self.pages = {}
        self.hub = None
        self.log = []          # [role, text] for each message shown; the model behind the widgets
        self.labels = []       # the QLabel of each entry of log, created while the window is visible
        self.current = None    # index in log of the reply being streamed
        self.pending_file = None
        self.ticks = 0
        self.dirty = True
        self.rebuild = False
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self.bridge.changed.connect(self.load_thread)
        self.bot_engine = None
        self._build()
        self.call_view = CallView(self)
        self._style()
        for keys, fn in (("Ctrl+K", self.focus_search), ("Ctrl+B", self.toggle_menu), ("Ctrl+Q", self.quit_all), ("Ctrl+.", self.stop_all),
                         ("F11", self.toggle_full)):
            QShortcut(QKeySequence(keys), self).activated.connect(fn)
        self.listener = lambda kind, text: (self.ctx.on_event(kind, text), self.bridge.event.emit(kind, text))
        self.thread_listener = lambda *a, **k: self.bridge.changed.emit()
        if listen:
            events.listeners.append(self.listener)
            threads.changed.append(self.thread_listener)
        status.attach()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        self.page_timer = QTimer(self)
        self.page_timer.timeout.connect(self.refresh_page)
        self.page_timer.start(PAGE_MS)
        self.size_timer = QTimer(self)
        self.size_timer.setSingleShot(True)
        self.size_timer.timeout.connect(lambda: design.save_window(self.width(), self.height()))
        design.listeners.append(self.on_look)
        self.load_thread()

    # ---------- layout ----------
    def _build(self):
        # MausBot layout: a narrow icon rail, then the sidebar (bot tile, search, menu, VS/Apps row),
        # then the main area with a slim header (bot avatar + page title, model pill, window buttons).
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.menu = QFrame()
        self.menu.setObjectName("menu")
        menu_box = QHBoxLayout(self.menu)
        menu_box.setContentsMargins(0, 0, 0, 0)
        menu_box.setSpacing(0)

        def rail_button(text, tip, fn):
            btn = QToolButton()
            btn.setObjectName("railBtn")
            btn.setText(text)
            btn.setFixedSize(36, 36)
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(fn)
            return btn

        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(48)
        rail_col = QVBoxLayout(rail)
        rail_col.setContentsMargins(6, 10, 6, 10)
        rail_col.setSpacing(8)
        self.fold = rail_button("≡", "Collapse the menu", self.toggle_menu)
        rail_col.addWidget(self.fold)
        rail_col.addWidget(rail_button("+", "New chat", threads.new_chat))
        rail_col.addWidget(rail_button("⌂", "Home (back to chat)", lambda: self.select("Home")))
        rail_col.addStretch(1)
        self.rail_buttons = {}
        for title, glyph in (("Team", "⚐"), ("Apps", "⌗")) + FOOTER + (("Settings", "⚙"),):
            btn = rail_button(glyph, title, lambda _=False, t=title: self.select(t))
            self.rail_buttons[title] = btn
            rail_col.addWidget(btn)
        menu_box.addWidget(rail)

        self.menu_side = QWidget()
        col = QVBoxLayout(self.menu_side)
        col.setContentsMargins(12, 10, 12, 10)
        col.setSpacing(design.SPACE["s"])

        tile = QFrame()
        tile.setObjectName("botTile")
        tile.setFixedHeight(88)
        tile_box = QVBoxLayout(tile)
        tile_box.setContentsMargins(10, 10, 10, 8)
        tile_box.setSpacing(2)
        avatar_row = QHBoxLayout()
        avatar_row.addStretch(1)
        self.avatar = QLabel("")
        self.avatar.setObjectName("avatar")
        self.avatar.setPixmap(design.plane_pixmap(40))
        self.avatar.setFixedSize(40, 40)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setAccessibleName("Jarvis")
        avatar_row.addWidget(self.avatar)
        self.presence = QLabel("●")
        self.presence.setObjectName("presence")
        self.presence.setAccessibleName("Jarvis status")
        avatar_row.addWidget(self.presence, 0, Qt.AlignmentFlag.AlignBottom)
        avatar_row.addStretch(1)
        tile_box.addLayout(avatar_row)
        brand_row = QHBoxLayout()
        brand_row.addStretch(1)
        self.brand = Handle("JARVIS")
        self.brand.setObjectName("brand")
        self.brand.setToolTip("Drag to move")
        self.brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_row.addWidget(self.brand)
        brand_row.addStretch(1)
        tile_box.addLayout(brand_row)
        _sub = QLabel("Your assistant")
        _sub.setObjectName("dim")
        _sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile_box.addWidget(_sub)
        col.addWidget(tile)

        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search the menu and commands")
        self.search.textChanged.connect(self.on_search)
        self.search.returnPressed.connect(self.run_first)
        col.addWidget(self.search)
        self.results = QListWidget()
        self.results.setAccessibleName("Search results")
        self.results.setMaximumHeight(190)
        self.results.hide()
        self.results.itemActivated.connect(lambda item: self.run_feature(self.found[self.results.row(item)]))
        col.addWidget(self.results)

        self.items = {}
        holder = QWidget()
        inner = QVBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(2)

        # MausBot sidebar: Inbox on top, then the bots (Jarvis brain + team engines), then this bot's
        # tasks (the saved chats), then the pages menu. All of it scrolls as one column.
        self.inbox_btn = QPushButton("✉  Inbox")
        self.inbox_btn.setObjectName("botRow")
        self.inbox_btn.setCheckable(True)
        self.inbox_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inbox_btn.setToolTip("Alerts, activity and waiting questions")
        self.inbox_btn.setAccessibleName("Inbox")
        self.inbox_btn.clicked.connect(lambda: self.select("Activity"))
        self.inbox_btn.toggled.connect(lambda on: on and self.select("Activity"))
        inner.addWidget(self.inbox_btn)

        self.bots_label = QLabel("Bots")
        self.bots_label.setObjectName("dim")
        inner.addWidget(self.bots_label)
        self.bots_box = QWidget()
        bots_col = QVBoxLayout(self.bots_box)
        bots_col.setContentsMargins(0, 0, 0, 0)
        bots_col.setSpacing(2)
        self.bot_buttons = {}

        def _bot_row(engine, label, dot, tip):
            btn = QPushButton(f"{dot}  {label}")
            btn.setObjectName("botRow")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.setAccessibleName(label)
            btn.clicked.connect(lambda _=False, e=engine: self.select_bot(e))
            btn.toggled.connect(lambda on, e=engine: on and self.select_bot(e))
            self.bot_buttons[engine] = btn
            bots_col.addWidget(btn)
            return btn

        _bot_row("", "Jarvis", "●", "Jarvis brain: local model, cloud when asked, voice and tools")
        try:
            from ..brain import team as _team
            _engines = sorted(_team.ENGINES)
        except Exception:
            _team, _engines = None, []
        _bot_names = {"claude": "Claude", "codex": "Codex", "grok": "Grok", "opencode": "OpenCode",
                      "ollama": "Ollama (local)", "hermes": "Hermes"}
        for _name in _engines:
            _label = _bot_names.get(_name, _name.capitalize())
            if _team is None or not _team._bin(_name):
                _dot, _tip = "○", f"{_label}: not installed on this laptop"
            elif _name == "codex" and not (Path.home() / ".codex" / "auth.json").exists():
                _dot, _tip = "○", f"{_label}: installed, not signed in yet"
            elif _name == "claude" and not (Path.home() / ".claude").exists():
                _dot, _tip = "○", f"{_label}: installed, not signed in yet"
            else:
                _dot, _tip = "●", f"{_label}: ready. Messages go to this engine (guarded, local fallback)."
            if _name == "ollama":
                _tip = "Ollama (local): answers on this laptop, no cloud calls."
            _bot_row(_name, _label, _dot, _tip)
        inner.addWidget(self.bots_box)

        self.tasks_head = QWidget()
        _th = QHBoxLayout(self.tasks_head)
        _th.setContentsMargins(0, 0, 0, 0)
        _th.setSpacing(4)
        self.tasks_btn = QPushButton("Tasks  ›")
        self.tasks_btn.setObjectName("botRow")
        self.tasks_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tasks_btn.setToolTip("Open the conversation list")
        self.tasks_btn.setAccessibleName("Tasks, open conversations")
        self.tasks_btn.clicked.connect(lambda: self._show_convs(True))
        _th.addWidget(self.tasks_btn, 1)
        _th.addStretch(1)
        self.new_task_btn = QToolButton()
        self.new_task_btn.setObjectName("railBtn")
        self.new_task_btn.setText("+")
        self.new_task_btn.setFixedSize(24, 24)
        self.new_task_btn.setToolTip("New task")
        self.new_task_btn.setAccessibleName("New task")
        self.new_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_task_btn.clicked.connect(threads.new_chat)
        _th.addWidget(self.new_task_btn)
        inner.addWidget(self.tasks_head)
        self.tasks_list = QListWidget()
        self.tasks_list.setObjectName("tasksList")
        self.tasks_list.setAccessibleName("Tasks")
        self.tasks_list.setMaximumHeight(96)
        self.tasks_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tasks_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tasks_list.itemClicked.connect(lambda item: threads.switch(item.data(Qt.ItemDataRole.UserRole)))
        inner.addWidget(self.tasks_list)

        self.menu_label = QLabel("Menu")
        self.menu_label.setObjectName("dim")
        inner.addWidget(self.menu_label)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        for i, (title, glyph) in enumerate(MENU):
            item = MenuItem(title, glyph, self.step_menu)
            item.clicked.connect(lambda _=False, t=title: self.select(t))
            self.items[title] = item
            grid.addWidget(item, i // 2, i % 2)
        inner.addLayout(grid)
        inner.addStretch(1)
        self.menu_scroll = QScrollArea()
        self.menu_scroll.setObjectName("menuScroll")
        self.menu_scroll.setWidgetResizable(True)
        self.menu_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.menu_scroll.setWidget(holder)
        self.menu_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        col.addWidget(self.menu_scroll, 1)

        # Conversations view: the full-height left-side list the Tasks button opens (was a middle
        # column in the Chat page; now it replaces the sidebar scroll while open).
        self.convs_box = QWidget()
        _cv = QVBoxLayout(self.convs_box)
        _cv.setContentsMargins(0, 0, 0, 0)
        _cv.setSpacing(6)
        self.convs_back = QPushButton("← Back")
        self.convs_back.setObjectName("appsBtn")
        self.convs_back.setFixedHeight(32)
        self.convs_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.convs_back.setToolTip("Back to bots and menu")
        self.convs_back.setAccessibleName("Back to menu")
        self.convs_back.clicked.connect(lambda: self._show_convs(False))
        _cv.addWidget(self.convs_back)
        self.convs = QListWidget()
        self.convs.setAccessibleName("Conversations")
        self.convs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.convs.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.convs.itemClicked.connect(lambda item: threads.switch(item.data(Qt.ItemDataRole.UserRole)))
        _new, _delete = QPushButton("New chat"), QPushButton("Delete")
        _new.clicked.connect(threads.new_chat)
        _delete.clicked.connect(lambda: threads.delete(threads.current()["id"]))
        _cv.addWidget(_new)
        _cv.addWidget(self.convs, 1)
        _cv.addWidget(_delete)
        col.addWidget(self.convs_box, 1)
        self.convs_box.hide()
        self.rule = QFrame()
        self.rule.setFrameShape(QFrame.Shape.HLine)
        self.rule.setStyleSheet("color: rgba(245,245,245,0.08); background: rgba(245,245,245,0.08); border: none;")
        self.rule.setFixedHeight(1)
        col.addWidget(self.rule)
        foot = QVBoxLayout()
        foot.setSpacing(2)
        for title, glyph in FOOTER:
            self._add_item(foot, title, glyph)
        col.addLayout(foot)
        self.order = [self.items[t] for t, _ in MENU + FOOTER]

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        _names = (config.FULL_NAME or config.SHORT_NAME or "").split()
        _initials = "".join(w[0] for w in _names[:2]).upper() or "○"
        self.user_avatar = QLabel(_initials)
        self.user_avatar.setObjectName("userAvatar")
        self.user_avatar.setFixedSize(32, 32)
        self.user_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.user_avatar.setAccessibleName("You")
        bottom.addWidget(self.user_avatar)
        self.apps_btn = QPushButton("Apps  ⌗")
        self.apps_btn.setObjectName("appsBtn")
        self.apps_btn.setFixedHeight(32)
        self.apps_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apps_btn.setToolTip("Apps and capabilities")
        self.apps_btn.setAccessibleName("Apps and capabilities")
        self.apps_btn.clicked.connect(lambda: self.select("Apps"))
        bottom.addWidget(self.apps_btn, 1)
        col.addLayout(bottom)
        menu_box.addWidget(self.menu_side, 1)

        side = QFrame()
        side.setObjectName("side")
        side_col = QVBoxLayout(side)
        side_col.setContentsMargins(design.SPACE["m"], 8, design.SPACE["m"], design.SPACE["s"])
        side_col.setSpacing(design.SPACE["s"])
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.head_avatar = QLabel("")
        self.head_avatar.setObjectName("headAvatar")
        self.head_avatar.setPixmap(design.plane_pixmap(34))
        self.head_avatar.setFixedSize(34, 34)
        self.head_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.head_avatar.setAccessibleName("Jarvis")
        self.head_avatar.hide()
        self.head_orb = OrbWidget(40)
        bar.addWidget(self.head_orb)
        bar.addWidget(self.head_avatar)
        self.bot_name = QLabel("")
        self.bot_name.setObjectName("dim")
        self.bot_name.setAccessibleName("Selected bot")
        self.bot_name.hide()
        bar.addWidget(self.bot_name)
        self.title = Handle("Home")
        self.title.setObjectName("title")
        self.title.setToolTip("Drag to move")
        self.model_btn = QPushButton("✦ Jarvis ▾")
        self.model_btn.setObjectName("modelBtn")
        self.model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.model_btn.setToolTip("Brain mode, or the selected bot's engine. Click to choose.")
        self.model_btn.setAccessibleName("Brain mode and engine")
        self.model_btn.clicked.connect(self.show_model_menu)
        self.call_btn = QToolButton()
        self.call_btn.setObjectName("headBtn")
        self.call_btn.setText("Call")
        self.call_btn.setToolTip("Start a hands-free voice call")
        self.call_btn.setAccessibleName("Start a call")
        self.call_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.call_btn.clicked.connect(lambda: self.start_call("casual"))
        _call_menu = QMenu(self.call_btn)
        for _key, (_name, _line) in call.SCENARIOS.items():
            _call_menu.addAction(_name, lambda k=_key: self.start_call(k))
        self.call_btn.setMenu(_call_menu)
        self.inspect_btn = QToolButton()
        self.inspect_btn.setObjectName("headBtn")
        self.inspect_btn.setText("▣")
        self.inspect_btn.setFixedSize(34, 34)
        self.inspect_btn.setCheckable(True)
        self.inspect_btn.setToolTip("Studio panel")
        self.inspect_btn.setAccessibleName("Toggle studio panel")
        self.inspect_btn.toggled.connect(self._inspector_toggled)
        self.full_btn = self.inspect_btn
        self.new_btn = rail_button("+", "New chat", threads.new_chat)
        self.new_btn.setObjectName("headBtn")
        self.minimise = QToolButton()
        self.minimise.setText("–")
        self.minimise.setAccessibleName("Minimise")
        self.minimise.clicked.connect(self.showMinimized)
        self.closer = QToolButton()
        self.closer.setText("✕")
        self.closer.setAccessibleName("Close the window and return to the pill")
        self.closer.setToolTip("Back to the pill")
        self.closer.clicked.connect(self.close)
        for b in (self.minimise, self.closer):
            b.setFixedSize(32, 32)
            b.setObjectName("headBtn")
        bar.addWidget(self.title, 1)
        bar.addWidget(self.model_btn)
        bar.addWidget(self.call_btn)
        bar.addWidget(self.full_btn)
        bar.addWidget(self.new_btn)
        bar.addWidget(self.minimise)
        bar.addWidget(self.closer)
        side_col.addLayout(bar)

        self.confirm = ConfirmBar(self.ctx)
        side_col.addWidget(self.confirm)
        self.stack = QStackedWidget()
        self.stack.setAutoFillBackground(True)
        _pal = self.stack.palette()
        _pal.setColor(QPalette.ColorRole.Window, QColor(design.BG))
        self.stack.setPalette(_pal)
        self.chat = self._chat_page()
        self.stack.addWidget(self.chat)

        self.inspector = QFrame()
        self.inspector.setObjectName("inspector")
        self.inspector.setFixedWidth(300)
        _ibox = QVBoxLayout(self.inspector)
        _ibox.setContentsMargins(14, 12, 14, 12)
        _ibox.setSpacing(8)
        _head = QHBoxLayout()
        _ih = QLabel("Studio")
        _ih.setStyleSheet("font-size: 15px; font-weight: 600;")
        _head.addWidget(_ih, 1)
        self.studio_close = QToolButton()
        self.studio_close.setObjectName("headBtn")
        self.studio_close.setText("✕")
        self.studio_close.setFixedSize(28, 28)
        self.studio_close.setToolTip("Hide studio panel")
        self.studio_close.setAccessibleName("Hide studio panel")
        self.studio_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.studio_close.clicked.connect(lambda: self.inspect_btn.setChecked(False))
        _head.addWidget(self.studio_close)
        _ibox.addLayout(_head)
        self.studio_prompt = QPlainTextEdit()
        self.studio_prompt.setObjectName("studioPrompt")
        self.studio_prompt.setPlaceholderText("Describe what to create…")
        self.studio_prompt.setFixedHeight(64)
        self.studio_prompt.setAccessibleName("Describe what to create")
        _ibox.addWidget(self.studio_prompt)
        _sgrid = QGridLayout()
        _sgrid.setContentsMargins(0, 0, 0, 0)
        _sgrid.setSpacing(6)
        _sgrid.setColumnStretch(0, 1)
        _sgrid.setColumnStretch(1, 1)
        for i, (slabel, glyph, template) in enumerate(self.STUDIO_KINDS):
            sb = QPushButton(f"{glyph}  {slabel}")
            sb.setObjectName("studioBtn")
            sb.setFixedHeight(36)
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.setAccessibleName(slabel)
            sb.clicked.connect(lambda _=False, t=template: self._studio_create(t))
            _sgrid.addWidget(sb, i // 2, i % 2)
        _ibox.addLayout(_sgrid)
        _rl = QLabel("Recent creations")
        _rl.setObjectName("dim")
        _ibox.addWidget(_rl)
        self.studio_list = QListWidget()
        self.studio_list.setObjectName("tasksList")
        self.studio_list.setAccessibleName("Recent creations")
        self.studio_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.studio_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.studio_list.itemClicked.connect(self._studio_open)
        _ibox.addWidget(self.studio_list, 1)
        self.insp_details = QLabel("")
        self.insp_details.setObjectName("dim")
        self.insp_details.setWordWrap(True)
        self.insp_details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        _ibox.addWidget(self.insp_details)
        _al = QLabel("Activity")
        _al.setObjectName("dim")
        _ibox.addWidget(_al)
        self.insp_activity = QLabel("No activity yet.")
        self.insp_activity.setWordWrap(True)
        self.insp_activity.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.insp_activity.setStyleSheet("font-family: monospace; font-size: 11px;")
        _ibox.addWidget(self.insp_activity)
        self.export_btn = QPushButton("Export chat…")
        self.export_btn.setObjectName("appsBtn")
        self.export_btn.setFixedHeight(32)
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.setToolTip("Save this conversation as a markdown file")
        self.export_btn.setAccessibleName("Export chat")
        self.export_btn.clicked.connect(self.export_thread)
        _ibox.addWidget(self.export_btn)
        self.inspect_btn.setChecked(True)
        _content = QHBoxLayout()
        _content.setSpacing(12)
        _content.addWidget(self.stack, 1)
        _content.addWidget(self.inspector)
        side_col.addLayout(_content, 1)
        grip = QHBoxLayout()
        grip.addStretch(1)
        grip.addWidget(QSizeGrip(self))
        side_col.addLayout(grip)

        root.addWidget(self.menu)
        root.addWidget(side, 1)
        self.set_menu(False)
        self.select("Home")
        self.show_gated()
        self.bot_engine = None
        try:
            from ..voice import voices as _voices
            _saved_bot = (_voices.read_settings().get("ui2") or {}).get("bot") or ""
        except Exception:
            _saved_bot = ""
        self.select_bot(_saved_bot if _saved_bot in self.bot_buttons else "", save=False)
        self.fill_tasks()

    def _add_item(self, col, title, glyph):
        item = MenuItem(title, glyph, self.step_menu)
        item.clicked.connect(lambda _=False, t=title: self.select(t))
        self.items[title] = item
        col.addWidget(item)

    # ---------- bots, brain mode, inspector (MausBot-style) ----------
    BOT_NAMES = {"": "Jarvis", "claude": "Claude", "codex": "Codex", "grok": "Grok", "opencode": "OpenCode",
                 "ollama": "Ollama (local)", "hermes": "Hermes"}
    MODE_LABELS = {"local_first": "Local first", "hybrid": "Hybrid", "offline": "Offline"}
    STUDIO_KINDS = (("Image", "▣", "make an image of {t}"), ("Animation", "▶", "make an animation about {t}"),
                    ("Video / GIF", "▶", "make an ascii video about {t}"), ("3D model", "◆", "make a 3D model of {t}"),
                    ("Website", "⊕", "make a website for {t}"), ("Quiz", "✓", "quiz me about {t}"),
                    ("Mind map", "◇", "summarise my notes as a mind map about {t}"),
                    ("Flashcards", "▤", "make flashcards from my notes about {t}"))

    def _show_convs(self, open_):
        """Tasks button: swap the sidebar scroll for the full-height conversation list (and back)."""
        self.menu_scroll.setVisible(not open_)
        self.convs_box.setVisible(open_)
        if open_:
            self.fill_list()

    def _bot_label(self, engine=None):
        engine = getattr(self, "bot_engine", None) if engine is None else engine
        return self.BOT_NAMES.get(engine or "", (engine or "Jarvis").capitalize())

    def select_bot(self, engine, save=True):
        """Pick the bot the composer talks to: Jarvis (the brain, default, engine None) or a team engine
        (claude/codex/grok/opencode/ollama/hermes), whose answers come from dispatch.agent_shortcut."""
        engine = engine or ""
        self.bot_engine = engine or None
        for key, btn in self.bot_buttons.items():
            btn.setChecked(key == engine)
        label = self._bot_label(engine)
        if engine:
            self.head_avatar.setPixmap(QPixmap())
            self.head_avatar.setText((label[0] or "J").upper())
        else:
            self.head_avatar.setText("")
            self.head_avatar.setPixmap(design.plane_pixmap(34))
        self.head_avatar.setVisible(bool(engine))
        self.head_orb.setVisible(not engine)
        self.head_avatar.setAccessibleName(label)
        self.bot_name.setText(label if engine else "")
        self.bot_name.setVisible(bool(engine))
        if save:
            try:
                from ..voice import voices
                data = voices.read_settings()
                ui2 = dict(data.get("ui2") or {})
                ui2["bot"] = engine
                data["ui2"] = ui2
                voices.write_settings(data)
            except Exception as exc:
                swallowed("ui.glass.select_bot", exc)
        if getattr(self, "state_key", ""):
            self.set_state(self.state_key)
        elif self.isVisible():
            self.poll()

    def show_model_menu(self):
        """The header engine pill, MausBot-style: pick the brain mode (saved, like a model choice), force
        the advanced tier for the next message, or open Models and providers."""
        menu = QMenu(self)
        menu.setStyleSheet(f"QMenu {{ background: {design.CARD}; color: {design.TEXT}; border: 1px solid rgba(245,245,245,0.12); "
                           f"border-radius: 12px; padding: 6px; }}"
                           f"QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 8px; }}"
                           f"QMenu::item:selected {{ background: rgba(245,245,245,0.08); }}")
        mode = config.brain_mode()
        for key, label in self.MODE_LABELS.items():
            act = menu.addAction(f"{'● ' if mode == key and not self.bot_engine else '○ '}{label}")
            act.triggered.connect(lambda _=False, m=key: self._set_brain_mode(m))
        menu.addSeparator()
        menu.addAction("Advanced for next message").triggered.connect(self._advanced_next)
        menu.addSeparator()
        menu.addAction("Models and providers…").triggered.connect(lambda: self.select("Models"))
        menu.exec(self.model_btn.mapToGlobal(self.model_btn.rect().bottomLeft()))

    def _set_brain_mode(self, mode):
        try:
            config.set_brain_mode(mode)
        except Exception as exc:
            swallowed("ui.glass.set_brain_mode", exc)
            self.show_problem(f"Could not save brain mode: {exc}")
            return
        if self.bot_engine:
            self.select_bot("")
        if self.isVisible():
            self.poll()

    def _advanced_next(self):
        if self.bot_engine:
            self.select_bot("")
        text = self.entry.toPlainText().strip()
        if not text.startswith("@advanced"):
            self.entry.setPlainText("@advanced " + text if text else "@advanced ")
        cursor = self.entry.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.entry.setTextCursor(cursor)
        self.entry.setFocus()

    def _inspector_toggled(self, on):
        self.inspector.setVisible(on)
        if on:
            self.refresh_inspector()

    def toggle_inspector(self):
        show = not self.inspector.isVisible()
        self.inspect_btn.setChecked(show)
        self._inspector_toggled(show)

    def refresh_inspector(self):
        if not self.inspector.isVisible():
            return
        try:
            cur = threads.current()
            details = [f"Task: {cur.get('title', 'Chat')}", f"ID: {cur.get('id', '')}", f"Messages: {len(cur.get('messages', []))}"]
        except Exception:
            details = ["Task: unavailable"]
        details.append(f"Assistant: {self._bot_label()} ({'Jarvis brain' if not self.bot_engine else 'team engine'})")
        details.append(f"Brain mode: {config.brain_mode().replace('_', ' ')}")
        snap = getattr(self, "_snap", None)
        if snap is not None:
            details.append(f"Status: {status.STATES[status.resolve(snap)][2]}")
            details.append(f"Brain: {status.brain_label(snap)} · Mic: {status.mic_label(snap)} · {status.connection_label(snap)}")
        if self.pending_file:
            details.append(f"Attached: {self.pending_file}")
        self.insp_details.setText("\n".join(details))
        lines = list(reversed(self.ctx.activity[-25:]))
        self.insp_activity.setText("\n".join(lines) if lines else "No activity yet. Ask Jarvis something and its steps show here.")
        self._refresh_studio()

    def _studio_create(self, template):
        """Studio grid button: with a topic in the prompt box, send the completed request now; without
        one, prefill the composer with the template for the user to finish."""
        topic = self.studio_prompt.toPlainText().strip()
        self.select("Home")
        if not topic:
            self.entry.setPlainText(template.format(t=""))
            cursor = self.entry.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.entry.setTextCursor(cursor)
            self.entry.setFocus()
            return
        self.entry.setPlainText(template.format(t=topic))
        self.send()

    def _studio_open(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        try:
            from .. import platform
            platform.open_target(str(path))
        except Exception as exc:
            swallowed("ui.glass._studio_open", exc)
            self.chip.setText("Could not open " + str(path))
            self.chip.show()

    def _refresh_studio(self):
        """Recent creations for the Studio list: 3D models from models/, images/videos/GIFs from data/creative/, newest first."""
        if not self.inspector.isVisible():
            return
        found = []
        try:
            for stl in (Path(config.ROOT) / "models").glob("*/model.stl"):
                found.append((stl.stat().st_mtime, "◆  3D  " + stl.parent.name, str(stl)))
        except OSError:
            pass
        try:
            for f in (Path(config.DATA) / "creative").glob("*/*"):
                if f.suffix.lower() in (".png", ".svg", ".mp4", ".gif"):
                    glyph = "▶" if f.suffix.lower() in (".mp4", ".gif") else "▣"
                    found.append((f.stat().st_mtime, f"{glyph}  {f.parent.name}", str(f)))
        except OSError:
            pass
        found.sort(reverse=True)
        self.studio_list.clear()
        for _, label, path in found[:12]:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.studio_list.addItem(item)

    def export_thread(self):
        """Save the current conversation as markdown (MausBot's share/export, as a local file)."""
        try:
            cur = threads.current()
        except Exception:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export chat", f"{cur.get('id', 'chat')}.md", "Markdown (*.md)")
        if not path:
            return
        lines = [f"# {cur.get('title', 'Chat')}", ""]
        for m in cur.get("messages", []):
            who = "You" if m.get("role") == "user" else "Jarvis"
            lines.append(f"**{who}:** {m.get('text', '')}\n")
        try:
            Path(path).write_text("\n".join(lines), encoding="utf-8")
        except OSError as e:
            self.show_problem(f"Could not save the chat: {e}")
            return
        self.chip.setText("Chat exported to " + path)
        self.chip.show()

    def fill_tasks(self):
        if not hasattr(self, "tasks_list") or (getattr(self, "_shown_once", False) and not self.isVisible()):
            return
        try:
            cur_id = threads.current()["id"]
            rows = threads.listing()[:30]
        except Exception:
            return
        self.tasks_list.clear()
        for r in rows:
            item = QListWidgetItem(f"{r['title']}  ({r['count']})")
            item.setData(Qt.ItemDataRole.UserRole, r["id"])
            item.setToolTip(f"{r['title']} · {r.get('updated', '')} · {r['count']} messages")
            self.tasks_list.addItem(item)
            if r["id"] == cur_id:
                self.tasks_list.setCurrentItem(item)

    def update_inbox(self):
        if not self.isVisible():
            return
        try:
            n = alerts.count()
        except Exception:
            n = 0
        self.inbox_btn.setText(f"✉  Inbox · {n}" if n else "✉  Inbox")
        self.inbox_btn.setToolTip(f"{n} alert{'s' if n != 1 else ''}: activity and waiting questions" if n else "Alerts, activity and waiting questions")

    def _run_bot(self, engine, text):
        """A message for a team-engine bot: one guarded one-shot shortcut, answered in the same conversation.
        The engine gets the recent conversation (including image descriptions saved as replies) so follow-ups
        like "who is she" resolve instead of starting from amnesia every message."""
        events.emit("you", text)
        label = self._bot_label(engine)
        goal = text
        try:
            lines = []
            for m in threads.context(turns=6, per_message=450, skip_last=text):
                if m["role"] == "system":
                    lines.append(m["content"][:600])
                else:
                    lines.append(f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content']}")
            if lines:
                goal = text + "\n\nConversation so far in this chat (use it to understand references like 'who is she', do not repeat it back):\n" + "\n".join(lines)[-3500:]
        except Exception:
            pass
        try:
            from ..brain import dispatch as _dispatch
            result = _dispatch.agent_shortcut(engine, goal)
        except Exception as exc:
            result = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        if result.get("ok") and result.get("text"):
            events.emit("jarvis", str(result["text"])[:4000])
        else:
            events.emit("jarvis", f"{label} couldn't answer just now: {result.get('reason') or 'no answer'}. "
                                   "(Pick Jarvis in the sidebar to use the normal brain, voice and tools.)")

    def _chat_page(self):
        page = QWidget()
        outer = QHBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(design.SPACE["m"])
        main = QVBoxLayout()
        main.setSpacing(design.SPACE["s"])
        self.strip = QLabel()
        self.strip.setObjectName("dim")
        self.strip.setTextFormat(Qt.TextFormat.RichText)
        self.strip.setAccessibleName("Brains and memory")
        main.addWidget(self.strip)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setAccessibleName("Conversation")
        body = QWidget()
        body.setAutoFillBackground(True)
        _bpal = body.palette()
        _bpal.setColor(QPalette.ColorRole.Window, QColor(design.BG))
        body.setPalette(_bpal)
        body.setMaximumWidth(760)
        self.flow = QVBoxLayout(body)
        self.flow.setContentsMargins(0, 0, 8, 0)
        self.flow.setSpacing(12)
        self.hello = QWidget()
        _hl = QVBoxLayout(self.hello)
        _hl.setContentsMargins(0, 28, 0, 8)
        _hl.setSpacing(design.SPACE["m"])
        self.hero_orb = OrbWidget(170)
        _hl.addWidget(self.hero_orb, 0, Qt.AlignmentFlag.AlignHCenter)
        _title = QLabel(status.greeting())
        self.hello_title = _title
        _title.setStyleSheet("font-size: 22px; font-weight: 600;")
        _title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _hl.addWidget(_title)
        _sub = QLabel("Ask anything, or pick a starting point. Jarvis shows its working as it goes.")
        _sub.setObjectName("dim")
        _sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _sub.setWordWrap(True)
        _hl.addWidget(_sub)
        _chips = QHBoxLayout()
        for _label, _prompt in (("Make a video", "make an animation about a robot learning to dance"),
                                ("Ask Codex", "ask codex to explain what it can do"),
                                ("Make an image", "draw a poster for a winter coding camp"),
                                ("Check my engines", "which engines are ready")):
            _b = QPushButton(_label)
            _b.setCursor(Qt.CursorShape.PointingHandCursor)
            _b.setStyleSheet("QPushButton { border-radius: 18px; padding: 7px 14px; background: #1f1f1f; border: 1px solid rgba(245,245,245,0.08); }"
                             "QPushButton:hover { background: #2c2c2c; }")
            _b.clicked.connect(lambda _=False, p=_prompt: (self.entry.setPlainText(p), dispatch(p)))
            _chips.addWidget(_b)
        _hl.addLayout(_chips)
        self.flow.addWidget(self.hello)
        self.flow.addStretch(1)
        self.scroll.setWidget(body)
        main.addWidget(self.scroll, 1)

        self.caption = CaptionBar()
        main.addWidget(self.caption)
        line = QHBoxLayout()
        self.dot = QLabel()
        self.status = QLabel()
        self.status.setAccessibleName("Status")
        self.badge = QLabel("ADVANCED")
        self.badge.hide()
        line.addWidget(self.dot)
        line.addWidget(self.status, 1)
        line.addWidget(self.badge)
        main.addLayout(line)
        self.problem = QLabel()
        self.problem.setObjectName("problem")
        self.problem.setWordWrap(True)
        self.problem.hide()
        main.addWidget(self.problem)
        self.chip = QLabel()
        self.chip.setObjectName("dim")
        self.chip.hide()
        main.addWidget(self.chip)

        self.picker = QListWidget()
        self.picker.setAccessibleName("Modes")
        self.picker.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.picker.hide()
        self.working = QLabel()
        self.working.setObjectName("dim")
        self.working.setAccessibleName("What Jarvis is doing")
        self.working.setWordWrap(True)
        self.working.hide()
        main.addWidget(self.working)
        main.addWidget(self.picker)
        row = QHBoxLayout()
        row.setSpacing(8)
        composer = QFrame()
        composer.setObjectName("composer")
        crow = QHBoxLayout(composer)
        crow.setContentsMargins(8, 6, 8, 6)
        crow.setSpacing(6)
        self.attach_btn = QPushButton("+")
        self.attach_btn.setObjectName("composerBtn")
        self.attach_btn.setFixedSize(34, 34)
        self.attach_btn.setToolTip("Attach a file")
        self.attach_btn.setAccessibleName("Attach a file")
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach_btn.clicked.connect(self.attach_file)
        self.entry = Entry()
        self.entry.setPlaceholderText("Ask Jarvis…  (@ modes · drop files here)")
        self.entry.setStyleSheet("QPlainTextEdit { background: transparent; border: none; padding: 7px 6px; }")
        self.talk_btn = QPushButton("Talk")
        self.talk_btn.setObjectName("talkBtn")
        self.talk_btn.setFixedHeight(38)
        self.talk_btn.setMinimumWidth(56)
        self.talk_btn.setToolTip("Hold to talk, no wake word needed")
        self.talk_btn.setAccessibleName("Hold to talk")
        self.talk_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic = QPushButton("🎙")
        self.mic.setObjectName("composerBtn")
        self.mic.setFixedSize(38, 38)
        self.mic.setCheckable(True)
        self.mic.setAccessibleName("Microphone")
        self.mic.setToolTip("Microphone")
        self.mic.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn = QPushButton("↑")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setFixedSize(38, 38)
        self.send_btn.setToolTip("Send")
        self.send_btn.setAccessibleName("Send")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        for w, s in ((self.attach_btn, 0), (self.entry, 1), (self.talk_btn, 0), (self.mic, 0), (self.send_btn, 0)):
            crow.addWidget(w, s)
        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setFixedHeight(38)
        self.stop_btn.setToolTip("Stop speech, music and the browser agent (Ctrl+.)")
        self.stop_btn.setAccessibleName("Stop everything")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(composer, 1)
        row.addWidget(self.stop_btn)
        main.addLayout(row)
        outer.addLayout(main, 1)

        self.entry.submitted.connect(self.send)
        self.entry.escaped.connect(self.entry.clear)
        self.entry.step.connect(self.move_pick)
        self.entry.picked.connect(self.choose)
        self.entry.textChanged.connect(self.update_picker)
        self.picker.itemClicked.connect(lambda item: self.choose(item))
        self.send_btn.clicked.connect(self.send)
        self.mic.toggled.connect(lambda on: self.toggle_mic() if on != (self.state_key != "idle") else None)
        self.stop_btn.clicked.connect(self.stop_all)
        self.talk_btn.pressed.connect(self.talk_down)
        self.talk_btn.released.connect(self.talk_up)
        for a, b in zip((self.entry, self.talk_btn, self.mic, self.send_btn, self.stop_btn), (self.talk_btn, self.mic, self.send_btn, self.stop_btn)):
            QWidget.setTabOrder(a, b)
        QWidget.setTabOrder(self.attach_btn, self.entry)
        return page

    def _style(self):
        r = design.RADIUS
        _pal = self.palette()
        _pal.setColor(QPalette.ColorRole.Window, QColor(design.BG))
        self.setPalette(_pal)
        self.setStyleSheet(design.qss() + design.pages_qss() + design.chat_qss() + f"""
        QFrame#menu {{ background: {design.PANEL}; border-top-left-radius: {r['l']}px; border-bottom-left-radius: {r['l']}px;
            border-right: 1px solid rgba(245,245,245,0.08); }}
        QFrame#side {{ background: transparent; border-top-right-radius: {r['l']}px; border-bottom-right-radius: {r['l']}px; }}
        QWidget#rail {{ background: transparent; border-right: 1px solid rgba(245,245,245,0.08); }}
        QToolButton#railBtn {{ background: {design.RAISED}; border: none; border-radius: 18px; color: {design.TEXT}; font-size: 15px; padding: 0; }}
        QToolButton#railBtn:hover {{ background: #2c2c2c; }}
        QToolButton#railBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QFrame#botTile {{ background: {design.CARD}; border: 1px solid rgba(245,245,245,0.08); border-radius: {r['m']}px; }}
        QLabel#avatar {{ background: {design.CONTROL}; border: 1px solid rgba(245,245,245,0.12); border-radius: 24px;
            color: {design.TEXT}; font-size: 20px; font-weight: 600; }}
        QLabel#presence {{ color: {design.WARN}; font-size: 11px; }}
        QLabel#userAvatar {{ background: {design.CONTROL}; border-radius: 16px; color: {design.TEXT}; font-size: 11px; font-weight: 600; }}
        QLabel#headAvatar {{ background: {design.CARD}; border: 1px solid rgba(245,245,245,0.12); border-radius: 17px;
            color: {design.TEXT}; font-size: 15px; font-weight: 600; }}
        QPushButton#appsBtn {{ background: {design.RAISED}; border: none; border-radius: 16px; color: {design.TEXT}; padding: 0 14px; font-size: 12px; }}
        QPushButton#appsBtn:hover {{ background: #2c2c2c; }}
        QPushButton#appsBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPushButton#modelBtn {{ background: {design.CARD}; border: 1px solid rgba(245,245,245,0.08); border-radius: 16px;
            color: {design.TEXT}; padding: 5px 12px; font-size: 12px; }}
        QPushButton#modelBtn:hover {{ background: #2c2c2c; }}
        QPushButton#modelBtn:focus {{ border: 2px solid {design.ACCENT}; padding: 4px 11px; }}
        QToolButton#headBtn {{ background: transparent; border: none; border-radius: 17px; color: {design.DIM}; font-size: 14px; padding: 0; }}
        QToolButton#headBtn:hover {{ background: {design.RAISED}; color: {design.TEXT}; }}
        QToolButton#headBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QLineEdit#search {{ background: {design.INSET}; border: 1px solid rgba(245,245,245,0.08); border-radius: 18px; padding: 7px 14px; }}
        QLineEdit#search:focus {{ border: 2px solid {design.ACCENT}; padding: 6px 13px; }}
        QLabel#brand {{ font-size: 13px; font-weight: 600; letter-spacing: 2px; color: {design.TEXT}; }}
        QLabel#title {{ font-size: 15px; font-weight: 600; color: {design.TEXT}; }}
        QLabel#dim {{ color: {design.DIM}; font-size: 11px; }}
        QLabel#problem {{ color: {design.ERROR}; font-size: 12px; }}
        QFrame#composer {{ background: {design.CARD}; border: 1px solid {design.COMPOSER_RING}; border-radius: 24px; }}
        QPushButton#composerBtn {{ background: {design.CONTROL}; border: none; border-radius: 17px; color: {design.TEXT}; font-size: 15px; padding: 0; }}
        QPushButton#composerBtn:hover {{ background: #2c2c2c; }}
        QPushButton#composerBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPushButton#composerBtn:checked {{ background: {design.ACCENT}; color: {design.ON_ACCENT}; }}
        QPushButton#talkBtn {{ background: {design.CONTROL}; border: none; border-radius: 19px; color: {design.TEXT}; font-size: 12px; padding: 0 12px; }}
        QPushButton#talkBtn:hover {{ background: #2c2c2c; }}
        QPushButton#talkBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPushButton#sendBtn {{ background: {design.TEXT}; border: none; border-radius: 19px; color: #0e0e0e; font-size: 17px; font-weight: 700; padding: 0; }}
        QPushButton#sendBtn:hover {{ background: #ffffff; }}
        QPushButton#sendBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPushButton#stopBtn {{ background: transparent; border: 1px solid rgba(255,86,103,0.55); border-radius: 19px;
            color: {design.ERROR}; padding: 0 14px; font-size: 12px; font-weight: 600; }}
        QPushButton#stopBtn:hover {{ background: rgba(255,86,103,0.12); }}
        QPushButton#stopBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPlainTextEdit, QTextEdit {{ background: {design.INSET}; border: 1px solid rgba(245,245,245,0.08); border-radius: {r['s']}px; padding: 6px 10px;
            color: {design.TEXT}; selection-background-color: {design.ACCENT}; selection-color: {design.ON_ACCENT}; }}
        QPlainTextEdit:focus, QTextEdit:focus {{ border: 2px solid {design.ACCENT}; padding: 5px 9px; }}
        QPushButton:checked {{ background: {design.ACCENT}; color: {design.ON_ACCENT}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ background-color: {design.BG}; }}
        QScrollArea#menuScroll, QScrollArea#menuScroll > QWidget > QWidget {{ background-color: {design.PANEL}; }}
        QPushButton#botRow {{ background: transparent; border: 1px solid transparent; border-radius: 10px; color: {design.DIM};
            text-align: left; padding: 5px 12px; font-size: 13px; }}
        QPushButton#botRow:hover {{ background: rgba(245,245,245,0.06); color: {design.TEXT}; }}
        QPushButton#botRow:checked {{ background: rgba(245,245,245,0.08); border: 1px solid rgba(245,245,245,0.08); color: {design.TEXT}; }}
        QPushButton#botRow:focus {{ border: 2px solid {design.ACCENT}; }}
        QPushButton#copyBtn {{ background: transparent; border: none; border-radius: 6px; color: {design.DIM}; padding: 3px 8px; font-size: 11px; }}
        QPushButton#copyBtn:hover {{ background: {design.RAISED}; color: {design.TEXT}; }}
        QPushButton#copyBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPushButton#studioBtn {{ background: {design.RAISED}; border: 1px solid rgba(245,245,245,0.08); border-radius: 10px;
            color: {design.TEXT}; text-align: left; padding: 0 12px; font-size: 12px; }}
        QPushButton#studioBtn:hover {{ background: #2c2c2c; }}
        QPushButton#studioBtn:focus {{ border: 2px solid {design.ACCENT}; }}
        QPlainTextEdit#studioPrompt {{ background: {design.INSET}; border: 1px solid rgba(245,245,245,0.08); border-radius: 12px; padding: 8px 10px;
            color: {design.TEXT}; selection-background-color: {design.ACCENT}; selection-color: {design.ON_ACCENT}; }}
        QPlainTextEdit#studioPrompt:focus {{ border: 2px solid {design.ACCENT}; }}
        QToolButton#headBtn:checked {{ background: {design.RAISED}; color: {design.TEXT}; }}
        QFrame#inspector {{ background: {design.PANEL}; border: 1px solid rgba(245,245,245,0.08); border-radius: {r['m']}px; }}
        QFrame#user {{ background: #5a5a5a; border: none; border-radius: 16px; }}
        QFrame#bot {{ background: {design.ROW}; border: 1px solid rgba(245,245,245,0.06); border-radius: 16px; }}
        QTableWidget, QListWidget {{ background: transparent; }}
        """)
        self.badge.setStyleSheet(f"color: {design.ON_ACCENT}; background: {design.ACCENT}; border-radius: 8px; padding: 2px 8px; font-weight: 600; font-size: 10px;")
        self.stop_btn.setStyleSheet(f"QPushButton#stopBtn {{ color: {design.ERROR}; border: 1px solid rgba(255,86,103,0.55); border-radius: 19px; padding: 0 14px; }} "
                                    f"QPushButton#stopBtn:hover {{ background: rgba(255,86,103,0.12); }} QPushButton#stopBtn:focus {{ border: 2px solid {design.ACCENT}; }}")

    def on_look(self):
        self._style()
        self.update()

    def paintEvent(self, ev):
        try:
            p = QPainter(self)
            p.drawPixmap(0, 0, design.glass_surface(self.width(), self.height()))
            p.end()
        except Exception:
            pass  # a paint failure must never take the whole app down

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.size_timer.start(800)
        if self.call_view.isVisible():
            self.call_view.setGeometry(self.rect())

    def start_call(self, scenario):
        """The Call button: an explicit action, so the call may start."""
        call.start("button", scenario)

    def on_call_event(self, text):
        if text == "start":
            self.call_view.open()
        elif text.startswith("end"):
            self.call_view.close_view()
        elif text in ("mute", "unmute"):
            self.call_view.refresh()

    # ---------- the menu ----------
    def menu_width(self):
        return design.GLASS_MENU["narrow" if self.collapsed else "wide"]

    def set_menu(self, narrow):
        self.collapsed = narrow
        self.menu.setFixedWidth(self.menu_width())
        self.menu_side.setVisible(not narrow)
        for item in self.items.values():
            item.set_collapsed(narrow)
        self.brand.setText("J" if narrow else "JARVIS")
        self.brand.setAlignment(Qt.AlignmentFlag.AlignCenter if narrow else Qt.AlignmentFlag.AlignLeft)
        self.search.setVisible(not narrow)
        self.menu_label.setVisible(not narrow)
        if narrow:
            self.results.hide()
        self.fold.setText("»" if narrow else "≡")
        self.fold.setToolTip("Expand the menu" if narrow else "Collapse the menu")
        self.fold.setAccessibleName("Expand the menu" if narrow else "Collapse the menu")

    def toggle_menu(self):
        self.set_menu(not self.collapsed)

    def show_gated(self):
        for title, flag in GATED.items():
            self.items[title].setVisible(config.flag(flag, False))

    def mark(self, title):
        self.where = title
        for t, item in self.items.items():
            item.set_active(t == title)
        self.inbox_btn.setChecked(title == "Activity")
        self.title.setText(title)

    def step_menu(self, item, delta):
        shown = [i for i in self.order if not i.isHidden()]
        if item in shown:
            shown[(shown.index(item) + delta) % len(shown)].setFocus(Qt.FocusReason.TabFocusReason)

    def focus_search(self):
        if self.collapsed:
            self.set_menu(False)
        self.search.setFocus()
        self.search.selectAll()

    def select(self, title, section=None):
        """Show a menu item: Home and Chat here, Models and Settings in the settings screen, every other item as its own page (built on first use)."""
        self.mark(title)
        if title in OWN:
            self.strip.setVisible(title == "Home")
            self.stack.setCurrentWidget(self.chat)
            self.entry.setFocus()
            self.update_strip()
            return
        if title in SETTINGS_ITEMS:
            page = self.settings_hub()
            page.show_section(section or SETTINGS_ITEMS[title])
        else:
            if title not in self.pages:
                self.pages[title] = build_page(title, self.ctx)
                self.stack.addWidget(self.pages[title])
            page = self.pages[title]
        self.stack.setCurrentWidget(page)
        self.refresh_page()

    def settings_hub(self):
        if self.hub is None:
            from .settings_hub import SettingsHub
            self.hub = SettingsHub(self.ctx)
            self.stack.addWidget(self.hub)
        return self.hub

    def refresh_page(self):
        """The visible page, every couple of seconds while the window shows. Nothing runs while it is hidden."""
        self.confirm.refresh() if self.isVisible() else None
        page = self.stack.currentWidget()
        if not self.isVisible() or page is self.chat:
            return
        try:
            page.refresh()
        except Exception as e:
            events.emit("sys", f"error: page refresh failed ({type(e).__name__})")

    # ---------- search ----------
    def on_search(self, text):
        q = text.strip().lower()
        for w in (self.inbox_btn, self.bots_label, self.bots_box, self.tasks_head, self.tasks_list):
            w.setVisible(not q)
        for title, item in self.items.items():
            gated = title in GATED and not config.flag(GATED[title], False)
            item.setVisible(not gated and (not q or q in title.lower()))
        self.menu_label.setVisible(not self.collapsed and (not q or any(not i.isHidden() for i in self.order[:len(MENU)])))
        self.found = features.search(q, 6) if q else []
        self.results.clear()
        for f in self.found:
            row = QListWidgetItem(f.title if f.available else f"{f.title}   ({f.why or 'not available'})")
            if not f.available:
                row.setFlags(Qt.ItemFlag.NoItemFlags)
            self.results.addItem(row)
        self.results.setVisible(bool(self.found))

    def run_first(self):
        """Enter in the search box: the first menu item that matches, else the first available registry entry."""
        q = self.search.text().strip().lower()
        if not q:
            return
        for item in self.order:
            if not item.isHidden() and q in item.title.lower():
                self.search.clear()
                self.select(item.title)
                return
        for f in self.found:
            if f.available:
                self.search.clear()
                self.run_feature(f)
                return

    def run_feature(self, f):
        """Where Enter goes for an entry of the feature registry."""
        if not f.available:
            self.show_problem(f.why or "That is not available yet.")
            return
        kind = f.action[0]
        if kind == "page":
            name = f.action[1]
            if name == "Settings":
                self.select("Settings", f.action[2] if len(f.action) > 2 else None)
            elif name in self.items:
                self.select(name)
        elif kind == "tool":
            self.select("Chat")
            self.entry.setPlainText(f.action[2])
            self.entry.setFocus()
        elif kind == "toggle":
            flag = f.action[1]
            design.set_ui_flag(flag, not (design.low_power() if flag == "low_power" else design.reduced_motion()))
        elif kind == "window":
            self.toggle_full()

    def toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    # ---------- status ----------
    def poll(self, snap=None):
        """The state line and the menu badge. Hidden windows are left alone (see the module note)."""
        if not self.isVisible():
            return
        self._snap = snap or status.current()
        key = status.resolve(self._snap)
        self.set_state(key)
        for orb in (self.hero_orb, self.head_orb):
            orb.set_state(key)
            orb.set_level(self._snap.out_level)
        self.call_view.refresh(self._snap, key)
        self.ticks += 1
        if self.ticks % SLOW_EVERY == 1:
            self.slow_poll()
        w = getattr(self, "working", None)
        t0 = getattr(self, "_work_t0", 0)
        if w is not None and w.isVisible() and t0:
            elapsed = time.time() - t0
            if time.time() - getattr(self, "_work_last", t0) > 25:
                w.hide()
                self._work_t0 = 0
            elif elapsed >= 2:
                w.setText(f"{getattr(self, '_work_text', 'Working…')} ({elapsed:.0f}s)")
        self.timer.setInterval(POLL_LOW_MS if design.low_power() or design.reduced_motion() else POLL_MS)

    def slow_poll(self):
        try:
            self.items["Activity"].set_count(alerts.count())
        except Exception as exc:
            swallowed("ui.glass.slow_poll", exc)
        self.show_gated()
        self.update_strip()
        self.update_inbox()
        self.fill_tasks()
        self.refresh_inspector()

    def update_strip(self):
        if not self.strip.isVisible():
            return
        import psutil
        from ..brain import brain
        names = {"groq": "Groq", "openrouter": "OpenRouter", "ollama": "Ollama"}
        colour = {"ok": design.OK, "idle": design.DIM, "bad": design.ERROR}
        shape = {"ok": "●", "idle": "○", "bad": "✕"}
        parts = []
        for key, name in names.items():
            level, text = brain.provider_state(key)
            parts.append(f'<span style="color:{colour[level]}">{shape[level]}</span> {name}')
        free = psutil.virtual_memory().available / 2 ** 30
        self.strip.setText("  ".join(parts) + f"   ·   {config.brain_mode().replace('_', ' ')}   ·   reply {lang.label()}   ·   {free:.1f} GB free")

    def set_state(self, key):
        shape, short, long = status.STATES[key]
        colour = {"idle": design.DIM, "waiting": design.OK, "listening": design.ACCENT, "thinking": design.WARN, "speaking": design.ACCENT,
                  "muted": design.DIM, "error": design.ERROR, "offline": design.WARN}[key]
        self.state_key = key
        self.dot.setText(shape)
        self.dot.setStyleSheet(f"color: {colour}; font-size: 16px;")
        self.status.setText(long)
        self.presence.setStyleSheet(f"color: {colour}; font-size: 11px;")
        self.model_btn.setText(f"✦ {self._bot_label()} ▾" if self.bot_engine else
                               f"✦ {self.MODE_LABELS.get(config.brain_mode(), 'Jarvis')} ▾")
        self.mic.blockSignals(True)
        self.mic.setChecked(key != "idle")
        self.mic.blockSignals(False)
        self.mic.setToolTip("Microphone on. Click to turn off." if key != "idle" else "Microphone off. Click to turn on.")

    def toggle_mic(self):
        state.update(paused=self.state_key != "idle")
        self.poll()

    def talk_down(self):
        from ..voice import ptt
        state.update(talk_request=time.time(), paused=False)
        ptt.press()

    def talk_up(self):
        from ..voice import ptt
        ptt.release()

    def stop_all(self):
        from ..actions import web_agent
        state.update(stop_at=time.time())
        mpvctl.stop()
        web_agent.abort()

    # ---------- sending, files and the @ picker ----------
    def sender_run(self, text):
        self.sender(text)

    def send(self):
        text = features.expand_mode(self.entry.toPlainText().strip())
        self.entry.clear()
        path, self.pending_file = self.pending_file, None
        self.chip.hide()
        if path:
            self.ask_file(path, text)
        elif text.strip():
            events.via[0] = "typed"
            if self.bot_engine and not LOCAL_TOOL_RE.search(text):
                # Creation/tool tasks (3D model, image, website, screen, tab...) go to Jarvis's own tools,
                # which actually finish them, even with an engine bot selected for chat.
                threading.Thread(target=self._run_bot, args=(self.bot_engine, text), daemon=True).start()
            else:
                self.sender(text)

    def attach_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Attach a file")
        if not path:
            return
        if not Path(path).exists() or not attach.supported(path):
            self.chip.setText("I can read PDF, text and image files.")
            self.chip.show()
            return
        self.select("Chat")
        self.pending_file = path
        self.chip.setText("File: " + path.rsplit("/", 1)[-1] + "  (type a question and press Send)")
        self.chip.show()
        self.entry.setFocus()

    def ask_file(self, path, question):
        name = path.rsplit("/", 1)[-1]
        events.via[0] = "typed"
        events.emit("you", f"[{name}] {question or 'Summarise this file.'}")

        def go():
            from ..voice import voice
            try:
                voice.say(attach.ask(path, question))
            except Exception as e:
                voice.say(str(e) if str(e) else "I could not read that file.")
        threading.Thread(target=go, daemon=True).start()

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for url in ev.mimeData().urls():
            path = url.toLocalFile()
            if path and attach.supported(path):
                self.select("Chat")
                self.pending_file = path
                self.chip.setText("File: " + path.rsplit("/", 1)[-1] + "  (type a question and press Send)")
                self.chip.show()
                self.entry.setFocus()
                return
        self.chip.setText("I can read PDF, text and image files.")
        self.chip.show()

    def update_picker(self):
        self.modes = modes_for(self.entry.toPlainText())
        self.picker.clear()
        for mode in self.modes:
            item = QListWidgetItem(mode_label(mode))
            if not mode[3]:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.picker.addItem(item)
        rows = len(self.modes)
        self.entry.picker_open = rows > 0
        self.picker.setVisible(rows > 0)
        if rows:
            self.picker.setFixedHeight(min(rows, 4) * 34 + 6)
            self.picker.setCurrentRow(first_available(self.modes))

    def move_pick(self, delta):
        self.picker.setCurrentRow(step_mode(self.modes, self.picker.currentRow(), delta))

    def choose(self, item=None):
        row = self.picker.row(item) if isinstance(item, QListWidgetItem) else self.picker.currentRow()
        text = mode_text(self.modes, row)
        if not text:
            return
        self.entry.setPlainText(text)
        cursor = self.entry.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.entry.setTextCursor(cursor)
        self.entry.setFocus()

    # ---------- the conversation: a log first, widgets only while the window shows ----------
    def load_thread(self):
        """Replace the log with the saved conversation (at start, and when a chat is switched, started or deleted)."""
        try:
            msgs = threads.current()["messages"][-LOG_LIMIT:]
        except Exception:
            msgs = []
        self.log = [["you" if m["role"] == "user" else "jarvis", privacy.show(m["text"]) + (f"  (\u00d7{m['count']})" if int(m.get("count", 1)) > 1 else "")]
                    for m in msgs if m.get("role") in ("user", "assistant")]
        self.current = None
        self.dirty = True
        self.rebuild = True  # a switched thread must not reuse the previous chat's speaker frames
        self.render()

    def render(self):
        """Bring the widgets up to date with the log. Does nothing while the window is hidden; showEvent calls it."""
        if not self.isVisible():
            return
        for i, (r, _t) in enumerate(self.log):
            if i < len(self.labels) and getattr(self.labels[i], "jarvis_role", r) != r:
                for lab in self.labels:
                    lab.parentWidget().setParent(None)
                del self.labels[:]
                self.rebuild = True
                break
        keep = 0 if self.rebuild else len(self.log)
        self.rebuild = False
        for label in self.labels[keep:]:
            label.parentWidget().setParent(None)
        del self.labels[keep:]
        for i, (role, text) in enumerate(self.log):
            if i >= len(self.labels):
                self.labels.append(self.new_label(role))
            if getattr(self.labels[i], "source", None) != text:
                self.labels[i].source = text
                self.show_message(self.labels[i], role, text)
                if role == "jarvis" and i == self.current:
                    announce(self.labels[i], text)
        self.hello.setVisible(not self.log)
        QTimer.singleShot(0, self.to_end)
        if self.dirty:
            self.fill_list()
        self.dirty = False

    def new_label(self, role):
        frame = QFrame()
        frame.setObjectName("user" if role == "you" else "bot")
        lay = QVBoxLayout(frame)
        compact = design.settings()["chat"]["density"] == "compact"
        if role == "you":
            lay.setContentsMargins(14, 8 if compact else 10, 14, 8 if compact else 10)
        else:
            lay.setContentsMargins(18, 10 if compact else 14, 18, 10 if compact else 14)
        lay.setSpacing(8)
        label = QLabel()
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        if role == "you":
            label.setMaximumWidth(532)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setAccessibleName("You said" if role == "you" else "Jarvis said")
        label.jarvis_role = role
        label.full_text = ""
        label.expanded = False
        lay.addWidget(label)
        bar = QWidget()
        QHBoxLayout(bar).setContentsMargins(0, 0, 0, 0)
        bar.hide()
        lay.addWidget(bar)
        frame.copybar = bar
        if role == "you":
            frame.setMaximumWidth(560)
            self.flow.insertWidget(self.flow.count() - 1, frame, 0, Qt.AlignmentFlag.AlignRight)
        else:
            self.flow.insertWidget(self.flow.count() - 1, frame)
        return label

    def _toggle_expanded(self, label, role):
        label.expanded = not getattr(label, "expanded", False)
        self.show_message(label, role, label.full_text)

    def show_message(self, label, role, text):
        """Plain text as plain text; a reply with a code block or a list as a safe rich view with one Copy button for each code block.
        Every message gets a Copy button for its full text. Long messages collapse to a preview with Show more/less, and your
        bubbles are sized to their text (capped) so wrapping actually happens instead of clipping."""
        bar = label.parentWidget().copybar
        row = bar.layout()
        while row.count():
            item = row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        label.full_text = text
        collapsed = len(text) > LONG_MESSAGE and not getattr(label, "expanded", False)
        shown_text = text[:LONG_MESSAGE].rstrip() + "…" if collapsed else text
        blocks = markdown.codes(text) if role == "jarvis" and markdown.has_markdown(text) else []
        if role == "jarvis" and markdown.has_markdown(text):
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(markdown.to_html(shown_text))
        else:
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(shown_text)
        if role == "you":
            f = QFont(label.font())
            f.setFamilies(design.FONT_FAMILIES)
            f.setPixelSize(max(1, round(design.settings()["chat"]["size"] * 96 / 72)))
            fm = QFontMetrics(f)
            tw = max((fm.horizontalAdvance(ln) for ln in shown_text.split("\n")), default=0)
            content_w = min(532, max(60, tw))
            label.setFixedWidth(content_w)
            label.setFixedHeight(max(20, label.heightForWidth(content_w) + 4))
            label.parentWidget().setFixedWidth(content_w + 28)
        copy_btn = QPushButton("Copy")
        copy_btn.setObjectName("copyBtn")
        copy_btn.setAccessibleName("Copy message")
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(lambda _=False, b=copy_btn, c=text: self.copy_code(b, c))
        row.addWidget(copy_btn)
        if len(text) > LONG_MESSAGE:
            exp = QPushButton("Show less" if getattr(label, "expanded", False) else "Show more")
            exp.setObjectName("copyBtn")
            exp.setAccessibleName(exp.text())
            exp.setCursor(Qt.CursorShape.PointingHandCursor)
            exp.clicked.connect(lambda _=False, lb=label, r=role: self._toggle_expanded(lb, r))
            row.addWidget(exp)
        for n, code in enumerate(blocks, 1):
            button = QPushButton("Copy code" if len(blocks) == 1 else f"Copy code {n}")
            button.setAccessibleName(button.text())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, b=button, c=code: self.copy_code(b, c))
            row.addWidget(button)
        frame = label.parentWidget()
        label.updateGeometry()
        frame.updateGeometry()
        shown = getattr(frame, "_shown_images", None)
        if shown is None:
            shown = set()
            frame._shown_images = shown
        for hit in re.findall(r"(/[^\s\"\'()\[\]]+\.(?:png|jpe?g|gif|webp|mp4))", text):
            cand = hit
            if cand.endswith(".mp4"):
                gif = cand[:-4] + ".gif"
                if not Path(gif).exists():
                    continue
                cand = gif
            if cand in shown or not Path(cand).exists():
                continue
            shown.add(cand)
            dl = QPushButton("Download")
            dl.setObjectName("copyBtn")
            dl.setAccessibleName("Download image to Desktop")
            dl.setCursor(Qt.CursorShape.PointingHandCursor)
            dl.clicked.connect(lambda _=False, s=hit: self._download_file(s))
            row.addWidget(dl)
            pic = QLabel()
            pic.setAccessibleName("Image from Jarvis")
            if cand.endswith(".gif"):
                movie = QMovie(cand)
                if movie.currentPixmap().isNull():
                    continue
                movie.setScaledSize(movie.currentPixmap().size().scaled(420, 420, Qt.AspectRatioMode.KeepAspectRatio))
                pic.setMovie(movie)
                movie.start()
            else:
                pix = QPixmap(cand)
                if pix.isNull():
                    continue
                pic.setPixmap(pix.scaled(420, 420, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            lay = frame.layout()
            lay.insertWidget(max(1, lay.count() - 1), pic)
        row.addStretch(1)
        bar.setVisible(True)

    def _download_file(self, src):
        """Save a chat preview (image/video) to a place the user picks, defaulting to the Desktop.
        Nothing is kept in the user's files until they press Download."""
        dest, _ = QFileDialog.getSaveFileName(self, "Save to Desktop", str(Path.home() / "Desktop" / Path(src).name))
        if not dest:
            return
        try:
            shutil.copy2(src, dest)
        except OSError as e:
            self.chip.setText(f"Could not save: {e}")
            self.chip.show()
            return
        self.chip.setText("Saved to " + dest)
        self.chip.show()

    def copy_code(self, button, code):
        label = button.text()
        if copy_text(code):
            button.setText("Copied")
            QTimer.singleShot(1500, lambda: button.setText(label) if button.parent() is not None else None)

    def fill_list(self):
        self.convs.clear()
        cur = threads.current()["id"]
        for r in threads.listing()[:60]:
            item = QListWidgetItem(f"{r['title']}  ({r['count']})")
            item.setData(Qt.ItemDataRole.UserRole, r["id"])
            item.setToolTip(f"{r['title']} · {r.get('updated', '')} · {r['count']} messages")
            self.convs.addItem(item)
            if r["id"] == cur:
                self.convs.setCurrentItem(item)
        self.fill_tasks()

    def to_end(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def on_event(self, kind, text):
        if kind == "caption":
            (self.call_view.caption if self.call_view.isVisible() else self.caption).feed(text)
            return
        if kind == "call":
            self.on_call_event(text)
            return
        changed = self.rs.feed(kind, text)
        if kind == "you":
            self.log.append(["you", privacy.show(text)])
            self.current = None
            self.problem.setVisible(False) if self.isVisible() else None
            self.badge.setVisible(False) if self.isVisible() else None
        elif changed:
            shown = privacy.show(self.rs.reply)
            if self.current is None and self.log and self.log[-1][0] == "jarvis" and COUNT_SUFFIX.sub("", self.log[-1][1]) == shown:
                self.current = len(self.log) - 1      # the saved thread already put this reply in the log; do not add it a second time
            else:
                if self.current is None:
                    self.log.append(["jarvis", ""])
                    self.current = len(self.log) - 1
                self.log[self.current][1] = shown
        if len(self.log) > LOG_LIMIT:
            del self.log[:-LOG_LIMIT]
            self.rebuild = True
        if self.current is not None and self.current >= len(self.log):
            self.current = len(self.log) - 1
        if not self.isVisible():
            return
        if kind == "tier":
            self.badge.setVisible(self.current is not None and text == "advanced")
        elif changed:
            self.badge.setVisible(self.rs.tier == "advanced")
        elif kind == "sys" and self.rs.problem and text == self.rs.problem:
            self.show_problem(text)
        self._work_update(kind, text)
        self.render()

    def _work_update(self, kind, text):
        """The live 'what Jarvis is doing' line above the input, like Gemini/Claude show their steps."""
        w = getattr(self, "working", None)
        if w is None:
            return
        if kind == "you":
            self._work_t0 = time.time()
            self._work_text = "Working…"
        elif kind == "jarvis":
            w.hide()
            self._work_t0 = 0
            return
        elif kind in ("tool", "route"):
            self._work_text = f"Working: {text}"
        elif kind == "sys" and not (self.rs.problem and text == self.rs.problem) \
                and not any(w in str(text).lower() for w in ("local model turn", "first audio", "first word")):
            self._work_text = "Working: " + " ".join(str(text).split())[:110]
        else:
            return
        self._work_last = time.time()
        w.setText(getattr(self, "_work_text", "Working…"))
        w.setVisible(True)

    def show_problem(self, text):
        self.problem.setText(text)
        self.problem.show()
        announce(self.problem, text)

    # ---------- showing, closing and quitting ----------
    def showEvent(self, ev):
        super().showEvent(ev)
        self._shown_once = True
        self.dirty = True
        self.render()
        self.poll()
        self.slow_poll()
        self.refresh_page()

    def present(self):
        self.show()
        self.entry.setFocus()

    def bring_up(self):
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()
        if self.pill is not None:
            self.pill.hide()
        self._place_niri()

    def _place_niri(self):
        """Niri composites windows: float the main window and centre it at the size the user set."""
        if not platform.niri_ok():
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        w, h = self._desired
        x = geo.x() + max(0, (geo.width() - w) // 2)
        y = geo.y() + max(0, (geo.height() - h) // 2)

        def place(attempt=0):
            if platform.niri_place_widget(self, x, y, w, h, title="JARVIS Main"):
                return
            if attempt < 25:
                QTimer.singleShot(100, lambda: place(attempt + 1))

        QTimer.singleShot(150, lambda: place(0))

    def closeEvent(self, ev):
        """Close goes back to the pill when there is one; as the main window (no pill), close quits Jarvis."""
        call.end("window closed")
        if self.quitting:
            ev.accept()
            return
        if self.pill is not None:
            ev.ignore()
            self.hide()
            self.pill.return_here()
        else:
            self.quit_all()
            ev.accept()

    def quit_all(self, exit_process=True):
        if self.pill is not None:
            self.pill.quit_all(exit_process=exit_process)
            return
        self.quitting = True
        for hooks, fn in ((events.listeners, self.listener), (threads.changed, self.thread_listener), (design.listeners, self.on_look)):
            if fn in hooks:
                hooks.remove(fn)
        self.close()
        if exit_process:
            QApplication.instance().quit()
