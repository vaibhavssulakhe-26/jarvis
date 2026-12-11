"""Apps: Jarvis's connectors (what is actually connected on this laptop, keys never shown) and everything
it can do, listed from the real tool registry (actions.capabilities.groups()), the way MausBot's Apps section
lists its connectors. Read-only; say or type a thing here in Chat to use it. Connector status is worked out
once when the page is built (cheap file/env checks only, no network), capability groups rebuild on refresh."""
import shutil
from pathlib import Path

from ...actions import capabilities
from ...brain import registry
from ...core import config
from .common import Page, Panel, label, title


def _connectors():
    """[(name, state)] with state 'ready', 'not set up' or 'not installed'. Booleans only, never a secret."""
    home = Path.home()
    rows = []

    def add(name, state):
        rows.append((name, state))

    for pid in registry.all_ids():
        label_name = registry.LABELS.get(pid, pid.capitalize())
        try:
            ready = registry.configured(pid)
        except Exception:
            ready = False
        if pid == "hermes":
            add(label_name, "ready" if ready else "not set up")
        else:
            add(label_name, "ready" if ready else "not set up")
    add("Claude engine", "ready" if (home / ".claude").exists() else ("installed, not signed in" if shutil.which("claude") else "not installed"))
    add("Codex engine", "ready" if (home / ".codex" / "auth.json").exists() else ("installed, not signed in" if shutil.which("codex") else "not installed"))
    add("Grok engine", "ready" if shutil.which("grok") else "not installed")
    add("OpenCode engine", "ready" if shutil.which("opencode") else "not installed")
    gh_ready = shutil.which("gh") and (home / ".config" / "gh" / "hosts.yml").exists()
    add("GitHub", "ready" if gh_ready else ("installed, not signed in" if shutil.which("gh") else "not installed"))
    add("Gmail", "ready" if (config.get("GMAIL_ADDRESS") and config.get("GMAIL_APP_PASSWORD")) else "not set up")
    add("Telegram", "ready" if config.get("TELEGRAM_BOT_TOKEN") else "not set up")
    add("Desktop control (cua-driver)", "ready" if (shutil.which("cua-driver") or list((home / ".hermes" / "tools").glob("cua-driver-*/cua-driver"))) else "not installed")
    add("Screen reading (OCR)", "ready" if shutil.which("tesseract") else "not installed")
    add("Image and video (ImageMagick + ffmpeg)", "ready" if (shutil.which("magick") or shutil.which("convert")) and shutil.which("ffmpeg") else "not installed")
    add("Browser (built in)", "ready")
    return rows


class Apps(Page):
    """Connectors first (computed once), then one card of capability groups from the tool registry."""

    heading = "Apps"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.root.addWidget(title("Apps"))
        self.root.addWidget(label("Connectors on this laptop and everything Jarvis can do, taken live from its tool registry. "
                                  "Keys are never shown here. Ask for any of these in Chat (or by voice), for example: "
                                  "\"check my email\", \"make an animation\" or \"open a tab with github.com\".", dim=True))
        marks = {"ready": "●", "not set up": "○", "not installed": "✕", "installed, not signed in": "○"}
        try:
            lines = [f"{marks.get(state, '○')} {name}: {state}" for name, state in _connectors()]
        except Exception:
            lines = ["Connector check failed - see Activity."]
        panel = Panel("Connectors")
        panel.box.addWidget(label("\n".join(lines)))
        self.root.addWidget(panel)
        self.body = Panel("Capabilities")
        self.list = label("")
        self.body.box.addWidget(self.list)
        self.root.addWidget(self.body)
        self.root.addStretch(1)
        self.refresh()

    def refresh(self):
        try:
            groups = capabilities.groups()
        except Exception:
            self.list.setText("Capability check failed - see Activity.")
            return
        parts = []
        for name, tools in groups:
            human = ", ".join(t.replace("_", " ") for t in tools)
            parts.append(f"{name}: {human}")
        self.list.setText("\n\n".join(parts) if parts else "No tools are registered.")
