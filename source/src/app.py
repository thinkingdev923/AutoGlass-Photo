"""Starts Autoglass Photo Sorter: the shop password first, then the main window.
The Windows launcher runs this module with "python -m app"."""
import logging
import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication


def main():
    logging.basicConfig(format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("photosorter.review").setLevel(logging.INFO)
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Autoglass.PhotoSorter")
    QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    from security.unlock_dialog import unlock
    if not unlock():
        sys.exit(0)
    from sorter.window import Window
    win = Window()
    win.showNormal()
    win.raise_()
    win.activateWindow()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
