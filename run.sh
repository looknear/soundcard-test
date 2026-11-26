#!/usr/bin/env bash
#
# run.sh - Set up (first time only) and start the 5.1 Speaker Test.
#
# Flow:
#   1. Create the .venv if it does not exist.
#   2. Install requirements.txt when the venv is new or the file changed
#      (a stamp file in .venv remembers the last installed version).
#   3. Build the voice prompts if any are missing (needs espeak-ng + ffmpeg).
#   4. Start the app. Extra arguments are passed to it.

set -euo pipefail

# Always work from the project folder, wherever the script is called from
cd "$(dirname "$(readlink -f "$0")")"

VENV=.venv
PY="$VENV/bin/python"
STAMP="$VENV/.requirements.installed"

# 1. Virtual environment
if [[ ! -x "$PY" ]]; then
  echo "Creating virtual environment..."
  python3 -m venv "$VENV"
fi

# 2. Dependencies: install only when requirements.txt differs from the stamp
if ! cmp -s requirements.txt "$STAMP"; then
  echo "Installing dependencies..."
  "$PY" -m pip install --quiet --upgrade pip
  "$PY" -m pip install --quiet -r requirements.txt
  cp requirements.txt "$STAMP"
fi

# 3. Voice prompts: the tool checks the channel list and builds only if
#    a prompt file is missing
"$PY" -m tools.make_prompts --if-missing

# 4. Start the app
exec "$PY" run.py "$@"
