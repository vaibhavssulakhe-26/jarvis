"""3D: the models Jarvis has designed, their versions and checks, and whether a version has been prepared for the slicer. Printing stays manual: the
page can open the hologram viewer or hand a model to the slicer, and nothing here talks to a printer."""
import time

from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QListWidget, QPushButton, QTextEdit

from ...actions import modeler
from .. import design
from .common import Page, Panel, cap, title, value_label


class Models3D(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("3D models"))
        cols = QHBoxLayout()
        cols.setSpacing(design.SPACE["m"])
        left = Panel("Models")
        self.list = QListWidget()
        self.list.setAccessibleName("Models")
        self.list.currentRowChanged.connect(lambda _: self.show_model())
        left.box.addWidget(self.list, 1)
        self.names = []
        right = Panel("Selected model")
        self.summary = value_label("", big=True)
        self.version = QComboBox()
        self.version.setAccessibleName("Version")
        self.version.currentIndexChanged.connect(lambda _: self.show_version())
        self.checks = QTextEdit()
        self.checks.setReadOnly(True)
        self.checks.setAccessibleName("Checks")
        self.print_status = value_label("")
        buttons = QHBoxLayout()
        self.show_btn = QPushButton("Show on hologram")
        self.show_btn.clicked.connect(self.hologram)
        self.print_btn = QPushButton("Prepare for the slicer")
        self.print_btn.setToolTip("Copies the STL to models/ready and opens the slicer. Starting a print is up to you.")
        self.print_btn.clicked.connect(self.prepare)
        buttons.addWidget(self.show_btn)
        buttons.addWidget(self.print_btn)
        for w in (self.summary, cap("Version"), self.version):
            right.box.addWidget(w)
        right.box.addWidget(self.checks, 1)
        right.box.addWidget(self.print_status)
        right.box.addLayout(buttons)
        cols.addWidget(left, 2)
        cols.addWidget(right, 3)
        self.root.addLayout(cols, 1)
        self.root.addWidget(value_label("Say make a 3D model of a phone stand, make it 5 mm taller, show it, this is good. Jarvis never starts a print."))

    def selected(self):
        row = self.list.currentRow()
        return self.names[row] if 0 <= row < len(self.names) else ""

    def refresh(self):
        names = [d.name for d in modeler.models()]
        if names != self.names:
            keep = self.selected()
            self.names = names
            self.list.blockSignals(True)
            self.list.clear()
            self.list.addItems([n.replace("-", " ") for n in names] or ["no models yet"])
            self.list.blockSignals(False)
            self.list.setCurrentRow(names.index(keep) if keep in names else (0 if names else -1))
            self.show_model()
        self.show_status()

    def show_model(self):
        name = self.selected()
        have = modeler.versions(name) if name else []
        self.version.blockSignals(True)
        self.version.clear()
        for n in have:
            self.version.addItem(f"v{n}", n)
        self.version.setCurrentIndex(len(have) - 1)
        self.version.blockSignals(False)
        for b in (self.show_btn, self.print_btn):
            b.setEnabled(bool(name))
        self.summary.setText(name.replace("-", " ") if name else "no model selected")
        self.show_version()

    def show_version(self):
        name = self.selected()
        n = self.version.currentData()
        text = ""
        if name:
            folder = modeler.MODELS / name
            path = (folder / f"v{n}" / "description.md") if n else (folder / "description.md")
            if not path.is_file():
                path = folder / "description.md"
            text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else "No description yet."
        self.checks.setPlainText(text)
        self.show_status()

    def show_status(self):
        name = self.selected()
        n = self.version.currentData()
        if not name:
            self.print_status.setText("")
            return
        ready = modeler.READY / f"{name}-v{n}.stl" if n else None
        if ready is not None and ready.is_file():
            ago = int((time.time() - ready.stat().st_mtime) / 60)
            self.print_status.setText(f"Prepared for the slicer: models/ready/{ready.name} ({ago} minutes ago). Starting the print is up to you.")
        else:
            self.print_status.setText("Not prepared for the slicer yet.")

    def hologram(self):
        name = self.selected()
        if name:
            modeler.last["slug"] = name
            self.ctx.run("show " + name.replace("-", " "))

    def prepare(self):
        name = self.selected()
        if name:
            modeler.last.update(slug=name, at=time.time())
            self.ctx.run("prepare it for printing")
