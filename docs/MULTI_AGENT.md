# Jarvis multi-agent team - design (2026-12-07)

Why this exists: `docs/TODO.md` listed "multi-agent mode" as future work. This is that
mode, built on the engines already on this machine. One command from you ("Jarvis, make
a 30 second video about X" / "team: research and draft Y") runs a fixed pipeline of
specialist agents until the work is done or a human decision is genuinely needed.
Publishing, uploading, scheduling, deleting, overwriting approved files, paying, and
typing passwords are never done by the team - ever (studio PERMANENT_PRODUCTION_RULES
section 7/10 and Jarvis's own confirm-before-risky-action pattern).

## The six products from the reel, mapped to reality on this machine

| Reel product | What it actually is | Form | On this machine |
|---|---|---|---|
| dots | OpenAI always-on agent inside ChatGPT (Pro/Business) | Cloud application | Not downloadable. Account only, create at chatgpt.com if wanted. Paid tier. |
| Muse | Meta personal agent (app, muse.ai, WhatsApp) | Cloud application | Not downloadable. Free-tier account the owner creates; no local install. |
| Grok Bot | xAI team of bots inside the Grok app | Cloud application | Not downloadable as a service. The installable piece is Grok Build CLI (below). |
| OpenClaw | Self-hosted gateway connecting chat apps to agents | Terminal program + service | Installed under ~/.openclaw (local prefix, Node bundled), onboarding left to owner. |
| Hermes | Hermes Agent CLI (this coding assistant's engine) | Terminal program | Already installed; Jarvis already has the opt-in HERMES fallback. Team reviewer. |
| MausBot | OpenMausBot, open-source chat app that runs bots on installed CLIs | Desktop application | AppImage in ~/Applications/jarvis-agents/. Uses Claude Code/Codex/Grok/OpenCode/Hermes already installed. |

Additional terminal engines installed and used by the team: Claude Code (`claude -p`),
Codex CLI (`codex exec`, login is the owner's ChatGPT account), Grok Build (`grok -p`,
login is the owner's xAI account), OpenCode (`opencode run`), Ollama local models
(llama3.2:3b, llama3.2:1b, phi4-mini, qwen2.5-coder:1.5b, nomic-embed-text) - free and
offline, which matters on a 7 GB RAM machine: external CLIs do the heavy thinking in
the cloud under the owner's own logins, local models are the always-available fallback.

## Roles - what each agent receives, decides, and passes on

Pipeline stages run in order. Every stage gets a task packet (JSON + markdown in
`data/team/<task-id>/`) from the previous stage and writes its output back into the
same folder. The packet is the only contract between agents: if it is not in the
packet, it did not happen.

1. COORDINATOR (Jarvis brain - existing brain/agent.py routing)
   Receives: your spoken/typed goal, current time, memory hits.
   Decides: which pipeline (video / research / build / general), deadlines, budgets.
   Passes: task packet with goal, constraints (free tools only, studio rules), stage list.

2. RESEARCHER (Jarvis research tools + web search; local fallback phi4-mini)
   Receives: the question the coordinator wrote.
   Decides: which sources are trustworthy, what is factual vs opinion.
   Passes: cited findings file (every claim linked), open questions list. Never invents.

3. PLANNER / SCRIPTWRITER (Hermes, fallback Claude Code, fallback llama3.2:3b)
   Receives: findings, studio CHARACTER_BIBLE/STORY_BIBLE pointers, platform (Short/Reel).
   Decides: hook, structure, scene plan, exact script lines and timings.
   Passes: script.md + scene-plan.md + asset list. For non-video tasks: the plan document.

4. BUILDER (code: Claude Code, then Codex, then Grok Build, then OpenCode;
   video: the existing studio render scripts driven by ffmpeg/Piper, not an LLM guess)
   Receives: script/scene plan or build spec, workspace folder for this task only.
   Decides: implementation details inside the spec; stops and asks (via ASK_USER
   verdict) instead of guessing outside the spec.
   Passes: produced files + a build log (commands run, exit codes).

5. REVIEWER (Hermes - the "AI reviewer" from the reel; second opinion Claude Code)
   Receives: the task packet, the builder's output files, the build log.
   Decides: APPROVE / REWORK (with numbered, specific notes) / ASK_USER (one question).
   Passes: verdict file. REWORK loops back to BUILDER with the notes appended - max 2
   loops, then the task goes to you as-is with the reviewer's notes. The reviewer never
   edits the work itself; that separation is what makes the check real.

6. ARCHIVIST (Jarvis memory/notes + the studio organizer)
   Receives: approved output.
   Decides: classification only - REVIEW_BEFORE_POSTING unless you explicitly approved
   it (studio rules). Copies, never moves or deletes originals.
   Passes: inventory entry + final spoken/written summary to you.

For non-video tasks the same six roles run with different payloads: research reports,
websites/apps (Builder = Jarvis's existing coder agent / external coding CLIs), product
or gig deliverables (script, listing copy, thumbnails, metadata pack prepared for your
one-click upload - you upload, you get paid).

## Error handling

- Every external agent call: own process group, timeout (TEAM_TIMEOUT, default 600 s,
  clamped), whole group killed on timeout - same pattern as brain/hermes.py.
- Non-zero exit, timeout, or empty output = stage failure. One retry on the fallback
  engine for that role (chain defined per role), then the task pauses.
- Paused tasks land in data/team/failed/<id>/ with error log, last good packet, and an
  alerts.jsonl entry (Jarvis shows it; Telegram if enabled). Resume re-runs from the
  failed stage only - completed stages are never redone.
- ASK_USER verdicts and reviewer disagreements after 2 loops stop the pipeline and wait
  for you. The team never guesses past a human decision point.
- All prompts are redacted and length-bounded before leaving the machine (redact.mask
  + char cap, same as the Hermes fallback). Secrets, passwords and card numbers are
  never sent to any agent and never typed by any agent.

## Self-improvement (bounded, owner-visible)

- Every failure and every rework appends one line to data/team/lessons.jsonl:
  stage, agent, error, what fixed it.
- Each agent's next prompt includes the last 10 lessons for its role (bounded chars).
  The team gets less wrong at the same tasks without any retraining.
- A weekly routine ("team review", added to data/routines.md only with your approval)
  summarises lessons.jsonl into a proposed-rules file under data/team/reviews/. It is
  a proposal you read - it never edits code, rules, or AGENTS files by itself.
- Usage per agent (calls, seconds, failures) is counted in data/team/usage.json,
  in the same spirit as the brain's daily caps, so a runaway agent is visible and
  capped by TEAM_MAX_CALLS per task.

## Dispatch, guards and shortcuts (2026-12-07)

`jarvis/brain/dispatch.py` sorts any spoken/typed goal to the right specialist:
desktop wording queues a packet for a Hermes computer-use session, image/ascii
go to the local creative tools, 3d queues a packet naming Jarvis's existing
modeler tools, video/reel/2d and build/research go to the team pipeline above.
Say "dispatch: ..." or just ask normally - the tools are ranked by trigger
words. `ask_agent` is the one-shot shortcut ("ask codex to ...", "ask ollama
to ..."); `team_health` reports which engines are installed and signed in.

`jarvis/brain/guard.py` keeps the team from running dry: a daily cloud-call
cap (TEAM_DAILY_CLOUD) and a free-RAM floor (TEAM_MIN_FREE_MB) skip cloud
engines ahead to local Ollama instead of failing, and lessons.jsonl is capped
at 500 lines with the overflow archived. Paused tasks resume with
`--resume <task-id>`, reusing finished stages. The 07:30 "daily team review"
routine writes data/team/reviews/<date>.md (top failures, engine usage,
proposed fixes for the owner - it never edits code by itself).

Creative tools (`jarvis/actions/creative_tools.py`) run locally through
ImageMagick: make_image (seeded procedural PNG + editable SVG - no diffusion
model on this hardware), ascii_art (words or a home-folder image to ASCII
text), make_animation (the video pipeline's planner for a genuine-animation
spec).

## Features stolen from the owner's reels (2026-12-07)

Seven reels were downloaded, OCR'd and mined; each feature below is either
implemented or honestly noted as already covered:

- Agency-agents reel (37+ specialist personas, divisions, 7 tool targets):
  10 MIT persona files vendored in jarvis/crew/personas/ (short-video coach,
  growth hacker, Instagram curator, content creator, senior developer, code
  reviewer, technical writer, visual storyteller, image prompt engineer,
  research synthesist) with the licence; team._persona_for injects the right
  expert's playbook excerpt by goal keywords.
- Content-team reel (find ideas -> hook+script -> documented workflows ->
  thirty shorts -> post at the right time -> one-page dashboard): dispatch
  route "content" runs the crew on idea/hook, script, and thumbnail+metadata
  chunks; workflows are lessons.jsonl + SKILL-style persona files; scheduling
  stays the owner's routines (never auto-posted); the dashboard is the new
  Team page in the glass window.
- Multi-cursor / parallel agents: team.run_crew runs up to TEAM_CREW_WORKERS
  (default 3) builder cursors on separate chunks at once, each in its own
  file, then one serial reviewer; the Team page shows each cursor with its
  colour, agent, status and seconds.
- ASCII animation reel (live glyph cat rendered in code): creative.ascii_video
  renders text or an image into animated ASCII frames and encodes MP4 + GIF
  locally (libopenh264 fallback chain - Fedora ffmpeg has no libx264).
- Computer-use reel (mouse moves by itself, small vision model clicks
  buttons, asks before risky steps, sandbox option): desktop-queue packets
  for Hermes computer-use sessions; Jarvis's own browser agent already asks
  before risky clicks and stops at captchas.
- Offline-vision reel (22 MB vision weights): no unverified weights were
  downloaded. Jarvis uses OCR (read_screen/describe_image) offline and a
  vision-queue packet for Hermes sessions; dispatch route "vision".
- Telegram-serverless reel: Jarvis already has a paired Telegram bot; queued
  packets and missed routines persist in data/ and run on next start, which
  is the same always-on-until-readable pattern without a serverless account.
- Jarvis-movie reel (Avengers montage): persona presets already exist; the
  pill captions were made readable (Advanced/Groq/OpenRtr, wider pill) and
  the broken hologram launch (`hand_mouse.py --holo`, an option that no
  longer exists) was fixed in both Jarvis and handctl's bridge.

Higgsfield (asked for separately): routing lives in
dispatch.queue_higgsfield - model/aspect/cost-preflight instructions for a
Hermes session driving the Higgsfield MCP connector. The connector exists in
this Hermes environment but was not connected when checked (2026-12-07), so
Jarvis queues jobs and never spends credits itself; `higgsfield_job` tool
creates the packet from chat.

## Running it

- Voice/text in Jarvis: "make a video about ...", "team research ...", "team build ..."
  (tool registered in actions/team_tools.py when TEAM=on).
- CLI: python -m jarvis.team "goal text" [--kind video|research|build|general]
  [--dry-run]  (dry-run prints the packet and stage plan, calls no agent)
- MausBot app: create bots there bound to the same CLIs (Claude Code, Codex, Grok,
  OpenCode, Hermes engines) and chat with the team from its window / phone companion.
- OpenClaw: after you run its onboarding with your chosen login, it can relay the same
  agents to Telegram/WhatsApp/Discord. Until then it stays installed-but-idle.

## Honest limits

- dots, Muse and Grok Bot the cloud services cannot be downloaded or driven by this
  machine; they are optional manual accounts (handoff = a prompt packet file you paste).
- Codex and Grok Build CLIs are installed but idle until you sign in with your own
  accounts; their usage falls under those providers' plans, not the studio free rule.
- "Without me touching it" means: goal in, finished package in REVIEW_BEFORE_POSTING,
  questions only when a human decision is required. Uploading stays your one click,
  by the studio's permanent rules.
