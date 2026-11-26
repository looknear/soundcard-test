"""Main window of the 5.1 speaker test.

The window follows three steps, top to bottom:
  1. Sound card  - pick the output device (list updates on USB plug/unplug).
  2. Settings    - how many times each voice prompt plays.
  3. Test        - Start / Stop / Loop, and one button per speaker to play
                   that channel alone. The speaker that is playing is highlighted.

All sound goes through the single Player from app.audio; the window only
tells it what to play and reacts to its signals.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from PySide6.QtMultimedia import QAudioDevice, QMediaDevices

from app.audio import CHANNEL_BY_KEY, CHANNELS, ClipLibrary, Player, device_is_surround

# Grid position of each speaker button, as seen from above with the
# screen at the front. The listener sits in the middle.
SPEAKER_GRID = {
    "FL": (0, 0), "FC": (0, 1), "FR": (0, 2),
    "SUB": (1, 2),
    "RL": (2, 0), "RR": (2, 2),
}

STYLE = """
/* Open combo lists below the box, not centered on the current item */
QComboBox { combobox-popup: 0; }
QPushButton[speaker="true"] {
    min-width: 110px; min-height: 64px; font-size: 14px; border-radius: 8px;
    border: 2px solid palette(mid); background: palette(button);
}
QPushButton[speaker="true"]:hover { border-color: palette(highlight); }
QPushButton[speaker="true"][active="true"] {
    background: palette(highlight); color: palette(highlighted-text);
    border-color: palette(highlight);
}
QLabel#warning { color: #c46a00; }
"""


class MainWindow(QMainWindow):
    def __init__(self, library: ClipLibrary):
        super().__init__()
        self.setWindowTitle("5.1 Speaker Test")
        self.setStyleSheet(STYLE)

        self._media = QMediaDevices(self)
        self._player = Player(library, self)
        self._speaker_buttons: dict[str, QPushButton] = {}

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.addWidget(self._build_device_step())
        layout.addWidget(self._build_settings_step())
        layout.addWidget(self._build_test_step())
        self.setCentralWidget(root)

        # Player events drive the UI state
        self._player.channelStarted.connect(self._on_channel_started)
        self._player.finished.connect(self._on_finished)
        self._player.error.connect(self._on_error)
        # Re-list devices when a card is added or removed (USB hotplug)
        self._media.audioOutputsChanged.connect(self._refresh_devices)

        self._refresh_devices()
        self._set_playing(False)

    # ---- Step 1: sound card ----------------------------------------------

    def _build_device_step(self) -> QGroupBox:
        box = QGroupBox("1. Sound card")
        v = QVBoxLayout(box)

        row = QHBoxLayout()
        self._device_combo = QComboBox()
        self._device_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._device_combo.currentIndexChanged.connect(self._on_device_selected)
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.clicked.connect(self._refresh_devices)
        row.addWidget(self._device_combo, 1)
        row.addWidget(self._refresh_btn)
        v.addLayout(row)

        self._device_info = QLabel()
        self._device_warning = QLabel()
        self._device_warning.setObjectName("warning")
        self._device_warning.setWordWrap(True)
        v.addWidget(self._device_info)
        v.addWidget(self._device_warning)
        return box

    def _refresh_devices(self) -> None:
        """Fill the device list, keeping the current choice if it still exists."""
        current = self._player.device()
        current_id = current.id() if current is not None else None
        devices = QMediaDevices.audioOutputs()

        # If the device in use was unplugged, stop playback first.
        if current_id is not None and all(d.id() != current_id for d in devices):
            self._player.stop()
            current_id = None

        self._device_combo.blockSignals(True)
        self._device_combo.clear()
        select = 0
        for i, dev in enumerate(devices):
            name = dev.description() + ("  (default)" if dev.isDefault() else "")
            self._device_combo.addItem(name, dev)
            if dev.id() == current_id or (current_id is None and dev.isDefault()):
                select = i
        self._device_combo.blockSignals(False)

        if devices:
            self._device_combo.setCurrentIndex(select)
            self._on_device_selected(select)
        else:
            self._device_info.setText("No output devices found.")
            self._device_warning.clear()

    def _on_device_selected(self, index: int) -> None:
        dev: QAudioDevice | None = self._device_combo.itemData(index)
        if dev is None:
            return
        # Re-open the device if it is a new one, or if its layout changed
        # (for example the card was switched to a 5.1 profile, then Refresh).
        cur = self._player.device()
        if (cur is None or cur.id() != dev.id()
                or cur.channelConfiguration() != dev.channelConfiguration()):
            self._player.set_device(dev)

        # Only speakers this output really has can be played.
        available = self._player.available_keys()
        for key, btn in self._speaker_buttons.items():
            btn.setEnabled(key in available)
        self._start_btn.setEnabled(bool(available))

        self._device_info.setText(f"Channels: {dev.maximumChannelCount()}")
        if device_is_surround(dev):
            self._device_warning.clear()
        elif available:
            names = ", ".join(CHANNEL_BY_KEY[k].label for k in available)
            self._device_warning.setText(
                f"This output is not 5.1. Only these speakers can be tested: {names}. "
                "To test all speakers, switch the card to a 5.1 (surround) "
                "profile in your sound settings, then press Refresh."
            )
        else:
            self._device_warning.setText("This output cannot play the test format.")

    # ---- Step 2: settings ------------------------------------------------

    def _build_settings_step(self) -> QGroupBox:
        box = QGroupBox("2. Settings")
        row = QHBoxLayout(box)
        row.addWidget(QLabel("Play each prompt"))
        self._repeats = QSpinBox()
        self._repeats.setRange(1, 10)
        self._repeats.setValue(1)
        self._repeats.setSuffix(" time(s)")
        row.addWidget(self._repeats)
        row.addStretch(1)
        return box

    # ---- Step 3: test ----------------------------------------------------

    def _build_test_step(self) -> QGroupBox:
        box = QGroupBox("3. Test")
        v = QVBoxLayout(box)

        # Speaker layout: click a speaker to play only that channel
        grid = QGridLayout()
        grid.setSpacing(12)
        for c in CHANNELS:
            btn = QPushButton(c.label)
            btn.setProperty("speaker", True)
            btn.setProperty("active", False)
            btn.setToolTip(f"Play {c.label} only")
            btn.clicked.connect(lambda _=False, key=c.key: self._play([key]))
            grid.addWidget(btn, *SPEAKER_GRID[c.key])
            self._speaker_buttons[c.key] = btn
        listener = QLabel("You")
        listener.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(listener, 1, 1)
        v.addLayout(grid)

        # Transport controls
        controls = QHBoxLayout()
        self._start_btn = QPushButton("Start")
        # Start plays every speaker the device has, in test order
        self._start_btn.clicked.connect(lambda: self._play(self._player.available_keys()))
        self._stop_btn = QPushButton("Stop")
        self._stop_btn.clicked.connect(self._player.stop)
        self._loop_box = QCheckBox("Loop")
        # Loop is read by the player at the end of each round, so it can be
        # switched on or off while playing.
        self._loop_box.toggled.connect(lambda on: setattr(self._player, "loop", on))
        controls.addWidget(self._start_btn)
        controls.addWidget(self._stop_btn)
        controls.addWidget(self._loop_box)
        controls.addStretch(1)
        v.addLayout(controls)

        self._status = QLabel("Ready")
        v.addWidget(self._status)
        return box

    def _play(self, keys: list[str]) -> None:
        """Single entry point for Start and the speaker buttons."""
        self._player.loop = self._loop_box.isChecked()
        self._set_playing(True)
        self._player.play(keys, self._repeats.value())

    # ---- Player events ---------------------------------------------------

    def _on_channel_started(self, key: str, n: int, total: int) -> None:
        self._highlight(key)
        label = CHANNEL_BY_KEY[key].label
        self._status.setText(f"Playing: {label}" + (f"  ({n} of {total})" if total > 1 else ""))

    def _on_finished(self) -> None:
        self._set_playing(False)
        self._status.setText("Stopped")

    def _on_error(self, message: str) -> None:
        self._set_playing(False)
        self._status.setText(message)
        QMessageBox.warning(self, "Playback error", message)

    # ---- UI state --------------------------------------------------------

    def _set_playing(self, playing: bool) -> None:
        # Device change is blocked during playback; Stop first.
        self._device_combo.setEnabled(not playing)
        self._refresh_btn.setEnabled(not playing)
        self._stop_btn.setEnabled(playing)
        if not playing:
            self._highlight(None)

    def _highlight(self, key: str | None) -> None:
        for k, btn in self._speaker_buttons.items():
            btn.setProperty("active", k == key)
            # Re-apply the style sheet so the [active] rule takes effect
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def closeEvent(self, event) -> None:
        self._player.stop()
        super().closeEvent(event)
