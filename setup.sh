#!/usr/bin/env bash
# One-time setup after cloning: fetch the muse-lsl submodule and build .venv.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

git submodule update --init --recursive

# muse-lsl needs Python 3.10-3.12; uv downloads 3.12 if it is not installed.
uv venv --python 3.12 --allow-existing .venv
# constraints.txt pins the versions this project was last run with.
uv pip install --python .venv/bin/python -r requirements.txt -c constraints.txt

.venv/bin/python -c "import muselsl, pylsl, pythonosc, matplotlib, tkinter; print('setup ok')"
