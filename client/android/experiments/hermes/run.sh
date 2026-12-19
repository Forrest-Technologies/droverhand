#!/usr/bin/env bash
# Isolated Android Hermes ZIP/miniz inspection for #1836.
# Reads the pinned AARs and tagged upstream files. Does not rebuild Hermes.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
need() {
  command -v "$1" >/dev/null || { echo "missing $1" >&2; exit 1; }
}
need python3
need curl
python3 "$ROOT/check.py"
