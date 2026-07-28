#!/usr/bin/env bash
# Install selenium for the forms agent. ~10 MB pip install.
# Selenium Manager (built into 4.6+) handles ChromeDriver download on first run.
# Requires: Google Chrome installed on your Mac (you already have it).
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -d .venv ]]; then
  echo "!! .venv not found — run scripts/setup.sh first"
  exit 1
fi

echo "==> Installing selenium into .venv (one-time)"
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -r requirements-forms.txt

# Seed a resume template if none exists
if [[ ! -f data/resume.json ]]; then
  mkdir -p data
  if [[ -f data/resume.example.json ]]; then
    cp data/resume.example.json data/resume.json
    echo "==> Seeded data/resume.json from the template — edit it in VSCode"
  fi
fi

echo ""
echo "==> Done. Edit your resume:  open -a 'Visual Studio Code' data/resume.json"
echo "    Then try:  python kian.py 'fill the form at https://httpbin.org/forms/post'"
