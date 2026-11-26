"""Entry point for the 5.1 speaker test (used from source and by PyInstaller)."""

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app.audio import ClipLibrary
from app.window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("5.1 Speaker Test")

    # Build all clips once at start. A missing or wrong prompt file is a
    # setup error, so show it and exit instead of starting a broken window.
    try:
        library = ClipLibrary()
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, "5.1 Speaker Test", str(exc))
        return 1

    window = MainWindow(library)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
