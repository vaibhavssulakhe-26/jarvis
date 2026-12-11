"""Notes: the note graph, search, a viewer, the remembered facts and the quick-note inbox."""
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTextEdit, QVBoxLayout, QWidget

from ...memory import facts, notes as notes_store, rag
from .. import design
from .common import Page, Panel, cap, title
from .graph import MemoryGraph


class Notes(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Notes"))
        self.root.addWidget(cap("Your notes and PDFs in one folder. Search finds words inside them - click a dot or a result to read it. Memory is what Jarvis remembers about you; Forget erases the selected lines. Inbox is quick notes dropped in chat."))
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("search notes and PDFs")
        self.search.setAccessibleName("Search notes")
        self.search.returnPressed.connect(self.do_search)
        self.search.textChanged.connect(lambda q: self.graph.highlight(q))
        reindex = QPushButton("Reindex")
        reindex.clicked.connect(lambda: ctx.run("reindex my notes"))
        self.count = cap("")
        top.addWidget(self.search, 1)
        self.count.setToolTip("Indexed = text Jarvis can search inside. Press Reindex after adding new files to the folder.")
        top.addWidget(self.count)
        top.addWidget(reindex)
        self.root.addLayout(top)
        cols = QHBoxLayout()
        cols.setSpacing(design.SPACE["m"])
        gp = Panel("Memory graph")
        self.graph = MemoryGraph()
        self.graph.opened.connect(self.open_note)
        gp.box.addWidget(self.graph, 1)
        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        self.results = QListWidget()
        self.results.setAccessibleName("Search results")
        self.results.setMaximumHeight(120)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setWordWrap(True)
        hint = QListWidgetItem("Type a search above and press Enter - matching notes appear here. Click one to read it.")
        hint.setFlags(Qt.ItemFlag.NoItemFlags)
        self.results.addItem(hint)
        self.results.itemClicked.connect(self._open_result)
        self.viewer = QTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setAccessibleName("Note text")
        self.viewer.setPlaceholderText("Click a dot in the graph or a search result to read the note here.")
        self.memory = QListWidget()
        self.memory.setAccessibleName("Remembered facts")
        self.memory.setMaximumHeight(130)
        self.memory.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.memory.setWordWrap(True)
        self.memory.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        forget = QPushButton("Forget selected")
        forget.clicked.connect(self.forget_selected)
        self.inbox = QTextEdit()
        self.inbox.setReadOnly(True)
        self.inbox.setMaximumHeight(100)
        self.inbox.setAccessibleName("Inbox")
        for name, widgets, stretch in (("Results", [self.results], 0), ("Note", [self.viewer], 1), ("Memory", [self.memory, forget], 0), ("Inbox · quick notes", [self.inbox], 0)):
            panel = Panel(name)
            for w in widgets:
                panel.box.addWidget(w)
            side.addWidget(panel, stretch)
        holder = QWidget()
        holder.setLayout(side)
        cols.addWidget(gp, 3)
        cols.addWidget(holder, 2)
        self.root.addLayout(cols, 1)
        self._sig = None
        self._mem_sig = None
        self.files, self._texts = {}, {}

    def files_now(self):
        """Every .md, .txt and .pdf in NOTES_DIR and RAG_FOLDERS, keyed by a short display name."""
        found, names = {}, {}
        for path in sorted(rag.scan()):
            p = Path(path)
            if len(found) >= 60:
                break
            key = p.name if p.name not in names else f"{p.parent.name}/{p.name}"
            names[p.name] = p
            found[key] = p
        return found

    def text_of(self, p):
        stamp = p.stat().st_mtime
        hit = self._texts.get(p)
        if hit is None or hit[0] != stamp:
            try:
                hit = (stamp, rag.read_text(p)[:4000])
            except Exception:
                hit = (stamp, "")
            self._texts[p] = hit
        return hit[1]

    def load_graph(self):
        self.files = self.files_now()
        sig = tuple((n, p.stat().st_mtime) for n, p in self.files.items())
        if sig != self._sig:
            self._sig = sig
            self.graph.load([(n, self.text_of(p)) for n, p in self.files.items()])
            self.graph.highlight(self.search.text())
        self.count.setText(f"{rag.count()} indexed · {len(self.files)} on disk · {len(rag.folders())} folder(s)")

    def open_note(self, name):
        p = self.files.get(name)
        if p:
            self.viewer.setPlainText(self.text_of(p)[:6000])

    def _open_result(self, item):
        name = item.text().split(": ", 1)[0].strip()
        if name in self.files:
            self.open_note(name)
            return
        for key in self.files:
            if key == name or key.endswith("/" + name):
                self.open_note(key)
                return

    def do_search(self):
        q = self.search.text().strip()
        self.results.clear()
        for h in rag.search(q, 5) if q else []:
            self.results.addItem(f"{h['name']}: {h['text'][:80]}")
        if not self.results.count():
            self.results.addItem("nothing found")

    def load_memory(self):
        rows = facts.listing()
        sig = tuple(r["id"] for r in rows)
        if sig == self._mem_sig:
            return
        self._mem_sig = sig
        self.memory.clear()
        for r in rows[:100]:
            item = QListWidgetItem(f"{r['date']}  {r['kind']}: {r['text']}")
            item.setData(Qt.ItemDataRole.UserRole, r["id"])
            self.memory.addItem(item)
        if not rows:
            self.memory.addItem("nothing remembered yet")

    def forget_selected(self):
        for item in self.memory.selectedItems():
            fid = item.data(Qt.ItemDataRole.UserRole)
            if fid:
                facts.delete(fid)
        self._mem_sig = None
        self.load_memory()

    def refresh(self):
        self.load_graph()
        self.load_memory()
        inbox = notes_store.NOTES_DIR / "inbox.md"
        self.inbox.setPlainText("\n".join(inbox.read_text(errors="replace", encoding="utf-8").splitlines()[-8:]) if inbox.exists() else "No quick notes yet. Say or type 'note: ...' in chat and it appears here.")
