"""Stats: the latest eval, the benchmark, provider use and caps, the local model's first-word time and this process's memory."""
import psutil

from ...actions import stats
from ...brain import brain
from ...core import config
from .common import Page, Panel, title, value_label


def local_summary():
    """The Stats line for the local model: the average first-word time of the last 10 turns, from data/local-turns.json."""
    from ...brain import local
    rows = local.recent_turns()
    avg, n = local.average_first_word()
    if not rows:
        return "No local turns yet."
    if avg is None:
        return f"No first word in the last {len(rows)} local turns."
    slow = max((r["first"] for r in rows if r.get("first") is not None), default=0)
    return f"Average first word {avg:.1f} s over {n} of the last {len(rows)} local turns (slowest {slow:.1f} s)"


class Stats(Page):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Stats"))
        self.eval_text = value_label("", big=True)
        self.bench = value_label("")
        self.use = value_label("", rich=True)
        self.local = value_label("")
        self.sys = value_label("")
        for name, w in (("Eval", self.eval_text), ("Benchmark", self.bench), ("Provider use", self.use), ("Local model", self.local), ("This process", self.sys)):
            panel = Panel(name)
            panel.box.addWidget(w)
            self.root.addWidget(panel)
        self.root.addStretch(1)

    def refresh(self):
        ev = stats.latest_eval()
        text = f"{ev['passed']}/{ev['total']} passed   {ev['avg_tokens']} tokens avg   {ev['date']}" if ev else "no eval yet: python scripts/eval_phrases.py"
        core = stats.core_rate()
        self.eval_text.setText(text + (f"   core {core['passed']}/{core['total']}" if core else ""))
        from ... import bench
        latest = bench.latest()
        self.bench.setText(bench.describe(latest) if latest else "no benchmark yet: python -m jarvis.bench")
        week, today = stats.usage()
        rows = []
        for key, name in stats.PROVIDERS:
            r = week.get(key, {"calls": 0, "tokens": 0})
            t = today.get(key, {})
            rows.append(f"{name:<12} today {t.get('tokens', 0):>7} tokens, {t.get('calls', 0):>3} requests   week {r['tokens']:>7} tokens, {r['calls']:>4} requests" + stats.cap_text(key))
        used, cap, sent = stats.advanced_today()
        setup = "" if (config.get("GROQ_API_KEY") or config.get("OPENROUTER_API_KEY")) else "   needs setup: no cloud key"
        rows.append(f"{'Advanced':<12} today {sent:>7} tokens, {used:>3} of {cap} calls{setup}")
        rows.append(stats.tts_today())
        rows.append(f"rate limits hit this session: {brain.LIMITED['count']}")
        self.use.setText("<pre>" + "\n".join(rows) + "</pre>")
        self.local.setText(local_summary())
        rss = psutil.Process().memory_info().rss / 2 ** 20
        self.sys.setText(f"Jarvis memory {rss:.0f} MB   free system memory {psutil.virtual_memory().available / 2 ** 30:.1f} GB")
