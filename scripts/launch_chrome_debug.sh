#!/usr/bin/env bash
# Launch Chrome in a dedicated KIAN-controlled profile with CDP enabled.
#
# Why a dedicated profile?
#   Chrome 136+ (mid-2025) silently ignores --remote-debugging-port unless
#   --user-data-dir points to a non-default directory. This is a security
#   hardening: it prevents malicious sites from connecting to your main
#   profile's CDP and exfiltrating cookies.
#
# Trade-off: the KIAN profile is separate from your regular Chrome. You'll
# log in to LinkedIn / Gmail / Indeed ONCE in the KIAN profile, then it
# persists across runs. Your normal Chrome is untouched.
set -euo pipefail

PORT="${KIAN_CDP_PORT:-9222}"
PROFILE_DIR="${KIAN_PROFILE_DIR:-$HOME/Library/Application Support/Google/Chrome-KIAN}"
CHROME_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

if [[ ! -x "$CHROME_BIN" ]]; then
  echo "!! Chrome not found at $CHROME_BIN"
  exit 1
fi

mkdir -p "$PROFILE_DIR"

# If KIAN's profile is already running with the right CDP port, no need to relaunch.
if curl -s "http://localhost:$PORT/json/version" >/dev/null 2>&1; then
  VERSION=$(curl -s "http://localhost:$PORT/json/version" | grep -o '"Browser":"[^"]*"' | head -1)
  echo "==> Already up. $VERSION on port $PORT."
  exit 0
fi

# Kill any *existing* KIAN-profile Chrome that's stuck without CDP
pkill -f "Chrome-KIAN" 2>/dev/null || true
sleep 1

echo "==> Launching Chrome with KIAN profile + CDP on port $PORT..."
echo "    Profile dir: $PROFILE_DIR"
echo "    (Your regular Chrome profile is NOT touched.)"

nohup "$CHROME_BIN" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE_DIR" \
  --no-first-run \
  --no-default-browser-check \
  --new-window "https://google.com" \
  >/dev/null 2>&1 &

# Probe via HTTP — Chrome opens CDP after profile loads
for i in $(seq 1 30); do
  if curl -s "http://localhost:$PORT/json/version" >/dev/null 2>&1; then
    VERSION=$(curl -s "http://localhost:$PORT/json/version" | grep -o '"Browser":"[^"]*"' | head -1)
    echo ""
    echo "==> Ready. $VERSION on port $PORT."
    echo ""
    echo "    FIRST RUN: log into the sites you'll apply through:"
    echo "      • linkedin.com"
    echo "      • indeed.com"
    echo "      • mail.google.com  (for email_draft)"
    echo "      • greenhouse.io / lever.co (per-company portals if you use them)"
    echo ""
    echo "    These logins persist in the KIAN profile across runs."
    echo "    Your regular Chrome stays untouched."
    exit 0
  fi
  sleep 0.5
done

echo ""
echo "!! Port $PORT never opened. Diagnostics:"
echo "   1. curl http://localhost:$PORT/json/version  → if it returns JSON, CDP IS up"
echo "   2. lsof -i :$PORT  → should show 'Google Chrome' listening"
echo "   3. ls '$PROFILE_DIR'  → should have files; if empty, profile didn't init"
exit 1
