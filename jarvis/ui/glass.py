"""The main window: a frameless, translucent dark panel with a menu column on the left and the page on the right. Home and Chat are built here (the
conversation, the streamed reply, the ADVANCED badge, the exact failure line, the @ mode picker, files dropped on it, the mic, Talk and STOP); every
other menu item is a page from `ui/pages` or the settings screen, built the first time it is opened. Closing this window returns to the edge pill; the
pill quits Jarvis.

While the window is hidden nothing in it is touched: events only update the model (the conversation log and the records the pages read), and the
widgets are brought up to date when it is shown. Updating a hidden widget makes the accessibility bridge complain about an invalid interface."""
import re
import threading
import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizeGrip, QStackedWidget,
                             QToolButton, QVBoxLayout, QWidget)

from .. import alerts, features
from ..actions import attach, events, mpvctl
from ..core import config, lang, state
from ..memory import threads
from . import design, markdown, privacy, status
from .pages.common import ConfirmBar, Ctx
from .shared import Bridge, Entry, Handle, ReplyState, announce, dispatch, first_available, mode_label, mode_text, modes_for, step_mode
from ..core.errors import swallowed

POLL_MS, POLL_LOW_MS = 500, 1000
PAGE_MS = 2000
SLOW_EVERY = 10
LOG_LIMIT = 60

# (title, glyph); the menu column, then the footer. Study and Jobs show only when their switch is on.
MENU = (("Home", "⌂"), ("Chat", "✉"), ("Notes", "✎"), ("Models", "◎"), ("3D", "◇"), ("Media", "♪"), ("Code", "⌘"), ("Web", "⊕"), ("Study", "✓"), ("Jobs", "☰"),
        ("Settings", "⚙"))
FOOTER = (("Activity", "≋"), ("Stats", "▤"))
GATED = {"Study": "STUDY", "Jobs": "JOBS"}
OWN = ("Home", "Chat")
# menu item -> settings section, for the two items that open the settings screen
SETTINGS_ITEMS = {"Models": "models", "Settings": "general"}


def build_page(title, ctx):
    """The page widget for a menu title (imported on first use, so the window opens fast and a page costs nothing until it is visited)."""
    if title == "3D":
        from .pages.models3d import Models3D
        return Models3D(ctx)
    module, name = {"Notes": ("notes", "Notes"), "Media": ("media", "Media"), "Code": ("code", "Code"), "Web": ("web", "Web"), "Study": ("study", "Study"),
                    "Jobs": ("jobs", "Jobs"), "Activity": ("activity", "Activity"), "Stats": ("stats", "Stats")}[title]
    import importlib
    return getattr(importlib.import_module(f".pages.{module}", __package__), name)(ctx)


class MenuItem(QPushButton):
    """One menu row: a glyph and a label, or the glyph alone when the column is narrow. The active row has a thin accent bar on its left edge; a count (the
    alerts, on Activity) is drawn as a small badge and is also in the tooltip and the accessible name."""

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
        self.setStyleSheet(f"QPushButton#menuitem {{ text-align: {align}; padding: 8px {4 if narrow else 16}px; border: 1px solid transparent; "
                           f"background: transparent; font-size: 14px; }} QPushButton#menuitem:hover {{ background: rgba(255,255,255,0.08); }} "
                           f"QPushButton#menuitem:focus {{ border: 2px solid {design.ACCENT}; padding: 7px {3 if narrow else 15}px; }}")
        self.set_count(self.count)

    def set_active(self, on):
        self.active = on
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.active:
            tint = QColor(design.ACCENT)
            tint.setAlpha(36)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tint)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 1, -2, -1), design.RADIUS["s"], design.RADIUS["s"])
            p.setBrush(QColor(design.ACCENT))
            p.drawRoundedRect(QRectF(0, 8, 3, self.height() - 16), 1.5, 1.5)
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
        self.setWindowTitle("JARVIS")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAcceptDrops(True)
        self.setMinimumSize(design.MIN_WIDTH, design.MIN_HEIGHT)
        self.resize(*design.load_window())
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
        self._build()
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
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.menu = QFrame()
        self.menu.setObjectName("menu")
        col = QVBoxLayout(self.menu)
        col.setContentsMargins(14, 14, 14, 14)
        col.setSpacing(design.SPACE["s"])
        head = QHBoxLayout()
        self.brand = Handle("JARVIS")
        self.brand.setObjectName("brand")
        self.brand.setToolTip("Drag to move")
        self.fold = QToolButton()
        self.fold.setFixedSize(32, 32)
        self.fold.clicked.connect(self.toggle_menu)
        head.addWidget(self.brand, 1)
        head.addWidget(self.fold)
        col.addLayout(head)

        self.search = QLineEdit()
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

        self.menu_label = QLabel("Menu")
        self.menu_label.setObjectName("dim")
        col.addWidget(self.menu_label)
        self.items = {}
        holder = QWidget()
        inner = QVBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(2)
        for title, glyph in MENU:
            self._add_item(inner, title, glyph)
        inner.addStretch(1)
        self.menu_scroll = QScrollArea()
        self.menu_scroll.setWidgetResizable(True)
        self.menu_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.menu_scroll.setWidget(holder)
        self.menu_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        col.addWidget(self.menu_scroll, 1)
        self.rule = QFrame()
        self.rule.setFrameShape(QFrame.Shape.HLine)
        self.rule.setStyleSheet("color: rgba(255,255,255,0.14);")
        col.addWidget(self.rule)
        foot = QVBoxLayout()
        foot.setSpacing(2)
        for title, glyph in FOOTER:
            self._add_item(foot, title, glyph)
        col.addLayout(foot)
        self.order = [self.items[t] for t, _ in MENU + FOOTER]

        side = QFrame()
        side_col = QVBoxLayout(side)
        side_col.setContentsMargins(design.SPACE["m"], 10, design.SPACE["m"], design.SPACE["s"])
        side_col.setSpacing(design.SPACE["s"])
        bar = QHBoxLayout()
        self.title = Handle("Home")
        self.title.setObjectName("title")
        self.title.setToolTip("Drag to move")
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
        bar.addWidget(self.title, 1)
        bar.addWidget(self.minimise)
        bar.addWidget(self.closer)
        side_col.addLayout(bar)

        self.confirm = ConfirmBar(self.ctx)
        side_col.addWidget(self.confirm)
        self.stack = QStackedWidget()
        self.chat = self._chat_page()
        self.stack.addWidget(self.chat)
        side_col.addWidget(self.stack, 1)
        grip = QHBoxLayout()
        grip.addStretch(1)
        grip.addWidget(QSizeGrip(self))
        side_col.addLayout(grip)

        root.addWidget(self.menu)
        root.addWidget(side, 1)
        self.set_menu(False)
        self.mark("Home")
        self.show_gated()

    def _add_item(self, col, title, glyph):
        item = MenuItem(title, glyph, self.step_menu)
        item.clicked.connect(lambda _=False, t=title: self.select(t))
        self.items[title] = item
        col.addWidget(item)

    def _chat_page(self):
        page = QWidget()
        outer = QHBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(design.SPACE["m"])
        self.convs_box = QWidget()
        cbox = QVBoxLayout(self.convs_box)
        cbox.setContentsMargins(0, 0, 0, 0)
        self.convs = QListWidget()
        self.convs.setAccessibleName("Conversations")
        self.convs.itemClicked.connect(lambda item: threads.switch(item.data(Qt.ItemDataRole.UserRole)))
        new, delete = QPushButton("New chat"), QPushButton("Delete")
        new.clicked.connect(threads.new_chat)
        delete.clicked.connect(lambda: threads.delete(threads.current()["id"]))
        cbox.addWidget(new)
        cbox.addWidget(self.convs, 1)
        cbox.addWidget(delete)
        self.convs_box.setFixedWidth(170)
        outer.addWidget(self.convs_box)

        main = QVBoxLayout()
        main.setSpacing(design.SPACE["s"])
        self.strip = QLabel()
        self.strip.setObjectName("dim")
        self.strip.setTextFormat(Qt.TextFormat.RichText)
        self.strip.setAccessibleName("Brains and memory")
        main.addWidget(self.strip)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setAccessibleName("Conversation")
        body = QWidget()
        self.flow = QVBoxLayout(body)
        self.flow.setContentsMargins(0, 0, 8, 0)
        self.flow.setSpacing(design.SPACE["s"])
        self.hello = QLabel(status.greeting() + ". Ask me anything, or type @ for modes.")
        self.hello.setObjectName("dim")
        self.hello.setWordWrap(True)
        self.flow.addWidget(self.hello)
        self.flow.addStretch(1)
        self.scroll.setWidget(body)
        main.addWidget(self.scroll, 1)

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
        main.addWidget(self.picker)
        row = QHBoxLayout()
        self.entry = Entry()
        self.entry.setPlaceholderText("Ask Jarvis, type @ for modes, or drop a PDF, text or image file here")
        self.talk_btn = QPushButton("Talk")
        self.talk_btn.setToolTip("Hold to talk, no wake word needed")
        self.talk_btn.setAccessibleName("Hold to talk")
        self.mic = QPushButton("Mic")
        self.mic.setCheckable(True)
        self.mic.setAccessibleName("Microphone")
        self.send_btn = QPushButton("Send")
        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setToolTip("Stop speech, music and the browser agent (Ctrl+.)")
        self.stop_btn.setAccessibleName("Stop everything")
        for w, s in ((self.entry, 1), (self.talk_btn, 0), (self.mic, 0), (self.send_btn, 0), (self.stop_btn, 0)):
            row.addWidget(w, s)
        main.addLayout(row)
        outer.addLayout(main, 1)

        self.entry.submitted.connect(self.send)
        self.entry.escaped.connect(self.entry.clear)
        self.entry.step.connect(self.move_pick)
        self.entry.picked.connect(self.choose)
        self.entry.textChanged.connect(self.update_picker)
        self.picker.itemClicked.connect(lambda item: self.choose(item))
        self.send_btn.clicked.connect(self.send)
        self.mic.clicked.connect(self.toggle_mic)
        self.stop_btn.clicked.connect(self.stop_all)
        self.talk_btn.pressed.connect(self.talk_down)
        self.talk_btn.released.connect(self.talk_up)
        for a, b in zip((self.entry, self.talk_btn, self.mic, self.send_btn, self.stop_btn), (self.talk_btn, self.mic, self.send_btn, self.stop_btn)):
            QWidget.setTabOrder(a, b)
        return page

    def _style(self):
        r = design.RADIUS
        self.setStyleSheet(design.qss() + design.pages_qss() + design.chat_qss() + f"""
        QFrame#menu {{ background: rgba(0,0,0,0.22); border-top-left-radius: {r['l']}px; border-bottom-left-radius: {r['l']}px; }}
        QLabel#brand {{ font-size: 15px; font-weight: 600; letter-spacing: 3px; color: {design.TEXT}; }}
        QLabel#title {{ font-size: 15px; color: {design.TEXT}; }}
        QLabel#dim {{ color: {design.DIM}; }}
        QLabel#problem {{ color: {design.ERROR}; }}
        QToolButton {{ background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12); border-radius: 16px; color: {design.TEXT}; }}
        QToolButton:hover {{ background: rgba(255,255,255,0.14); }}
        QToolButton:focus {{ border: 2px solid {design.ACCENT}; }}
        QPlainTextEdit, QTextEdit {{ background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.14); border-radius: {r['s']}px; padding: 6px 10px;
            color: {design.TEXT}; selection-background-color: {design.ACCENT}; selection-color: {design.ON_ACCENT}; }}
        QPlainTextEdit:focus, QTextEdit:focus {{ border: 2px solid {design.ACCENT}; padding: 5px 9px; }}
        QPushButton:checked {{ background: {design.ACCENT}; color: {design.ON_ACCENT}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
        QFrame#user {{ background: rgba(140,157,255,0.18); border-radius: {r['m']}px; }}
        QFrame#bot {{ background: rgba(255,255,255,0.06); border-radius: {r['m']}px; }}
        QTableWidget, QListWidget {{ background: rgba(255,255,255,0.03); }}
        """)
        self.badge.setStyleSheet(f"color: {design.ON_ACCENT}; background: {design.ACCENT}; border-radius: {r['s']}px; padding: 1px 8px; font-weight: 600;")
        self.stop_btn.setStyleSheet(f"QPushButton {{ color: {design.ERROR}; border: 1px solid {design.ERROR}; }}")

    def on_look(self):
        self._style()
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.drawPixmap(0, 0, design.glass_surface(self.width(), self.height()))
        p.end()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.size_timer.start(800)

    # ---------- the menu ----------
    def menu_width(self):
        return design.GLASS_MENU["narrow" if self.collapsed else "wide"]

    def set_menu(self, narrow):
        self.collapsed = narrow
        self.menu.setFixedWidth(self.menu_width())
        for item in self.items.values():
            item.set_collapsed(narrow)
        self.brand.setText("J" if narrow else "JARVIS")
        self.brand.setAlignment(Qt.AlignmentFlag.AlignCenter if narrow else Qt.AlignmentFlag.AlignLeft)
        self.search.setVisible(not narrow)
        self.menu_label.setVisible(not narrow)
        if narrow:
            self.results.hide()
        self.fold.setText("»" if narrow else "«")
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
            self.convs_box.setVisible(title == "Chat")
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
        self.set_state(status.resolve(snap or status.current()))
        self.ticks += 1
        if self.ticks % SLOW_EVERY == 1:
            self.slow_poll()
        self.timer.setInterval(POLL_LOW_MS if design.low_power() or design.reduced_motion() else POLL_MS)

    def slow_poll(self):
        try:
            self.items["Activity"].set_count(alerts.count())
        except Exception as exc:
            swallowed("ui.glass.slow_poll", exc)
        self.show_gated()
        self.update_strip()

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
        self.mic.blockSignals(True)
        self.mic.setChecked(key != "idle")
        self.mic.blockSignals(False)
        self.mic.setText("Mic on" if key != "idle" else "Mic off")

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
            self.sender(text)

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
        self.render()

    def render(self):
        """Bring the widgets up to date with the log. Does nothing while the window is hidden; showEvent calls it."""
        if not self.isVisible():
            return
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
        if self.dirty and not self.convs_box.isHidden():
            self.fill_list()
        self.dirty = False

    def new_label(self, role):
        frame = QFrame()
        frame.setObjectName("user" if role == "you" else "bot")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 8, 12, 8)
        label = QLabel()
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setAccessibleName("You said" if role == "you" else "Jarvis said")
        lay.addWidget(label)
        bar = QWidget()
        QHBoxLayout(bar).setContentsMargins(0, 0, 0, 0)
        bar.hide()
        lay.addWidget(bar)
        frame.copybar = bar
        self.flow.insertWidget(self.flow.count() - 1, frame)
        return label

    def show_message(self, label, role, text):
        """Plain text as plain text; a reply with a code block or a list as a safe rich view with one Copy button for each code block."""
        bar = label.parentWidget().copybar
        row = bar.layout()
        while row.count():
            item = row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        blocks = markdown.codes(text) if role == "jarvis" and markdown.has_markdown(text) else []
        if role == "jarvis" and markdown.has_markdown(text):
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(markdown.to_html(text))
        else:
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(text)
        for n, code in enumerate(blocks, 1):
            button = QPushButton("Copy code" if len(blocks) == 1 else f"Copy code {n}")
            button.setAccessibleName(button.text())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, b=button, c=code: self.copy_code(b, c))
            row.addWidget(button)
        row.addStretch(1)
        bar.setVisible(bool(blocks))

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
            self.convs.addItem(item)
            if r["id"] == cur:
                self.convs.setCurrentItem(item)

    def to_end(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def on_event(self, kind, text):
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
        self.render()

    def show_problem(self, text):
        self.problem.setText(text)
        self.problem.show()
        announce(self.problem, text)

    # ---------- showing, closing and quitting ----------
    def showEvent(self, ev):
        super().showEvent(ev)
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

    def closeEvent(self, ev):
        """Close goes back to the pill; only quit_all really closes the window."""
        if self.quitting:
            ev.accept()
            return
        ev.ignore()
        self.hide()
        if self.pill is not None:
            self.pill.return_here()

    def quit_all(self, exit_process=True):
        if self.pill is not None:
            self.pill.quit_all(exit_process=exit_process)
            return
        self.quitting = True
        for hooks, fn in ((events.listeners, self.listener), (threads.changed, self.thread_listener), (design.listeners, self.on_look)):
            if fn in hooks:
                hooks.remove(fn)
        self.close()
