from __future__ import annotations

"""Voice input via Vosk small English model. Phase 3.

Run:  python -m interfaces.voice
Listens on the default mic, transcribes each utterance, sends to KIAN.
"""

import json
import queue
import sys
from pathlib import Path

from orchestrator.core import Orchestrator, load_config

MODEL_DIR = Path.home() / "KIAN" / "models" / "vosk-model-small-en-us-0.15"


def run() -> int:
    try:
        import sounddevice as sd
        import vosk
    except ImportError as e:
        print(f"missing dependency: {e}. Install with: pip install vosk sounddevice", file=sys.stderr)
        return 1

    if not MODEL_DIR.exists():
        print(
            f"Vosk model not found at {MODEL_DIR}\n"
            "Download from https://alphacephei.com/vosk/models and unzip there.",
            file=sys.stderr,
        )
        return 1

    cfg = load_config()
    orch = Orchestrator(cfg)
    model = vosk.Model(str(MODEL_DIR))
    rec = vosk.KaldiRecognizer(model, 16000)
    q: queue.Queue = queue.Queue()

    def callback(indata, frames, time_info, status):
        if status:
            print(status, file=sys.stderr)
        q.put(bytes(indata))

    print("KIAN voice ready. Speak. Ctrl-C to stop.")
    with sd.RawInputStream(samplerate=16000, blocksize=8000, dtype="int16", channels=1, callback=callback):
        try:
            while True:
                data = q.get()
                if rec.AcceptWaveform(data):
                    result = json.loads(rec.Result())
                    text = result.get("text", "").strip()
                    if not text:
                        continue
                    print(f"\nyou> {text}")
                    reply = orch.handle(text)
                    print(f"kian ({reply['route']})> {reply['answer']}\n")
        except KeyboardInterrupt:
            print("\nbye")
            return 0


if __name__ == "__main__":
    sys.exit(run())
