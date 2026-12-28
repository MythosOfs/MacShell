#!/usr/bin/env bash
# No letter typed right after the Spotlight hotkey vanishes (private compositor, see spotlight-focus.py).
set -euo pipefail
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
python3 -I "$(dirname "$0")/spotlight-focus.py" --only SHORT --out "$out" "$@"
