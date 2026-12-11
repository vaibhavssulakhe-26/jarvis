"""Team: the multi-agent system's visible face - engines and sign-ins, crew
cursors from the last parallel job, today's usage, lessons, and the latest
self-review. Read-only; everything here comes from dispatch.health() and the
team's own files under data/team/."""
import html
import json
from pathlib import Path

from ...core import config
from .common import Page, Panel, title, value_label

CURSOR_GLYPH = "➤"


def _team_dir():
    return Path(config.DATA) / "team"


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _latest_review():
    folder = _team_dir() / "reviews"
    try:
        files = sorted(folder.glob("*.md"))
    except OSError:
        return ""
    if not files:
        return "No self-review yet. The daily team review writes one at 07:30."
    try:
        lines = files[-1].read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[:14])


def _lessons_summary():
    path = _team_dir() / "lessons.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return "No lessons yet. Failures and reworks become lessons here."
    if not lines:
        return "No lessons yet. Failures and reworks become lessons here."
    last = []
    for line in lines[-3:]:
        try:
            row = json.loads(line)
            last.append(f"{row.get('agent', '')}: {row.get('error', '')}")
        except ValueError:
            continue
    return f"{len(lines)} lesson(s) on file. Latest:\n" + "\n".join(f"- {x}" for x in last)


def _crew_summary():
    """The most recent crew packet's workers: one coloured cursor line each."""
    packets = []
    try:
        for path in (_team_dir()).glob("*/packet.json"):
            packets.append(path)
    except OSError:
        return "No crew job yet. Ask for a parallel crew job (several agents on one task at once) to see cursors here."
    packets.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for path in packets:
        packet = _read_json(path)
        workers = packet.get("workers") or []
        if not workers:
            continue
        rows = [f"Last crew job: {packet.get('id', '')}"]
        for w in workers:
            colour = html.escape(str(w.get("colour") or "#cccccc"))
            state = "done" if w.get("ok") else "failed"
            rows.append(
                f'<span style="color:{colour}">{CURSOR_GLYPH}</span> cursor {w.get("cursor", "?")} '
                f'({html.escape(str(w.get("agent", "?")))}) {state} in {w.get("seconds", 0)}s: '
                f'{html.escape(str(w.get("chunk", ""))[:70])}')
        return "<br>".join(rows)
    return "No crew job yet. Ask for a parallel crew job (several agents on one task at once) to see cursors here."


class Team(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Team"))
        self.engines = value_label("")
        self.crew = value_label("", rich=True)
        self.use = value_label("")
        self.lessons = value_label("")
        self.review = value_label("")
        for name, widget in (("Engines on this laptop", self.engines), ("Crew cursors", self.crew),
                             ("Team usage today", self.use), ("Lessons and self-review", self.lessons)):
            panel = Panel(name)
            panel.box.addWidget(widget)
            self.root.addWidget(panel)
        review_panel = Panel("Latest self-review")
        review_panel.box.addWidget(self.review)
        self.root.addWidget(review_panel)
        self.root.addStretch(1)

    def refresh(self):
        from ...brain import dispatch
        try:
            info = dispatch.health()
            lines = []
            for name, row in sorted(info.get("engines", {}).items()):
                if not row.get("installed"):
                    lines.append(f"{name}: not installed")
                elif row.get("signed_in") is False:
                    lines.append(f"{name}: installed, not signed in yet")
                else:
                    lines.append(f"{name}: ready")
            lines.append(f"Ollama models: {', '.join(info.get('ollama_models') or []) or 'none'}")
            lines.append(f"Free RAM: {info.get('free_mb')} MB · Team cloud calls today: {info.get('cloud_today', 0)}")
            self.engines.setText("\n".join(lines))
        except Exception:
            self.engines.setText("Engine check failed - see Activity.")
        self.crew.setText(_crew_summary())
        usage = _read_json(_team_dir() / "usage.json")
        if usage:
            self.use.setText("\n".join(
                f"{name}: {row.get('today_calls', 0)} today, {row.get('calls', 0)} total, {row.get('failures', 0)} failures"
                for name, row in sorted(usage.items())))
        else:
            self.use.setText("No team calls yet. Ask Jarvis to dispatch a goal to the team.")
        self.lessons.setText(_lessons_summary())
        self.review.setText(_latest_review())
