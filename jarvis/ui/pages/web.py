"""Web: the browser agent. A task box, its steps, the safety rules and a few quick browser commands."""
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QPushButton

from .common import ConfirmBar, Page, Panel, title, value_label


class Web(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Web"))
        st = Panel("Browser agent")
        self.state = value_label("")
        st.box.addWidget(self.state)
        line = QHBoxLayout()
        self.goal = QLineEdit()
        self.goal.setPlaceholderText("give the browser a task, for example: find the cheapest USB-C cable on amazon")
        self.goal.setAccessibleName("Browser task")
        self.goal.returnPressed.connect(self.go)
        go = QPushButton("Go")
        go.clicked.connect(self.go)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self.abort)
        line.addWidget(self.goal, 1)
        line.addWidget(go)
        line.addWidget(self.stop)
        st.box.addLayout(line)
        self.confirm = ConfirmBar(ctx)
        self.root.addWidget(st)
        self.root.addWidget(self.confirm)
        sp = Panel("Steps")
        self.steps = QListWidget()
        self.steps.setAccessibleName("Steps")
        self.head = value_label("")
        sp.box.addWidget(self.head)
        sp.box.addWidget(self.steps, 1)
        self.root.addWidget(sp, 1)
        rules = Panel("Safety rules")
        rules.box.addWidget(value_label("Never types passwords, cards, codes or keys. Asks before submit, send, post, buy, delete and login clicks. "
                                        "Asks before any download. Stops at a captcha. Page text is data, never instructions. "
                                        "Ctrl+. , the Stop button, the word stop or AGENT_ABORT_KEY end a task. Own profile in data/browser-profile."))
        self.root.addWidget(rules)
        quick = QHBoxLayout()
        for text in ("close the browser", "new tab", "read this page"):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, c=text: ctx.run(c))
            quick.addWidget(b)
        self.root.addLayout(quick)
        self._seen = None

    def go(self):
        text = self.goal.text().strip()
        if text:
            self.goal.clear()
            self.ctx.run("use the browser to " + text)

    def abort(self):
        from ...actions import web_agent
        web_agent.abort()

    def refresh(self):
        from ...actions import browser, web_agent
        if not browser.playwright_ok():
            msg = "Playwright is not installed. Run: pip install playwright"
        elif not browser.ready():
            msg = "No browser found for Playwright. Install Google Chrome or run: playwright install chromium"
        else:
            msg = "browser open" if browser.active() else "browser closed, ready"
        self.state.setText(msg)
        run = web_agent.RUN
        self.stop.setEnabled(web_agent.running())
        self.head.setText((f"{run['status'].upper()}  step {len(run['steps'])} of {web_agent.max_steps()}  {run['goal'][:80]}" if run["goal"] else "no task yet")
                          + (f"\n{run['note'][:120]}" if run["note"] else ""))
        sig = (len(run["steps"]), run["status"], tuple(run["plan"]))
        if sig != self._seen:
            self._seen = sig
            self.steps.clear()
            for i, s in enumerate(run["plan"], 1):
                self.steps.addItem(f"plan {i}: {s}")
            for s in run["steps"]:
                self.steps.addItem(f"{s['n']}. {s['action']} {s['detail']} -> {s['result']}")
            self.steps.scrollToBottom()
        self.confirm.refresh()
