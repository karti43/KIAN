#!/usr/bin/env bash
# Start the local KIAN HTTP server (used by the Siri Shortcut).
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source .venv/bin/activate
exec python -m interfaces.server
