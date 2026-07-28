#!/usr/bin/env bash
# Pull the 7B planner used for Telugu auto-swap.
# Cost: ~4.5 GB on disk. RAM cost is zero in steady-state because
# config.yaml sets telugu_keep_alive: "0s" — the model loads on Telugu
# turns and unloads immediately after.
set -euo pipefail

# When invoked from zsh, this bash subshell doesn't read .zprofile, so brew's
# PATH isn't inherited. Source it explicitly if brew is installed.
if [[ -x /opt/homebrew/bin/brew ]]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x /usr/local/bin/brew ]]; then
  eval "$(/usr/local/bin/brew shellenv)"
fi

if ! command -v ollama >/dev/null 2>&1; then
  echo "ollama not found on PATH. If you installed it via brew, ensure"
  echo "brew is at /opt/homebrew/bin or /usr/local/bin, then re-run."
  echo "Otherwise: bash scripts/setup.sh"
  exit 1
fi

echo "==> Pulling qwen2.5:7b-instruct (~4.5 GB, one-time)"
ollama pull qwen2.5:7b-instruct

echo ""
echo "==> Done. Telugu auto-swap is now active."
echo "    Try:  python kian.py 'ela unav'"
echo ""
echo "    RAM impact at rest: 0 bytes (model auto-unloads after each Telugu turn)"
echo "    Latency per Telugu turn: +~5s for model load each time"
echo "    To keep it warm between turns (faster, but 4.5 GB resident for 5 min):"
echo "      edit config.yaml -> telugu_keep_alive: \"5m\""
