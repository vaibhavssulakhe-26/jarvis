"""Study: the 20 minute block for today, quiz scores and streak, the daily check-in and the roadmap. Shown when STUDY=on."""
from PyQt6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QPushButton, QSpinBox, QVBoxLayout, QWidget

from ...actions import notes_quiz, study
from .. import design
from .common import Page, Panel, cap, pad, title, value_label


class Study(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Study"))
        cols = QHBoxLayout()
        cols.setSpacing(design.SPACE["m"])
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        today = Panel("Today, 20 minutes")
        self.today_item = value_label("")
        start = QPushButton("Start")
        start.clicked.connect(lambda: ctx.run("start focus 20"))
        today.box.addWidget(self.today_item)
        today.box.addWidget(start)
        sc = Panel("Quiz scores")
        self.scores = value_label("", rich=True)
        self.streak = value_label("", big=True)
        sc.box.addWidget(self.scores)
        sc.box.addWidget(self.streak)
        for text, cmd in (("Quiz me", "quiz me"), ("Review due questions", "review due questions")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, c=cmd: ctx.run(c))
            sc.box.addWidget(b)
        ci = Panel("Daily check-in")
        form = QGridLayout()
        self.sleep = QLineEdit()
        self.sleep.setPlaceholderText("23:30")
        self.sleep.setAccessibleName("Sleep time")
        self.walk = QCheckBox("went for a walk")
        self.mins = QSpinBox()
        self.mins.setRange(0, 1000)
        self.mins.setSuffix(" min studied")
        self.mins.setAccessibleName("Minutes studied")
        save = QPushButton("Save today")
        save.clicked.connect(self.save)
        form.addWidget(cap("Sleep time"), 0, 0)
        form.addWidget(self.sleep, 0, 1)
        form.addWidget(self.walk, 1, 0, 1, 2)
        form.addWidget(self.mins, 2, 0, 1, 2)
        form.addWidget(save, 3, 0, 1, 2)
        ci.box.addLayout(form)
        self.note = value_label("")
        ci.box.addWidget(self.note)
        for w in (today, sc, ci):
            left.addWidget(w)
        left.addStretch(1)
        road = Panel("Roadmap")
        self.road = QListWidget()
        self.road.setAccessibleName("Roadmap")
        done = QPushButton("Mark selected done")
        done.clicked.connect(self.mark)
        road.box.addWidget(self.road, 1)
        road.box.addWidget(done)
        holder = QWidget()
        holder.setLayout(left)
        cols.addWidget(holder, 2)
        cols.addWidget(road, 3)
        self.root.addLayout(cols, 1)

    def save(self):
        values = {"study_min": self.mins.value(), "walk": self.walk.isChecked()}
        sleep = study.parse_sleep(self.sleep.text()) if self.sleep.text().strip() else None
        if sleep:
            values["sleep"] = sleep
        study.save_checkin(values)
        self.note.setText("saved")

    def mark(self):
        item = self.road.currentItem()
        if item:
            try:
                study.roadmap_done({"item": item.text()[2:]})
            except Exception as e:
                self.note.setText(str(e)[:80])
            self.refresh()

    def refresh(self):
        data = study.load()
        rows = []
        for topic, r in sorted(data["topics"].items()):
            acc = study.accuracy(r)
            colour = design.ERROR if acc < study.WEAK_BELOW else design.OK
            rows.append(f'{pad(topic, 16)}<span style="color:{colour}">{acc * 100:.0f}%</span> of {r["asked"]}')
        weak = study.weak_topics(data)
        cards = data.get("cards", [])
        if cards:
            due = len(notes_quiz.due_cards(data))
            rows.append(f'<br><span style="color:{design.DIM}">notes cards: {len(cards)}, {due} due</span>')
            rows += [f'weak: {name} <span style="color:{design.ERROR}">{share * 100:.0f}%</span> right' for name, share in notes_quiz.weak_topics(data)]
        self.scores.setText("<br>".join(rows) or "no quizzes yet")
        self.streak.setText(f"streak {study.streak(data)} days" + (f"   weak: {', '.join(weak[:2])}" if weak else ""))
        lines, items = study.roadmap_items()
        nxt = study.next_item()
        self.today_item.setText(nxt if nxt else "no open item in data/roadmap.md" if lines is not None else "no data/roadmap.md yet")
        self.road.clear()
        for _, done, text in items:
            self.road.addItem(("x " if done else "o ") + text)
        if lines is None:
            self.road.addItem("no data/roadmap.md yet")
