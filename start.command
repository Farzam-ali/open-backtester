#!/bin/bash
# macOS / Linux: double-click (macOS) or run ./start.command
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then PY=python3
elif command -v python >/dev/null 2>&1; then PY=python
else
  echo "Python 3 is not installed. Download it from https://www.python.org/downloads/"
  read -r -p "Press Enter to close."
  exit 1
fi
"$PY" start.py "$@"
