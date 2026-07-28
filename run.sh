#!/bin/bash
# KIAN production launcher — starts Ollama + the KIAN web dashboard.
#
#   ./run.sh                 # local only  (127.0.0.1:8765)
#   KIAN_HOST=0.0.0.0 ./run.sh   # expose on your LAN
#   KIAN_PORT=9000 ./run.sh      # custom port
#
set -euo pipefail
cd "$(dirname "$0")"

# Homebrew PATH (so `ollama` is found when launched from Finder/launchd)
[ -x /opt/homebrew/bin/brew ] && eval "$(/opt/homebrew/bin/brew shellenv)"

HOST="${KIAN_HOST:-127.0.0.1}"
PORT="${KIAN_PORT:-8765}"
URL="http://${HOST}:${PORT}"
[ "$HOST" = "0.0.0.0" ] && URL="http://127.0.0.1:${PORT}"

mkdir -p logs

# 1. Ensure Ollama is up (KIAN is useless without it).
if ! curl -s http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "▸ starting Ollama…"
  (ollama serve >logs/ollama.log 2>&1 &)
  for i in $(seq 1 20); do
    curl -s http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && break; sleep 0.5
  done
fi
curl -s http://127.0.0.1:11434/api/tags >/dev/null 2>&1 \
  && echo "▸ Ollama online" || { echo "✗ Ollama failed to start — see logs/ollama.log"; exit 1; }

# 2. Free the port if something is already bound.
if lsof -ti "tcp:${PORT}" >/dev/null 2>&1; then
  echo "▸ port ${PORT} busy — stopping the old instance"
  lsof -ti "tcp:${PORT}" | xargs kill -9 2>/dev/null || true
  sleep 1
fi

# 3. Launch KIAN.
echo "▸ starting KIAN on ${HOST}:${PORT}…"
KIAN_HOST="$HOST" KIAN_PORT="$PORT" .venv/bin/python -m interfaces.server >logs/server.log 2>&1 &
SERVER_PID=$!

for i in $(seq 1 40); do
  if curl -s "${URL}/health" >/dev/null 2>&1; then
    echo "✓ KIAN is live at ${URL}"
    [ "${KIAN_NO_OPEN:-}" = "1" ] || open "$URL" 2>/dev/null || true
    echo "  logs: tail -f logs/server.log   ·   stop: Ctrl-C"
    wait $SERVER_PID
    exit 0
  fi
  sleep 0.5
done

echo "✗ KIAN didn't come up — check logs/server.log"
kill $SERVER_PID 2>/dev/null || true
exit 1
