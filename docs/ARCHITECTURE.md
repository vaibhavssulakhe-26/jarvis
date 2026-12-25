# Jarvis architecture

Personal voice assistant for Fedora KDE or Niri on Wayland. One Python package (`jarvis/`), a PyQt6 edge pill and main window, and a local-first brain.
Numbers below were measured on the repo as of the v4 audit (phase 1).

## Entry points

| Command | What it starts |
|---|---|
| `python -m jarvis.main` | `core/main.py:main`: edge pill plus the voice loop (`--text` typed, `--no-ui` headless) |
| `python -m jarvis.scheduling.daemon` | reminders only, used by `systemd/jarvis-reminders.service` |
| `python -m jarvis.routines run\|list\|now` | routines, used by `systemd/jarvis-routines.*` |
| `python -m jarvis.doctor`, `.bench`, `.setup`, `.telegram`, `.ui.palette`, `.voice.dictate` | tools |

## Layers

Dependencies point downward. A layer may import the ones below it; the exceptions are listed under "Known cycles".

| Layer | Package | Lines | Role |
|---|---|---|---|
| UI | `ui/pill.py`, `ui/glass.py`, `ui/pages/`, `ui/settings_hub.py`, `ui/status.py`, `ui/design.py` | 3100 | The edge pill, the main window and its pages, the one state resolver and the design tokens. `ui/app.py` starts Qt, `ui/ui.py` starts the voice loop and shuts everything down. |
| Logic | `core/main.py`, `brain/agent.py`, `actions/` | 9100 | Routing of a sentence, the tool registry and the 166 tools |
| Voice | `voice/` | 1700 | Wake word, VAD, listening gate, speech to text, Piper, barge-in, dictation |
| Providers | `brain/brain.py`, `brain/advanced.py` | 1500 | Groq, OpenRouter, Ollama, tiers, budget, local-first policy |
| Memory | `memory/` | 1200 | Facts, notes, chat threads, FTS5 search |
| Storage | `core/jsonfile.py`, `memory/store.py`, `core/state.py`, `data/` | | JSON files (atomic write), SQLite, the shared state file |
| Integrations | `telegram.py`, `routines/ical.py`, `actions/mail.py`, `actions/browser.py`, `holo.py`, `actions/mpvctl.py`, `platform/` | | Things outside the process. All OS commands sit in `platform/` |
| Monitoring | `scheduling/`, `traces.py`, `alerts.py`, `doctor.py`, `bench.py` | 1300 | Reminders, guard, proactive chat, traces, alerts, diagnostics |

## How a sentence flows

```
ears (wake word, VAD) -> voice/gate.judge -> stt -> main.handle
   main._handle:  stop words -> pending yes/no -> study/interview -> files choice
                  -> direct() and fast_path()      no model, no network
                  -> agent.pick(text)
                       tools matched: agent.turn  -> brain.tool_turn -> tools.execute (max 3 rounds)
                       none matched:  brain.chat  (streaming, spoken early by voice/stream)
   voice.say -> voice/speech.clean -> Piper
```

## The brain (`brain/`)

- `BRAIN_MODE=local_first` (default): `route`, `generate`, `tool_turn`, `ask`, `code` send everything to Ollama unless the request is
  advanced. Advanced means the user said so (`advanced.USER_WORDS`) or the caller marked it heavy (`advanced=True`, or `brain.code`).
- Advanced goes through `advanced.budget()` (daily cap, question under 10 left), `advanced.ambient()` (noise and failure lines stay home) and
  `advanced.cloud_view()` (trimmed context). Success is counted as `advanced` in `data/usage.json` and the reply gets tier `advanced`.
- Cloud failure or an empty budget: one spoken sentence, then the local answer.
- `hybrid` keeps the older order (Groq, OpenRouter, Ollama). `offline` never calls the cloud.
- Turn state for advanced is per thread (`advanced._t()`), reset by `brain.end_turn()`.

## The tool registry

`actions/tools.py` holds `TOOLS`, the `@tool` decorator, `TRIGGERS` and `rank_tools`. A tool is shown to the model only if it has a `TRIGGERS` entry.
The tool modules register themselves when `tools.py` imports them at its bottom. That is the one large import cycle (45 modules): each module
imports `tools` for the decorator, and `tools` imports each module to fill the registry. It is deliberate and stable; breaking it would need an explicit
`register_all()` call at startup.

## Data (`data/`, git-ignored)

`memory.db` (SQLite), `rag.db` (FTS5), `usage.json` (calls and tokens per provider and day, plus the `advanced` counter), `traces.jsonl`, `chats/`,
`reminders.json`, `settings.json` (voice, theme), `notes/`, `briefings/`, `browser-profile/`. Small JSON files go through `core/jsonfile.py`.

## Checks

`scripts/all_checks.sh` runs every `*_check.py` script (77 now), each in its own empty data, runtime and workspace folders. None needs a microphone or an account.

## Audit findings (v4 phase 1)

Verified by import graph, `vulture`, `ruff --select F`, and a word search over code, scripts, docs and systemd.

**Removed** (no references anywhere):
- `ui/ui.py`: the old holographic window (`Stage`, `Window`, `Bus`, `main`, palette and QSS, about 490 lines). The file keeps `start_core`, `shutdown_all`, `service_active`.
- `brain.think`, `brain.build_system`, `RULES`, `FORMAT`, `SPEECH`: the pre-agent tool prompt, replaced by `brain/agent.py`.
- `main.dedupe`, `modeler.have_model`, `threads.detach`, `window.global_search`.
- Unused imports (`ruff F401`).
- Two copies of the code-fence stripper, now `core/text.fence`; the hand-rolled usage writer, now `core/jsonfile`; three readers of `usage.json`, now `advanced.today`.

**Kept on purpose:**
- `scikit-learn` and `tqdm` have no import in `jarvis/`, but `openwakeword` (installed with `--no-deps`) imports both. `scipy` likewise.
- Qt overrides (`dragEnterEvent`, `dropEvent`, `sizeHint`, `mousePressEvent`) look unused to `vulture` and are called by Qt.
- `scheduling/digest.py` is still used by the daemon, briefing and focus tools.

**Open, not changed in this phase** (as of stage E):
- Error handling: the broad `except Exception` handlers that did nothing now call `errors.swallowed(where, exc)` (type name, once a minute per place, counted in the doctor's
  "handled errors" line). 44 handlers that catch one narrow, expected error (`OSError`, `ValueError`, a request error) and carry on are still silent.
- `brain.py` is 1,733 lines and mixes provider calls, rate budgets, prompts and health tracking. Splitting it into `providers/`, `budget`, `prompts` is the next structural
  step; it touches every check, so it needs its own phase.
- Two private helpers named `_public` (`monitor.py`, `research.py`) look alike but differ.
- Fixed in stage E: research follow-ups read `brain.NOTES` through `<web_data>` in the agent's system text and in the local plan; the ruff F findings (including a real one: `draft_text`
  saving to notes called `actions.notes.save`, which does not exist, because `from . import notes` shadowed the memory module).

## UI v5

`python -m jarvis.main` opens the edge pill (`ui/pill.py`): a 64 x 288 frameless bar with the status (`status.resolve`, the one state resolver for every window), three usage rings (`pill.ring_data`, read from `brain/advanced.py`: advanced calls
left, Groq and OpenRouter daily caps; amber at 80 percent, red at 100, "no cap" when none is set), a gear, a reply popover and a tray icon. The gear opens the main window (`ui/glass.py`) and hides the pill; closing the main window shows the pill again,
and closing the pill quits Jarvis (`Pill.quit_all`). The main window has a collapsible menu column (360 px, 72 px collapsed), search over the menu and `features.search`, and the conversation (Home and Chat: history, the streamed reply, the ADVANCED
badge, the failure line, @ modes from `features.modes()`, dropped files, saved conversations, Talk and STOP). Every other menu item is a page built on first use: `ui/pages/` (Notes, 3D, Media, Code, Web, Study, Jobs, Activity, Stats) or the settings
screen `ui/settings_hub.py`. A hidden window is never touched; events only update the model (`Glass.log`, `pages.common.Ctx`), and `showEvent` brings the widgets up to date. `ui/shared.py` holds the input box, the @ helpers and `ReplyState`.
The older globe screen, quick-bar and dashboard were removed in stage D.

## Voice presence
- `ui/orb.py`: `look(state, level, t, animate)` is plain arithmetic from the status resolver's state to eyes, glow and mouth; `OrbWidget` paints it with QPainter at most 30
  frames a second, stops its timer while hidden and draws one still frame under reduced motion. Sizes: the empty-chat hero, the header slot, the call view.
- `voice/captions.py` turns a sentence and its audio length into word timings (length-weighted, pauses after punctuation, summing to the duration) and emits a `caption` event when the
  play worker starts a sentence; `ui/captions.py` highlights the spoken words. The setting is auto (voice turns), on or off; a screen reader hears each sentence once.
- `voice/mood.py` (`MOOD_VOICE`, off by default): a mood changes only delivery. Piper gets bounded length, noise and noise width values; the cloud voice gets a style phrase through `tts.style`.
  Order: the owner's request this session, a rule on the sentence (errors are stern), the persona preset's default.
- `voice/call.py`: a call starts only from the Call button or a spoken or typed request. While it runs `Ears` takes utterances without the wake word (`gate.judge(calling=True)`),
  speaking over Jarvis cuts him off, `brain.call_request` builds a short prompt (about 350 tokens, three turns, three sentences), and it ends on `CALL_SILENCE_SECONDS`, the End button,
  a goodbye or a closed window. Ending restores the mic pause it found. No audio is written by any of it.
- `brain/freemodel.py`: the free OpenRouter Nemotron model is reachable only from `brain._code_cloud`, never joins the chat chain, and every prompt to it is masked.
