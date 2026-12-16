#!/usr/bin/env bash
# CI: run a command; when it fails, print its failure lines as GitHub `::error` annotations. stage_step.py `ship`
# reads them from GitHub's API: sessions can't download job logs (the rehearsal of 2026-12-16 got no reason for
# a failing test). Failure lines: pytest's FAILED/ERROR summary and node:test's ✖ lines; else the last lines.
set -o pipefail
log=$(mktemp)
"$@" 2>&1 | tee "$log" && exit 0
rc=$?
{ grep -E '^(FAILED|ERROR) |^✖ ' "$log" || tail -n 15 "$log"; } | head -n 10 | sed -e 's/%/%25/g' -e 's/^/::error::/'
exit $rc
