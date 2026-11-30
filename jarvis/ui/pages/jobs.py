"""Jobs: the application tracker, filtered by status. Nothing is applied for or sent for you. Shown when JOBS=on."""
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QTableWidget, QTableWidgetItem

from .common import Page, Panel, cap, title, value_label

COLUMNS = ("Company", "Role", "Resume", "Status", "Applied", "Follow up", "Location")


class Jobs(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Jobs"))
        top = QHBoxLayout()
        top.addWidget(cap("Status"))
        self.filter = QComboBox()
        self.filter.setAccessibleName("Status filter")
        self.filter.addItems(["all", "saved", "applied", "interview", "offer", "rejected"])
        self.filter.currentTextChanged.connect(lambda _: self.refresh())
        self.summary = value_label("")
        top.addWidget(self.filter)
        top.addWidget(self.summary, 1)
        self.root.addLayout(top)
        tp = Panel("Jobs")
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setAccessibleName("Jobs")
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        tp.box.addWidget(self.table, 1)
        self.root.addWidget(tp, 1)
        self.root.addWidget(value_label('Say "add job Acme as data analyst", "update Acme to interview", "analyse this job", "what needs a follow-up". '
                                        "Nothing is applied for or sent for you."))

    def refresh(self):
        from ...jobs import tracker
        jobs = tracker.load()
        by_status, by_resume = tracker.counts(jobs)
        pick = self.filter.currentText()
        shown = [j for j in jobs if pick in ("all", j["status"])]
        self.table.setRowCount(len(shown))
        for row, j in enumerate(sorted(shown, key=lambda j: j.get("id", 0), reverse=True)):
            for col, key in enumerate(("company", "role", "resume", "status", "applied", "follow_up", "location")):
                self.table.setItem(row, col, QTableWidgetItem(str(j.get(key) or "")))
        self.summary.setText("   ".join(f"{s} {n}" for s, n in by_status.items()) + "      resume: " + "  ".join(f"{r} {n}" for r, n in by_resume.items()))
