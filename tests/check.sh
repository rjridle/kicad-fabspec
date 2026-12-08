#!/bin/bash
# check.sh -- the merge gate's tests: the unit tests, the installer's test, and a Python 3.11 compile
#
# Runs tests/run.sh (unittest). When uv is installed it runs them under `uv run --with`
# the pypdf and reportlab pins from requirements.txt, so the plot and assembly tests run,
# and on Python 3.11 (Windows KiCad's bundled version, so no newer APIs creep in) if uv
# can fetch it. Without uv they run on the system python3 and the tests that need those
# modules skip themselves. Then it runs tests/install.sh (the installer, on scratch
# folders only), then compiles every Python file, the bin/ commands and tools/ with
# Python 3.11, skipped with a message if uv can't fetch it. Tests that need kicad-cli
# skip themselves without it. The other half of the gate is `python3 build-pcm.py`
# (CONTRIBUTING.md). CI runs only on a release tag: run it by hand before every pull request.
#
# Usage:
#   tests/check.sh
#   tests/check.sh -h | --help
#
# Outputs:
#   The test runner's output, then the installer test's "ok"/"FAIL" lines, then a
#   "PASS"/"skip"/"FAIL" line for the compile step. Exit 0 if everything that ran passed,
#   else 1.

set -uo pipefail
case "${1:-}" in -h|--help) sed -n '2,/^$/s/^# \{0,1\}//p' "$0"; exit 0 ;; esac

REPO="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
rc=0

pins=() py=()
if command -v uv >/dev/null 2>&1; then
  while read -r pin; do
    case "$pin" in pypdf==*|reportlab==*) pins+=(--with "$pin") ;; esac
  done < "$REPO/requirements.txt"
  # Python 3.11 is Windows KiCad's: run the tests on it if uv can provide it.
  uv run --python 3.11 --no-project --quiet python3.11 -c pass >/dev/null 2>&1 && py=(--python 3.11)
fi

if [ "${#py[@]}" -gt 0 ]; then echo "== unit tests (Python 3.11)"; else echo "== unit tests (default python3)"; fi
if [ "${#pins[@]}" -gt 0 ]; then
  uv run "${py[@]}" --no-project --quiet "${pins[@]}" bash "$REPO/tests/run.sh" || rc=1
else
  "$REPO/tests/run.sh" || rc=1
fi

echo "== installer (scratch folders only)"
bash "$REPO/tests/install.sh" || rc=1

echo "== compile with Python 3.11"
# Compile (without writing .pyc files) every Python file of the repo and the command-line
# shims in bin/, two of which have no .py suffix.
compile_all='
import sys
for f in sys.argv[1:]:
    compile(open(f, encoding="utf-8").read(), f, "exec")
print("compiled", len(sys.argv) - 1, "files")'
mapfile -t files < <({ find "$REPO" -name '*.py' -not -path '*/.git/*' -not -path '*/.fabspec-*'; \
                       ls "$REPO/bin/fab-package" "$REPO/bin/fab-drawing-plot" "$REPO/bin/fab-drawing-edit.py"; } | sort -u)
if ! command -v uv >/dev/null 2>&1; then
  echo "skip compile: uv is not installed"
elif out="$(uv run --python 3.11 --no-project --quiet python3.11 -c "$compile_all" "${files[@]}" 2>&1)"; then
  echo "PASS compile (Python 3.11): $out"
elif grep -qiE "no interpreter|download|fetch|unable to|network|offline" <<< "$out"; then
  echo "skip compile: uv can't provide Python 3.11 ($(head -n1 <<< "$out"))"
else
  echo "FAIL compile (Python 3.11):"; echo "$out"; rc=1
fi
exit "$rc"
