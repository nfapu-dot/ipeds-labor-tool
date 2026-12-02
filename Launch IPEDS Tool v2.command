#!/usr/bin/env bash
# Launches the IPEDS Completions + Labor Market web app.
#
# Double-click this file in Finder to start the tool. A Terminal window will
# open, the app will start, and your browser will open to http://localhost:8502.
#
# To stop the app: close this Terminal window, or press Ctrl+C in it.

set -e

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$SCRIPT_DIR"

cat <<'BANNER'
────────────────────────────────────────────────────────────
  APU · IPEDS Completions + Labor Market
────────────────────────────────────────────────────────────
  Starting the web app on port 8502…
  Browser will open to http://localhost:8502

  To stop: close this window or press Ctrl+C
────────────────────────────────────────────────────────────
BANNER

exec python3 -m streamlit run src/app_v2.py --server.port 8502
