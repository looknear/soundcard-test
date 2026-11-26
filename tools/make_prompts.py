"""Build the voice prompt files in prompts/ (developer tool, Linux).

Run from the project root:
    .venv/bin/python -m tools.make_prompts

For every channel in app.audio.CHANNELS it speaks prompt_text with espeak-ng,
then ffmpeg normalizes the loudness and writes mono 16-bit WAV at the app's
sample rate. The app loads these files as they are, so it needs no TTS engine
at runtime (this is what lets the same prompts work on Windows).
To use a better voice later, replace the files with any recording in the
same format (mono, 16-bit, 48 kHz) and the same names.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from app.audio import CHANNELS, PROMPTS_DIR, SAMPLE_RATE

VOICE = "en-us"
SPEED = 150  # words per minute


def main() -> int:
    # --if-missing: do nothing when every prompt already exists (used by run.sh)
    if "--if-missing" in sys.argv[1:]:
        if all((PROMPTS_DIR / c.prompt_file).exists() for c in CHANNELS):
            return 0
        print("Building voice prompts...")

    for tool in ("espeak-ng", "ffmpeg"):
        if shutil.which(tool) is None:
            print(f"Error: '{tool}' is not installed", file=sys.stderr)
            return 1

    PROMPTS_DIR.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "tts.wav"
        for c in CHANNELS:
            out = PROMPTS_DIR / c.prompt_file
            # 1. Text to speech (espeak-ng writes 22 kHz mono)
            subprocess.run(
                ["espeak-ng", "-v", VOICE, "-s", str(SPEED), "-w", str(raw), c.prompt_text],
                check=True,
            )
            # 2. Even loudness across prompts, then the exact app format
            subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-y", "-i", str(raw),
                 "-af", f"loudnorm=I=-16:TP=-1.5,aresample={SAMPLE_RATE}",
                 "-ac", "1", "-c:a", "pcm_s16le", str(out)],
                check=True,
            )
            print(f"  {out.relative_to(PROMPTS_DIR.parent)}  \"{c.prompt_text}\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
