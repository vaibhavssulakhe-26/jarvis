"""Code: the projects in the workspace, what to build, the build log and the run controls."""
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QPushButton, QTextEdit, QVBoxLayout, QWidget

from ...actions import coder, procs
from .. import design, privacy
from .common import Page, Panel, mono, title


class Code(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Code"))
        cols = QHBoxLayout()
        cols.setSpacing(design.SPACE["m"])
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        proj = Panel("Projects")
        self.list = QListWidget()
        self.list.setAccessibleName("Projects")
        self.list.currentTextChanged.connect(self.pick)
        proj.box.addWidget(self.list, 1)
        build = Panel("Build")
        self.box_in = QLineEdit()
        self.box_in.setPlaceholderText("a flask app that shows the time")
        self.box_in.setAccessibleName("What to build")
        self.box_in.returnPressed.connect(self.build)
        go = QPushButton("Build")
        go.clicked.connect(self.build)
        line = QHBoxLayout()
        line.addWidget(self.box_in, 1)
        line.addWidget(go)
        build.box.addLayout(line)
        left.addWidget(proj, 1)
        left.addWidget(build)
        right = Panel("Build log")
        run = QHBoxLayout()
        for text, fn in (("Run", lambda: ctx.run("run it")), ("Stop", lambda: procs.stop(coder.PROJECT)),
                         ("Fix last error", lambda: ctx.run("fix the last error")), ("Git init", lambda: ctx.run("git init this project"))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, f=fn: f())
            run.addWidget(b)
        right.box.addLayout(run)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(mono(9))
        self.log.setAccessibleName("Build log")
        right.box.addWidget(self.log, 1)
        holder = QWidget()
        holder.setLayout(left)
        cols.addWidget(holder, 2)
        cols.addWidget(right, 3)
        self.root.addLayout(cols, 1)

    def pick(self, name):
        folder = coder.find_project(name)
        if folder:
            meta = coder.load_meta(folder)
            coder.last.update(dir=folder, main=folder / (meta.get("entry") or "main.py"))

    def build(self):
        text = self.box_in.text().strip()
        if text:
            self.box_in.clear()
            self.ctx.run("build me " + text)

    def refresh(self):
        names = sorted(p.name for p in coder.WORKSPACE.iterdir() if p.is_dir() and not p.name.startswith(".")) if coder.WORKSPACE.is_dir() else []
        if names != [self.list.item(i).text() for i in range(self.list.count())]:
            self.list.blockSignals(True)
            self.list.clear()
            self.list.addItems(names)
            self.list.blockSignals(False)
        folder = coder.last.get("dir")
        tail = procs.tail(folder / ".run.log", 12) if folder and (folder / ".run.log").exists() else ""
        text = "\n".join(self.ctx.build[-30:]) + (("\n--- run log ---\n" + tail) if tail else "")
        self.log.setPlainText(privacy.show(text) or "Nothing built yet. Type what to build on the left, for example: a flask app that shows the time.")
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
