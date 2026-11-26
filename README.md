# 5.1 Speaker Test

Desktop app that tests each speaker of a 5.1 system with voice prompts.
Python + PySide6 (Qt 6). Runs on Linux and Windows.

## Use

1. **Sound card** - choose the output. USB cards appear when plugged in.
   If the output is not 5.1, only the speakers it has can be tested.
   Switch the card to a 5.1 (surround) profile in your sound settings, then press Refresh.
2. **Settings** - how many times each voice prompt plays.
3. **Test**
   - Click a speaker to play only that channel.
   - Start plays all speakers in order.
   - Loop repeats until Stop (works for Start and for a single speaker).
   - The speaker that is playing is highlighted.

The subwoofer cannot play speech, so the center speaker says "Subwoofer",
then a 50 Hz tone plays on the LFE channel.

## Run on Linux

```bash
./run.sh
```

The first run creates `.venv` and installs the dependencies. Later runs start the app directly.

## Voice prompts

`prompts/*.wav` are mono, 16-bit, 48 kHz. They are made with espeak-ng:

```bash
.venv/bin/python -m tools.make_prompts    # needs espeak-ng and ffmpeg
```

To use better voices, replace the files with recordings in the same format and names.

## Build for Windows

Run on a Windows machine (PyInstaller does not cross-compile):

```bat
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt pyinstaller
.venv\Scripts\pyinstaller --windowed --name "Speaker Test" --add-data "prompts;prompts" run.py
```

The app is in `dist\Speaker Test\`.

## Files

| Path | Purpose |
|---|---|
| `run.py` | Entry point |
| `app/audio.py` | Channel table, clip building, player (all audio goes through here) |
| `app/window.py` | Main window (the 3 steps) |
| `tools/make_prompts.py` | Builds `prompts/*.wav` |
| `test-51.sh` | Older command-line version (Linux, PipeWire only) |
