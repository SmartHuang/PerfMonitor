import logging
import time

from PyQt6.QtCore import QThread, pyqtSignal

log = logging.getLogger(__name__)

from core.android.adb import ADB
from core.android.collectors.battery import BatteryCollector
from core.android.collectors.cpu import CPUCollector
from core.android.collectors.fps import FPSCollector
from core.android.collectors.gpu import GPUCollector
from core.android.collectors.memory import MemoryCollector


class PerfSession(QThread):
    data_updated   = pyqtSignal(dict)
    error_occurred = pyqtSignal(str)
    status_changed = pyqtSignal(str)

    INTERVAL = 1.0   # seconds between samples

    def __init__(self, device_serial: str, package: str):
        super().__init__()
        self.device_serial = device_serial
        self.package       = package
        self._running      = False

    def stop(self):
        self._running = False
        self.wait(4000)

    def run(self):
        self._running = True
        adb = ADB(self.device_serial)

        self.status_changed.emit(f"Finding process: {self.package} …")
        pid = adb.get_pid(self.package)
        if not pid:
            self.error_occurred.emit(
                f"Process '{self.package}' not found on device.\n\n"
                "Make sure the app is running before starting the session."
            )
            return

        self.status_changed.emit(
            f"Monitoring  {self.package}  (PID {pid})"
        )

        collectors = {
            "fps":     FPSCollector(adb, self.package),
            "cpu":     CPUCollector(adb, pid),
            "memory":  MemoryCollector(adb, self.package),
            "gpu":     GPUCollector(adb),
            "battery": BatteryCollector(adb),
        }

        fps_source = None

        while self._running:
            t0       = time.time()
            snapshot = {"ts": t0}

            for name, col in collectors.items():
                try:
                    snapshot.update(col.collect())
                except Exception:
                    # single collector failure is non-fatal, but never silent
                    log.exception("collector %s failed", name)

            # Surface which FPS backend is in use so a wrong/missing layer is
            # visible in the status bar instead of showing up as a silent 0.
            src = collectors["fps"].source
            if src != fps_source:
                fps_source = src
                self.status_changed.emit(
                    f"Monitoring  {self.package}  (PID {pid})  [fps: {src}]"
                )

            self.data_updated.emit(snapshot)

            elapsed = time.time() - t0
            sleep_s = self.INTERVAL - elapsed
            if sleep_s > 0:
                time.sleep(sleep_s)
