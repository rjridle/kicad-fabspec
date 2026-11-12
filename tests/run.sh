#!/usr/bin/env bash
# run.sh -- run the fabtools unit tests
#
# Runs every tests/test_*.py of the fabtools plugin tree with unittest, from the tree
# root, with PYTHONPATH set to it. Tests that need pypdf, reportlab, wx or kicad-cli
# skip themselves, saying why, when they are missing.
#
# Usage:
#   tests/run.sh [UNITTEST_ARGS]
#   tests/run.sh -h | --help
#
# Outputs:
#   unittest's report on stderr. Exit status 0 when every test passes or skips.
set -euo pipefail

case "${1:-}" in -h|--help) sed -n '2,/^$/s/^# \{0,1\}//p' "$0"; exit 0 ;; esac

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
PYTHONPATH="$root" exec python3 -m unittest discover -s tests -t . "$@"
