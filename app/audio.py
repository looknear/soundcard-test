"""Audio core for the 5.1 speaker test: channel table, clip building, playback.

All playback in the app goes through this one module:
  - CHANNELS is the single table of speakers (label, prompt file, target channel).
  - ClipLibrary loads the mono voice prompts once and, for a given output
    format, places each prompt on one channel only (all others silent).
  - Player plays a queue of clips on one output device with QAudioSink.

The output format follows the device's own channel layout. Qt does not
downmix, so a speaker the device does not have is reported as unavailable
instead of being played on the wrong speaker.

QtMultimedia is used for both device listing and playback, so the same code
runs on Linux (PipeWire through its PulseAudio service) and Windows (WASAPI).
"""

from __future__ import annotations

import math
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QTimer, Signal, Slot
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat, QAudioSink, QtAudio

Pos = QAudioFormat.AudioChannelPosition
Config = QAudioFormat.ChannelConfig

# ---- Fixed audio settings -------------------------------------------------

SAMPLE_RATE = 48000      # all clips are built at this rate
GAP_SECONDS = 0.6        # silence after each clip, so prompts do not run together
LFE_FREQ = 50.0          # subwoofer test tone frequency (Hz)
LFE_SECONDS = 2.5        # subwoofer test tone length
LFE_LEVEL = 0.5          # tone amplitude, 0..1 of full scale
FADE_SECONDS = 0.15      # tone fade in/out, avoids clicks


@dataclass(frozen=True)
class Channel:
    """One speaker in the test.

    voice_pos: channel positions that can play the spoken name, in order of
               preference. The first one the device has is used. This lets
               "Rear left" use BackLeft, or SideLeft on devices (common on
               Windows) that describe 5.1 with side speakers.
    tone_pos:  optional positions for a test tone after the voice. Used for
               the subwoofer, which cannot reproduce speech: its name is
               spoken on the center speaker and the tone goes to LFE.
    """

    key: str
    label: str
    prompt_text: str
    voice_pos: tuple[Pos, ...]
    tone_pos: tuple[Pos, ...] = ()

    @property
    def prompt_file(self) -> str:
        return f"{self.key}.wav"


# Test order: clockwise around the listener, subwoofer last.
CHANNELS: list[Channel] = [
    Channel("FL", "Front left", "Front left", (Pos.FrontLeft,)),
    Channel("FC", "Center", "Center", (Pos.FrontCenter,)),
    Channel("FR", "Front right", "Front right", (Pos.FrontRight,)),
    Channel("RR", "Rear right", "Rear right", (Pos.BackRight, Pos.SideRight)),
    Channel("RL", "Rear left", "Rear left", (Pos.BackLeft, Pos.SideLeft)),
    Channel("SUB", "Subwoofer", "Subwoofer", (Pos.FrontCenter,), tone_pos=(Pos.LFE,)),
]
CHANNEL_BY_KEY = {c.key: c for c in CHANNELS}


def resource_dir() -> Path:
    """Folder that holds prompts/. Works from source and from a PyInstaller build."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


PROMPTS_DIR = resource_dir() / "prompts"


def output_format(device: QAudioDevice) -> QAudioFormat:
    """48 kHz 16-bit format with the device's own channel layout."""
    config = device.channelConfiguration()
    if config == Config.ChannelConfigUnknown:
        config = QAudioFormat.defaultChannelConfigForChannelCount(device.maximumChannelCount())
    fmt = QAudioFormat()
    fmt.setSampleRate(SAMPLE_RATE)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    fmt.setChannelConfig(config)
    return fmt


def device_is_surround(device: QAudioDevice) -> bool:
    """True if the device has all six 5.1 channels."""
    fmt = output_format(device)
    return all(_pick(fmt, c.voice_pos + c.tone_pos) is not None for c in CHANNELS)


def _pick(fmt: QAudioFormat, positions: tuple[Pos, ...]) -> Pos | None:
    """First position from `positions` that exists in `fmt`, else None."""
    for pos in positions:
        if fmt.channelOffset(pos) >= 0:
            return pos
    return None


# ---- Clip building --------------------------------------------------------

def _read_prompt(path: Path) -> array:
    """Load a mono 16-bit prompt at SAMPLE_RATE. Other formats are rejected,
    because tools/make_prompts.py always writes this exact format."""
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError(
                f"{path.name}: expected mono 16-bit {SAMPLE_RATE} Hz, "
                "run tools/make_prompts.py again"
            )
        samples = array("h")
        samples.frombytes(w.readframes(w.getnframes()))
    if sys.byteorder == "big":  # WAV data is little-endian
        samples.byteswap()
    return samples


def _tone() -> array:
    """Sine tone for the LFE channel, with short fades at both ends."""
    n = int(SAMPLE_RATE * LFE_SECONDS)
    fade = int(SAMPLE_RATE * FADE_SECONDS)
    peak = LFE_LEVEL * 32767
    out = array("h", bytes(2 * n))
    for i in range(n):
        gain = min(1.0, i / fade, (n - 1 - i) / fade)
        out[i] = int(peak * gain * math.sin(2 * math.pi * LFE_FREQ * i / SAMPLE_RATE))
    return out


def _place(mono: array, pos: Pos, fmt: QAudioFormat) -> bytes:
    """Put a mono signal on one channel of an interleaved buffer in `fmt`,
    then add GAP_SECONDS of silence. All other channels stay silent."""
    ch = fmt.channelCount()
    gap = int(SAMPLE_RATE * GAP_SECONDS)
    frames = array("h", bytes(2 * ch * (len(mono) + gap)))
    offset = fmt.channelOffset(pos)  # Qt defines the interleave order
    frames[offset : offset + ch * len(mono) : ch] = mono
    # array uses native byte order, which is what QAudioSink expects.
    return frames.tobytes()


class ClipLibrary:
    """Mono source audio for every channel, loaded once at start.

    build(fmt) returns the ready-to-play clips for one output format:
    {key: [voice_pcm, (tone_pcm)]} for every channel the format can play.
    Channels the format lacks are left out.
    """

    def __init__(self, prompts_dir: Path = PROMPTS_DIR):
        self._voices: dict[str, array] = {}
        for c in CHANNELS:
            path = prompts_dir / c.prompt_file
            if not path.exists():
                raise FileNotFoundError(
                    f"Missing prompt {path}. Run: python -m tools.make_prompts"
                )
            self._voices[c.key] = _read_prompt(path)
        self._tone = _tone()

    def build(self, fmt: QAudioFormat) -> dict[str, list[bytes]]:
        clips: dict[str, list[bytes]] = {}
        for c in CHANNELS:
            voice_pos = _pick(fmt, c.voice_pos)
            tone_pos = _pick(fmt, c.tone_pos) if c.tone_pos else None
            if voice_pos is None or (c.tone_pos and tone_pos is None):
                continue  # device does not have this speaker
            parts = [_place(self._voices[c.key], voice_pos, fmt)]
            if tone_pos is not None:
                parts.append(_place(self._tone, tone_pos, fmt))
            clips[c.key] = parts
        return clips


# ---- Playback -------------------------------------------------------------

class Player(QObject):
    """Plays a queue of channel clips on one device.

    play(keys, repeats) builds the queue: each key is played `repeats` times
    before moving to the next key. When the queue ends, it starts again if
    `loop` is True (checked at the end, so the user can toggle it live),
    otherwise `finished` is emitted. stop() ends playback at once.
    """

    channelStarted = Signal(str, int, int)   # key, repeat number (1-based), total
    finished = Signal()
    error = Signal(str)

    def __init__(self, library: ClipLibrary, parent: QObject | None = None):
        super().__init__(parent)
        self._lib = library
        self._device: QAudioDevice | None = None
        self._sink: QAudioSink | None = None
        self._clips: dict[str, list[bytes]] = {}
        self._buffer: QBuffer | None = None
        self._queue: list[tuple[str, int, int, bytes]] = []
        self._index = 0
        self._playing = False
        self.loop = False

    # -- device --

    def set_device(self, device: QAudioDevice) -> None:
        """Select the output device and build clips for its channel layout.
        Stops any playback on the old device."""
        self.stop()
        if self._sink is not None:
            self._sink.deleteLater()
            self._sink = None
        self._device = device
        fmt = output_format(device)
        if device.isFormatSupported(fmt):
            self._clips = self._lib.build(fmt)
            self._sink = QAudioSink(device, fmt, self)
            self._sink.stateChanged.connect(self._on_state)
        else:
            self._clips = {}

    def device(self) -> QAudioDevice | None:
        return self._device

    def available_keys(self) -> list[str]:
        """Channels the current device can play, in test order."""
        return [c.key for c in CHANNELS if c.key in self._clips]

    def is_playing(self) -> bool:
        return self._playing

    # -- control --

    def play(self, keys: list[str], repeats: int) -> None:
        """Start playing the given channels from the beginning.
        Keys the device cannot play are skipped."""
        keys = [k for k in keys if k in self._clips]
        if self._sink is None or not keys:
            self.error.emit("This output cannot play these channels")
            return
        # Replace any current playback without emitting `finished`,
        # because playback continues with the new queue.
        self._halt()
        self._queue = [
            (key, n, repeats, pcm)
            for key in keys
            for n in range(1, repeats + 1)
            for pcm in self._clips[key]
        ]
        self._index = 0
        self._playing = True
        self._start_current()

    def stop(self) -> None:
        """Stop at once and emit `finished`. Safe to call when nothing is playing."""
        was_playing = self._playing
        self._halt()
        if was_playing:
            self.finished.emit()

    # -- internals --

    def _halt(self) -> None:
        """Stop the sink and drop the buffer, without any signal."""
        self._playing = False
        if self._sink is not None:
            self._sink.stop()
        self._close_buffer()

    def _start_current(self) -> None:
        key, n, total, pcm = self._queue[self._index]
        # Only announce a channel on its first clip (voice), not on the tone.
        prev = self._queue[self._index - 1] if self._index > 0 else None
        if prev is None or prev[:2] != (key, n):
            self.channelStarted.emit(key, n, total)
        self._close_buffer()
        self._buffer = QBuffer(self)
        self._buffer.setData(QByteArray(pcm))
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._sink.start(self._buffer)
        # A failed start may already have been reported by _on_state;
        # only report it here if playback is still marked as running.
        if self._playing and self._sink.error() != QtAudio.Error.NoError:
            self._fail(f"Could not open the device ({self._sink.error().name})")

    @Slot()
    def _on_state(self) -> None:
        # Slot without parameters: Qt allows a slot to take fewer arguments
        # than the signal. PySide 6.12 cannot convert the signal's
        # QAudio::State argument, so the state is read from the sink, which
        # also keeps every comparison on the QtAudio enum type.
        if not self._playing:
            return
        state = self._sink.state()
        if state == QtAudio.State.IdleState:
            # Pull mode: Idle means the whole buffer was consumed. The clip
            # ends with silence, so stopping now does not cut audible sound.
            # Move on in the next event loop turn, outside this signal handler.
            QTimer.singleShot(0, self._advance)
        elif state == QtAudio.State.StoppedState and self._sink.error() != QtAudio.Error.NoError:
            self._fail(f"Playback error ({self._sink.error().name})")

    def _advance(self) -> None:
        if not self._playing:
            return
        self._sink.stop()
        self._index += 1
        if self._index >= len(self._queue):
            if not self.loop:
                self.stop()
                return
            self._index = 0
        self._start_current()

    def _fail(self, message: str) -> None:
        self.stop()
        self.error.emit(message)

    def _close_buffer(self) -> None:
        if self._buffer is not None:
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
