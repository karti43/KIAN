#!/usr/bin/env bash
# Install the daily 9am smoke launchd job.
# Re-run anytime to update / reinstall.
set -euo pipefail

# Pick up brew PATH when invoked from zsh subshell
if [[ -x /opt/homebrew/bin/brew ]]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x /usr/local/bin/brew ]]; then
  eval "$(/usr/local/bin/brew shellenv)"
fi

LABEL="com.kian.daily-smoke"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="$HOME/KIAN/logs"
mkdir -p "$LOG_DIR"
mkdir -p "$HOME/Library/LaunchAgents"

# Unload prior version if present (load isn't idempotent)
launchctl unload "$PLIST" 2>/dev/null || true

cat > "$PLIST" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.kian.daily-smoke</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Users/you/KIAN/.venv/bin/python</string>
        <string>/Users/you/KIAN/kian.py</string>
        <string>smoke</string>
    </array>
    <key>WorkingDirectory</key><string>/Users/you/KIAN</string>
    <key>StandardOutPath</key><string>/Users/you/KIAN/logs/daily-smoke.log</string>
    <key>StandardErrorPath</key><string>/Users/you/KIAN/logs/daily-smoke.err</string>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key><integer>9</integer>
        <key>Minute</key><integer>0</integer>
    </dict>
    <key>RunAtLoad</key><false/>
</dict>
</plist>
EOF

launchctl load "$PLIST"
echo "==> Installed daily 9:00am smoke at $PLIST"
echo "    Next run: tomorrow 09:00. Logs: $LOG_DIR/daily-smoke.log"
echo "    To remove:  launchctl unload $PLIST && rm $PLIST"
