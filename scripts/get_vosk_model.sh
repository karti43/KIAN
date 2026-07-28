#!/usr/bin/env bash
# Phase 3 voice setup: install vosk/sounddevice + download Vosk small English model (~50 MB).
# Run from /Users/you/KIAN with:  bash scripts/get_vosk_model.sh
set -euo pipefail

# Pick up brew's PATH when invoked from zsh (subshell doesn't read .zprofile)
if [[ -x /opt/homebrew/bin/brew ]]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x /usr/local/bin/brew ]]; then
  eval "$(/usr/local/bin/brew shellenv)"
fi

cd "$(dirname "$0")/.."

# Install voice Python deps into the existing venv
if [[ -d .venv ]]; then
  echo "==> Installing voice Python deps into .venv"
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install -r requirements-voice.txt
else
  echo "!! .venv not found — run scripts/setup.sh first"
  exit 1
fi

mkdir -p models
cd models

if [[ -d vosk-model-small-en-us-0.15 ]]; then
  echo "Vosk model already present."
else
  echo "==> Downloading Vosk small-en-us model (~50 MB)"
  curl -L -o vosk-model-small-en-us-0.15.zip \
    https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
  echo "==> Unzipping"
  unzip -q vosk-model-small-en-us-0.15.zip
  rm vosk-model-small-en-us-0.15.zip
fi

echo "==> Done. Run:  python -m interfaces.voice"
