#!/usr/bin/env python3
"""KIAN — local personal AI agent. Entry point."""
import os
import sys
from pathlib import Path

# Anchor the process to the KIAN directory so relative paths in config.yaml
# (data/kian.db, logs/, etc.) work regardless of where you ran `kian` from.
_ROOT = Path(__file__).resolve().parent
os.chdir(_ROOT)
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from interfaces.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
