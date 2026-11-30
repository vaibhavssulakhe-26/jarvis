"""Activity: how each command was routed and answered, system messages, core facts and today's timeline. No conversation here."""
from datetime import datetime
from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QTextEdit, QVBoxLayout, QWidget

from ... import alerts
from ...brain import brain
from ...core import config
from ...memory import rag
from ...scheduling import pomodoro, reminders
from .. import design, privacy
from .common import Page, Panel, mono, pad, title, value_label

FEED_ROWS = 12


class Activity(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Activity"))
        cols = QHBoxLayout()
        cols.setSpacing(design.SPACE["m"])
        feed = Panel("Routing")
        self.feed = value_label("", rich=True)
        self.feed.setAlignment(Qt.AlignmentFlag.AlignTop)
        feed.box.addWidget(self.feed, 1)
        log = Panel("Activity log")
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(mono(9))
        self.log.setAccessibleName("Activity log")
        log.box.addWidget(self.log, 1)
        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(design.SPACE["m"])
        self.core = value_label("", rich=True)
        self.mem = value_label("", rich=True)
        self.today = value_label("", rich=True)
        self.alerts = value_label("", rich=True)
        for name, w in (("Core", self.core), ("Memory", self.mem), ("Today", self.today), ("Alerts", self.alerts)):
            panel = Panel(name)
            panel.box.addWidget(w)
            side.addWidget(panel)
        side.addStretch(1)
        holder = QWidget()
        holder.setLayout(side)
        cols.addWidget(feed, 3)
        cols.addWidget(log, 4)
        cols.addWidget(holder, 3)
        self.root.addLayout(cols, 1)

    def refresh(self):
        dim, acc = design.DIM, design.ACCENT
        count, stamp = rag.count(), rag.last_indexed()
        self.mem.setText(f"{count} notes and documents indexed<br>" + (
            f'<span style="color:{dim}">last indexed {datetime.fromtimestamp(stamp):%d %b %H:%M}</span>' if stamp else
            f'<span style="color:{dim}">not indexed yet: say "reindex my notes"</span>'))
        from ...voice import voices
        brain_name = "offline (Ollama only)" if config.offline() else "Groq" if config.get("GROQ_API_KEY") else "offline only"
        info = (("BRAIN", brain_name), ("EARS", "Groq Whisper" if config.stt_cloud() else "this laptop"), ("WAKE", config.wake_label().title()),
                ("VOICE", voices.current_name()), ("OFFLINE", brain._ollama_name["name"] or "not checked yet"),
                ("FALLBACK", "Ollama only" if config.offline() else "OpenRouter, then Ollama"))
        self.core.setText("<br>".join(f'<span style="color:{dim}">{pad(k, 10)}</span>{escape(str(v))}' for k, v in info))
        rows = []
        for r in self.ctx.feed[-FEED_ROWS:][::-1]:
            rows.append(f'<span style="color:{dim}">{r["time"]}</span> {escape(privacy.show(r["heard"][:40]))}<br>'
                        f'&nbsp;&nbsp;<span style="color:{acc}">{escape(r["route"] or "...")}</span> <span style="color:{dim}">{escape(r["provider"])}</span> '
                        f'<span style="color:{acc}">{escape(r.get("tier", ""))}</span>')
        self.feed.setText("<br><br>".join(rows) or f'<span style="color:{dim}">Nothing heard yet.<br><br>Every command shows up here with how it was routed '
                                                   f'and which brain answered.</span>')
        self.log.setPlainText(privacy.show("\n".join(self.ctx.activity[-80:])) or "No activity yet.")
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        now = datetime.now()
        todo = sorted((r for r in reminders.pending() if datetime.fromisoformat(r["due"]).date() == now.date()), key=lambda r: r["due"])
        out = [f'<span style="color:{acc}">&#9679;</span> {datetime.fromisoformat(r["due"]):%H:%M} {escape(r["text"][:30])}' for r in todo[:3]]
        out = out or [f'<span style="color:{dim}">&#9675; no reminders today: say "remind me to ... at 7 pm"</span>']
        cur = pomodoro.status()
        out.append(f'<span style="color:{acc}">&#9679;</span> focus {pomodoro.left() / 60:.0f} min left ({cur["kind"]})' if cur else
                   f'<span style="color:{dim}">&#9675; no focus timer: say "start focus 25"</span>')
        from ...actions import study
        nxt = study.next_item()
        out.append(f'<span style="color:{acc}">&#9679;</span> next: {escape(nxt[:34])}' if nxt else
                   f'<span style="color:{dim}">&#9675; no roadmap yet: add data/roadmap.md</span>')
        self.today.setText("<br>".join(out))
        n = alerts.count()
        self.alerts.setText(f"{n} alert{'s' if n != 1 else ''}: say show alerts" if n else f'<span style="color:{dim}">no alerts</span>')
