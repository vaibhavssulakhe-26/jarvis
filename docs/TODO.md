# Work list

Source: the improvement report (Documents/Learning file/JARVIS-IMPROVEMENT-REPORT.md). Stages are committed one at a time.

## Done
- Stage A (in review): Hermes opt-in with timeout, process-group kill, prompt bound and redaction, TPM and cap entries, usage accounting;
  isolated check runner (`scripts/ci_run.sh`, no .env, own temp dirs, time limit); tracked-secret check; doctor warns when .env is not mode 600;
  settings, doctor, dashboard checks made independent of the machine; `scripts/hermes_check.py`.

- Stage B (in review): request deadline through every provider and stream, partial streams fall through, local replies stream, one 429 helper with clamped waits,
  budget checks on code, vision and every direct call, per-thread token counter, thread-local sessions, `safe_int` for all numeric settings, `scripts/stream_check.py`.

- Stage C (in review): barge-in with a worker thread and a runtime check, listener survives exceptions, voice timeouts (STT per call and one retry, cloud TTS 2 s deadline), media poll off the listening thread,
  chime fix, streamed speech survives formatting (5 sentences), missing wake model falls back to push to talk, irreversible confirmations, persona presets with the optional thinking line.
  Not done in stage C: one long-lived audio sink (the player is one process per sentence; a change touches the whole queue, so it needs its own phase);
  wake-word aliases from `WAKE_WORD=alexa` are untouched (report item "intersect aliases with NAME_ALIASES").

- Stage D (in review): pill label fix, one state resolver, hidden windows never updated (the atspi log), every page in the main window, old UI deleted, `features_check` and `app_check`.
  Left over: `local.log_turn`'s "UI throttled" text and the `throttled` field in `local-turns.json` (dead since the animation throttle went), the window's markdown rendering and copy buttons, the orb and the classic themes.

## Next
- Stage E: hygiene (research follow-up data, silent handlers, traces write failures, doctor --strict, systemd verify, lint, pins).

## Future work (not started)
- OS sandbox for generated code, graded permission scopes, multi-agent mode, proactive calendar context, ambient HUD.
