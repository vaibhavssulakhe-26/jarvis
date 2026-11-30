"""The main window: a frameless, translucent dark panel with a menu column on the left (Home, Chat, Notes, Models, 3D, Settings and two footer items) and
the page on the right. Home and Chat are built here: a scrollable history of the session, the streamed reply, the ADVANCED badge, the exact failure line,
the @ mode picker and the mic. The other items open the matching page of the globe screen (`shell.Shell`, built on first use, same process); a page that
does not exist yet says so. Closing this window returns to the edge pill; the pill quits Jarvis."""
from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizeGrip, QStackedWidget,
                             QToolButton, QVBoxLayout, QWidget)

from .. import features
from ..actions import events
from ..core import state
from . import design, status
from .shared import (STATES, Bridge, Entry, Handle, ReplyState, current, dispatch, first_available, mode_label, mode_text, modes_for, resolve,
                     step_mode)

POLL_MS, POLL_LOW_MS = 500, 1000
ALERT_EVERY = 10
MIN_SIZE = (720, 460)

# (title, glyph); the two groups are the main menu and the footer
MENU = (("Home", "⌂"), ("Chat", "✉"), ("Notes", "✎"), ("Models", "◎"), ("3D", "◇"), ("Settings", "⚙"))
FOOTER = (("Activity", "≋"), ("Stats", "▤"))
# menu item -> (page of the globe screen, Settings section or None); an item that is not here has no page yet
PAGES = {"Notes": ("Notes", None), "Models": ("Settings", "models"), "Settings": ("Settings", None), "Activity": ("Activity", None), "Stats": ("Stats", None)}
OWN = ("Home", "Chat")
COMING = "{} is coming in the next phase."


class MenuItem(QPushButton):
    """One menu row: a glyph and a label, or the glyph alone when the column is narrow. The active row has a thin accent bar on its left edge."""

    def __init__(self, title, glyph, nav):
        super().__init__()
        self.title, self.glyph, self.nav = title, glyph, nav
        self.active = False
        self.count = 0
        self.setObjectName("menuitem")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.set_collapsed(False)

    def set_collapsed(self, narrow):
        self.setText(self.glyph if narrow else f"{self.glyph}    {self.title}")
        self.setToolTip(self.title if narrow else "")
        align = "center" if narrow else "left"
        self.setStyleSheet(f"QPushButton#menuitem {{ text-align: {align}; padding: 10px {4 if narrow else 16}px; border: 1px solid transparent; "
                           f"background: transparent; font-size: 14px; }} QPushButton#menuitem:hover {{ background: rgba(255,255,255,0.08); }} "
                           f"QPushButton#menuitem:focus {{ border: 2px solid {design.ACCENT}; padding: 9px {3 if narrow else 15}px; }}")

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
            box = QRectF(self.width() - w - (6 if self.text() != self.glyph else 2), 6 if self.text() == self.glyph else (self.height() - 20) / 2, w, 20)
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


class Glass(QWidget):
    def __init__(self, pill=None, listen=True):
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("JARVIS")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(*MIN_SIZE)
        self.resize(*design.GLASS_SIZE)
        self.pill = pill
        self.shell = None
        self.quitting = False
        self.collapsed = False
        self.where = "Home"
        self.sender = dispatch
        self.rs = ReplyState()
        self.state_key = ""
        self.modes = []
        self.found = []
        self.current = None
        self.messages = []
        self.ticks = 0
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self._build()
        self._style()
        for keys, fn in (("Ctrl+K", self.focus_search), ("Ctrl+B", self.toggle_menu), ("Ctrl+Q", self.quit_all)):
            QShortcut(QKeySequence(keys), self).activated.connect(fn)
        self.listener = lambda kind, text: self.bridge.event.emit(kind, text)
        if listen:
            events.listeners.append(self.listener)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        self.poll()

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
        self.fold.setAccessibleName("Collapse the menu")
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
        for title, glyph in MENU:
            self._add_item(col, title, glyph)
        col.addStretch(1)
        self.rule = QFrame()
        self.rule.setFrameShape(QFrame.Shape.HLine)
        self.rule.setStyleSheet("color: rgba(255,255,255,0.14);")
        col.addWidget(self.rule)
        for title, glyph in FOOTER:
            self._add_item(col, title, glyph)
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

        self.stack = QStackedWidget()
        self.chat = self._chat_page()
        self.soon = QLabel()
        self.soon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.soon.setObjectName("dim")
        self.stack.addWidget(self.chat)
        self.stack.addWidget(self.soon)
        side_col.addWidget(self.stack, 1)
        grip = QHBoxLayout()
        grip.addStretch(1)
        grip.addWidget(QSizeGrip(self))
        side_col.addLayout(grip)

        root.addWidget(self.menu)
        root.addWidget(side, 1)
        self.set_menu(False)
        self.mark("Home")

    def _add_item(self, col, title, glyph):
        item = MenuItem(title, glyph, self.step_menu)
        item.clicked.connect(lambda _=False, t=title: self.select(t))
        self.items[title] = item
        col.addWidget(item)

    def _chat_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(design.SPACE["s"])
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
        lay.addWidget(self.scroll, 1)

        line = QHBoxLayout()
        self.dot = QLabel()
        self.status = QLabel()
        self.status.setAccessibleName("Status")
        self.badge = QLabel("ADVANCED")
        self.badge.hide()
        line.addWidget(self.dot)
        line.addWidget(self.status, 1)
        line.addWidget(self.badge)
        lay.addLayout(line)
        self.problem = QLabel()
        self.problem.setObjectName("problem")
        self.problem.setWordWrap(True)
        self.problem.hide()
        lay.addWidget(self.problem)

        self.picker = QListWidget()
        self.picker.setAccessibleName("Modes")
        self.picker.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.picker.hide()
        lay.addWidget(self.picker)
        row = QHBoxLayout()
        self.entry = Entry()
        self.mic = QPushButton("Mic")
        self.mic.setCheckable(True)
        self.mic.setAccessibleName("Microphone")
        self.send_btn = QPushButton("Send")
        row.addWidget(self.entry, 1)
        row.addWidget(self.mic)
        row.addWidget(self.send_btn)
        lay.addLayout(row)

        self.entry.submitted.connect(self.send)
        self.entry.escaped.connect(self.entry.clear)
        self.entry.step.connect(self.move_pick)
        self.entry.picked.connect(self.choose)
        self.entry.textChanged.connect(self.update_picker)
        self.picker.itemClicked.connect(lambda item: self.choose(item))
        self.send_btn.clicked.connect(self.send)
        self.mic.clicked.connect(self.toggle_mic)
        QWidget.setTabOrder(self.entry, self.mic)
        QWidget.setTabOrder(self.mic, self.send_btn)
        return page

    def _style(self):
        r = design.RADIUS
        self.setStyleSheet(design.qss() + f"""
        QFrame#menu {{ background: rgba(0,0,0,0.22); border-top-left-radius: {r['l']}px; border-bottom-left-radius: {r['l']}px; }}
        QLabel#brand {{ font-size: 15px; font-weight: 600; letter-spacing: 3px; color: {design.TEXT}; }}
        QLabel#title {{ font-size: 15px; color: {design.TEXT}; }}
        QLabel#dim {{ color: {design.DIM}; }}
        QLabel#problem {{ color: {design.ERROR}; }}
        QToolButton {{ background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12); border-radius: 16px; color: {design.TEXT}; }}
        QToolButton:hover {{ background: rgba(255,255,255,0.14); }}
        QToolButton:focus {{ border: 2px solid {design.ACCENT}; }}
        QPlainTextEdit {{ background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.14); border-radius: {r['s']}px; padding: 6px 10px;
            color: {design.TEXT}; selection-background-color: {design.ACCENT}; selection-color: {design.ON_ACCENT}; }}
        QPlainTextEdit:focus {{ border: 2px solid {design.ACCENT}; padding: 5px 9px; }}
        QPushButton:checked {{ background: {design.ACCENT}; color: {design.ON_ACCENT}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
        QFrame#user {{ background: rgba(140,157,255,0.18); border-radius: {r['m']}px; }}
        QFrame#bot {{ background: rgba(255,255,255,0.06); border-radius: {r['m']}px; }}
        """)
        self.badge.setStyleSheet(f"color: {design.ON_ACCENT}; background: {design.ACCENT}; border-radius: {r['s']}px; padding: 1px 8px; font-weight: 600;")

    def paintEvent(self, ev):
        p = QPainter(self)
        p.drawPixmap(0, 0, design.glass_surface(self.width(), self.height()))
        p.end()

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
        self.fold.setVisible(True)

    def toggle_menu(self):
        self.set_menu(not self.collapsed)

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

    def select(self, title):
        """Show a menu item: Home and Chat here, a globe page in the shell, and a one-line note for a page that is not built yet."""
        self.mark(title)
        if title in OWN:
            self.stack.setCurrentWidget(self.chat)
            self.entry.setFocus()
        elif title in PAGES:
            page, section = PAGES[title]
            self.open_in_shell(page, section)
        else:
            self.soon.setText(COMING.format(title))
            self.stack.setCurrentWidget(self.soon)

    # ---------- search ----------
    def on_search(self, text):
        q = text.strip().lower()
        for title, item in self.items.items():
            item.setVisible(not q or q in title.lower())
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
        if not f.available:
            self.show_problem(f.why or "That is not available yet.")
            return
        kind = f.action[0]
        if kind == "globe":
            self.select("Home")
        elif kind == "page":
            name = f.action[1]
            if name in OWN:
                self.select(name)
            else:
                self.open_in_shell(name, f.action[2] if len(f.action) > 2 else None)
        elif kind == "tool":
            self.select("Chat")
            self.entry.setPlainText(f.action[2])
            self.entry.setFocus()
        else:
            self._shell().run_feature(f)

    # ---------- the globe screen ----------
    def _shell(self):
        if self.shell is None:
            from .shell import Shell
            self.shell = Shell()
            self.shell.on_leave = self.return_here
        return self.shell

    def open_in_shell(self, page, section=None):
        shell = self._shell()
        self.hide()
        shell.open_page(page)
        if section:
            shell.hub.show_section(section)
        shell.bring_up()

    def return_here(self):
        self.bring_up()

    # ---------- status ----------
    def poll(self, snap=None):
        self.set_state(resolve(snap or current()))
        self.ticks += 1
        if self.ticks % ALERT_EVERY == 1:
            try:
                from .. import alerts
                self.items["Home"].count = alerts.count()
                self.items["Home"].update()
            except Exception:
                pass
        self.timer.setInterval(POLL_LOW_MS if design.low_power() or design.reduced_motion() else POLL_MS)

    def set_state(self, key):
        shape, label = STATES[key]
        colour = {"idle": design.DIM, "waiting": design.OK, "listening": design.ACCENT, "thinking": design.WARN, "speaking": design.ACCENT, "muted": design.DIM}[key]
        self.state_key = key
        self.dot.setText(shape)
        self.dot.setStyleSheet(f"color: {colour}; font-size: 16px;")
        self.status.setText(label)
        self.mic.blockSignals(True)
        self.mic.setChecked(key != "idle")
        self.mic.blockSignals(False)
        self.mic.setText("Mic on" if key != "idle" else "Mic off")

    def toggle_mic(self):
        state.update(paused=self.state_key != "idle")
        self.poll()

    # ---------- sending and the @ picker ----------
    def send(self):
        text = features.expand_mode(self.entry.toPlainText().strip())
        self.entry.clear()
        if text.strip():
            self.sender(text)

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

    # ---------- the conversation ----------
    def add_message(self, role, text):
        frame = QFrame()
        frame.setObjectName("user" if role == "you" else "bot")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 8, 12, 8)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setAccessibleName("You said" if role == "you" else "Jarvis said")
        lay.addWidget(label)
        self.flow.insertWidget(self.flow.count() - 1, frame)
        self.hello.hide()
        self.messages.append((role, label))
        QTimer.singleShot(0, self.to_end)
        return label

    def to_end(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def on_event(self, kind, text):
        changed = self.rs.feed(kind, text)
        if kind == "you":
            self.add_message("you", text)
            self.current = None
            self.problem.hide()
            self.badge.hide()
        elif changed:
            if self.current is None:
                self.current = self.add_message("jarvis", "")
            self.current.setText(self.rs.reply)
            self.badge.setVisible(self.rs.tier == "advanced")
            QTimer.singleShot(0, self.to_end)
        elif kind == "tier":
            self.badge.setVisible(self.current is not None and text == "advanced")
        elif kind == "sys" and self.rs.problem and text == self.rs.problem:
            self.show_problem(text)

    def show_problem(self, text):
        self.problem.setText(text)
        self.problem.show()

    # ---------- showing, closing and quitting ----------
    def present(self):
        self.show()
        self.entry.setFocus()

    def bring_up(self):
        self.stack.setCurrentWidget(self.chat) if self.where in OWN else None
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
        if self.listener in events.listeners:
            events.listeners.remove(self.listener)
        self.close()


def run(with_core=True):
    from .dashboard import window
    window.run(with_core=with_core, make=Glass)
