#!/usr/bin/env bash
# Every check that needs no microphone, through the same isolated runner as CI.
exec "$(dirname "$0")/ci_run.sh" --all
