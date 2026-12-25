"""Starts the Qt application: one process, one instance (a lock file), the edge pill as the first window, and the voice loop in the background."""
import os
import signal
import sys

from PyQt6.QtCore import QLockFile, QTimer
from PyQt6.QtWidgets import QApplication

from .. import platform
from ..actions import events
from ..core import config


def run(make, with_core=True):
    """Build the first window with make(), start the voice loop and run until quit_all. Returns only through os._exit."""
    os.environ.setdefault("QT_LOGGING_RULES", "qt.text.font.db=false")
    if platform.name() == "linux":
        # Niri is a Wayland compositor: run Qt natively so the scale, transparency and geometry are real.
        # XWayland (xcb) would render at 1x and let the compositor tile the pill like any other window.
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("JARVIS_X11"):
            os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
        else:
            os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    lock = QLockFile(str(platform.lock_dir() / f"jarvis_ui{'_' + config.PROFILE if config.PROFILE else ''}.lock"))
    if not lock.tryLock(100):
        print("Jarvis is already running.")
        return
    app = QApplication(sys.argv)
    app.setApplicationName("Jarvis")
    app.setQuitOnLastWindowClosed(False)
    win = make()
    getattr(win, "present", win.show)()
    events.emit("sys", "Say " + config.wake_label().title() + ", or open the main window with the gear. Quit from the pill's menu stops everything.")
    from . import ui
    if with_core:
        ui.start_core()
    # Install the quit handlers only after `ui` is fully imported: the handler imports it, and a signal
    # during startup would otherwise catch a half-initialized module with no shutdown_all.
    signal.signal(signal.SIGTERM, lambda *a: win.quit_all())
    signal.signal(signal.SIGINT, lambda *a: win.quit_all())
    stop_after = config.safe_int("JARVIS_EXIT_AFTER_MS", 0, 0, 600000)  # lets a check start the real application and see it quit by itself
    if stop_after:
        QTimer.singleShot(stop_after, win.quit_all)
    ticker = QTimer()
    ticker.timeout.connect(lambda: None)
    ticker.start(500)
    code = app.exec()
    win.quit_all(exit_process=False)
    os._exit(code)
