#!/bin/bash
# Double-click this to start KIAN's web app and open it in your browser.
cd "$(dirname "$0")"

# Pick up brew PATH (for ollama) when launched from Finder
[ -x /opt/homebrew/bin/brew ] && eval "$(/opt/homebrew/bin/brew shellenv)"

# Start Ollama in the background if not already running
if ! curl -s http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  echo "Starting Ollama…"
  (ollama serve >/dev/null 2>&1 &)
  sleep 3
fi

PORT=8765
URL="http://127.0.0.1:${PORT}"

# Start KIAN server in background, open browser when it's up
echo "Starting KIAN…"
.venv/bin/python -m interfaces.server >logs/server.log 2>&1 &
SERVER_PID=$!

# Wait for server, then open browser
for i in $(seq 1 20); do
  if curl -s "${URL}/health" >/dev/null 2>&1; then
    open "$URL"
    echo "KIAN is running at ${URL}"
    echo "Close this window or press Ctrl-C to stop."
    wait $SERVER_PID
    exit 0
  fi
  sleep 0.5
done

echo "KIAN didn't start — check logs/server.log"
