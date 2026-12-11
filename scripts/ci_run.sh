#!/usr/bin/env bash
# Runs the checks listed in scripts/ci_checks.txt (or every scripts/*_check.py except the hardware ones with --all) and prints one line each.
# Every check gets its own empty data, runtime, state, workspace and notes folders, reads no .env file (JARVIS_NO_ENV) and has a time limit,
# so a result never depends on the developer's keys, data, running services or the mode set in .env. A check that sets its own env keeps it.
# Linux-only checks are skipped on macOS. Exits 1 if any check fails.
cd "$(dirname "$0")/.." || exit 1
export QT_QPA_PLATFORM=offscreen
os="$(uname -s)"
limit="${CHECK_TIMEOUT:-300}"
failed=0
logs="$(mktemp -d "${TMPDIR:-/tmp}/jarvis-checks.XXXXXX")"

if [ "$1" = "--all" ]; then
  list="$(for f in scripts/*_check.py; do b=$(basename "$f" .py); case "$b" in mic_check|voice_check) ;; *) echo "$b";; esac; done)"
else
  list="$(grep -v '^[[:space:]]*\(#\|$\)' scripts/ci_checks.txt)"
fi

while read -r name flag; do
  [ -z "$name" ] && continue
  if [ "$flag" = "linux" ] && [ "$os" != "Linux" ]; then
    echo "skip  $name (Linux only, skipped on $os)"
    continue
  fi
  iso="$(mktemp -d "${TMPDIR:-/tmp}/jarvis-iso-$name.XXXXXX")"
  mkdir -p -m 700 "$iso/run" "$iso/data" "$iso/notes" "$iso/work"
  extra=""
  [ "$name" = "core_check" ] && extra="--scratch"
  start=$(date +%s)
  if JARVIS_NO_ENV=1 JARVIS_PROFILE= JARVIS_DATA="$iso/data" XDG_RUNTIME_DIR="$iso/run" XDG_STATE_HOME="$iso/state" \
     CODE_WORKSPACE="$iso/work" HANDCTL_DIR="$iso/no-handctl" \
     timeout "$limit" python "scripts/$name.py" $extra < /dev/null > "$logs/$name.log" 2>&1; then
    echo "pass  $name ($(( $(date +%s) - start )) s)"
  else
    echo "FAIL  $name ($(( $(date +%s) - start )) s)"
    tail -n 25 "$logs/$name.log"
    failed=1
  fi
  rm -rf "$iso"
done <<< "$list"
echo "logs: $logs"
exit $failed
