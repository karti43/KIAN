#!/usr/bin/env bash
# KIAN one-time setup. Safe to re-run.
# Run from /Users/you/KIAN with:  bash scripts/setup.sh
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
echo "==> KIAN setup in $ROOT"

# --- 1. Homebrew --------------------------------------------------------
# Always source brew if installed — bash subshells from zsh don't inherit
# the PATH set in ~/.zprofile.
if [[ -x /opt/homebrew/bin/brew ]]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -x /usr/local/bin/brew ]]; then
  eval "$(/usr/local/bin/brew shellenv)"
fi

if ! command -v brew >/dev/null 2>&1; then
  echo "==> Installing Homebrew (you'll be prompted for your Mac password)"
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  if [[ -x /opt/homebrew/bin/brew ]]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  fi
  # Persist to ~/.zprofile
  if [[ -x /opt/homebrew/bin/brew ]] && ! grep -q 'brew shellenv' "$HOME/.zprofile" 2>/dev/null; then
    echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> "$HOME/.zprofile"
  fi
else
  echo "==> Homebrew already installed"
fi

# --- 2. Python 3.12 + Ollama -------------------------------------------
echo "==> Installing python@3.12 and ollama via brew"
brew install python@3.12 ollama || true

# --- 3. Start Ollama in the background ---------------------------------
if ! pgrep -x ollama >/dev/null 2>&1; then
  echo "==> Starting ollama serve in background"
  nohup ollama serve >"$ROOT/logs/ollama.log" 2>&1 &
  sleep 3
else
  echo "==> ollama already running"
fi

# --- 4. Pull models -----------------------------------------------------
echo "==> Pulling models (one-time, sizeable download)"
ollama pull llama3.2:3b
ollama pull qwen2.5:3b-instruct

# --- 5. Python venv + deps ---------------------------------------------
PYBIN="$(brew --prefix)/opt/python@3.12/bin/python3.12"
if [[ ! -x "$PYBIN" ]]; then
  PYBIN="$(command -v python3.12 || command -v python3)"
fi
echo "==> Creating .venv with $PYBIN"
"$PYBIN" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip wheel
python -m pip install -r requirements.txt

# --- 6. Smoke check -----------------------------------------------------
echo "==> Smoke check"
python -c "import yaml, requests, httpx, bs4, numpy, sentence_transformers, rich; print('python deps OK')"
python -c "
import requests
r = requests.get('http://127.0.0.1:11434/api/tags', timeout=5)
r.raise_for_status()
print('ollama OK, models:', [m['name'] for m in r.json().get('models', [])])
"

# --- 7. Pre-warm caches (one-time) -------------------------------------
echo "==> Pre-warming embedder weights (~120 MB into ~/.cache/huggingface)"
export HF_HUB_DISABLE_PROGRESS_BARS=1
export TRANSFORMERS_VERBOSITY=error
python -c "
from sentence_transformers import SentenceTransformer
SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')
print('multilingual embedder ready (supports 50+ languages including Telugu)')
"

echo "==> Pre-warming LLM weights into Ollama"
ollama run llama3.2:3b "ok" >/dev/null 2>&1 || true
ollama run qwen2.5:3b-instruct "ok" >/dev/null 2>&1 || true
echo "models warm"

echo ""
echo "==> Done. Future runs are silent (no downloads). Try it:"
echo "    source .venv/bin/activate"
echo "    python kian.py 'who am I talking to?'"
echo "    # or REPL:"
echo "    python kian.py"
