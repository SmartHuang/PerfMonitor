from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from core.android.adb import ADB
from core.device_manager import list_android_devices
from core.session import PerfSession
from storage.db import RecordingSession
from ui.widgets.chart_panel import ChartPanel
from ui.widgets.stats_bar import StatsBar

_BTN_START = """
    QPushButton {
        background: #238636; color: white;
        border: none; border-radius: 4px;
        padding: 6px 14px; font-weight: bold;
    }
    QPushButton:hover  { background: #2ea043; }
    QPushButton:disabled { background: #21262d; color: #484f58; }
"""
_BTN_STOP = """
    QPushButton {
        background: #b62324; color: white;
        border: none; border-radius: 4px;
        padding: 6px 14px; font-weight: bold;
    }
    QPushButton:hover { background: #cf2323; }
"""
_BTN_PLAIN = """
    QPushButton {
        background: #21262d; color: #c9d1d9;
        border: 1px solid #30363d; border-radius: 4px;
        padding: 5px 10px;
    }
    QPushButton:hover { background: #30363d; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PerfMonitor  –  Android Performance Tool")
        self.setMinimumSize(960, 820)

        self._session:    PerfSession | None    = None
        self._db_session: RecordingSession | None = None
        self._adb:        ADB | None            = None

        self._build_ui()
        self._refresh_devices()

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        vbox = QVBoxLayout(root)
        vbox.setSpacing(8)
        vbox.setContentsMargins(12, 10, 12, 10)

        vbox.addWidget(self._build_toolbar())
        vbox.addWidget(self._hline())

        self._stats = StatsBar()
        vbox.addWidget(self._stats)
        vbox.addWidget(self._hline())

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; }")
        self._charts = ChartPanel()
        scroll.setWidget(self._charts)
        vbox.addWidget(scroll, stretch=1)

        sb = QStatusBar()
        sb.setStyleSheet("color: #8b949e; font-size: 10px;")
        self.setStatusBar(sb)
        self._status = sb

    def _build_toolbar(self) -> QWidget:
        bar = QWidget()
        hbox = QHBoxLayout(bar)
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(8)

        # --- Device ---
        hbox.addWidget(QLabel("Device:"))
        self._dev_combo = QComboBox()
        self._dev_combo.setMinimumWidth(210)
        self._dev_combo.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self._dev_combo.currentIndexChanged.connect(self._on_device_changed)
        hbox.addWidget(self._dev_combo)

        refresh_btn = QPushButton("↻")
        refresh_btn.setFixedWidth(30)
        refresh_btn.setStyleSheet(_BTN_PLAIN)
        refresh_btn.setToolTip("Refresh device list")
        refresh_btn.clicked.connect(self._refresh_devices)
        hbox.addWidget(refresh_btn)

        hbox.addWidget(self._vline())

        # --- App ---
        hbox.addWidget(QLabel("App:"))
        self._app_combo = QComboBox()
        self._app_combo.setMinimumWidth(290)
        self._app_combo.setEditable(True)
        self._app_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        hbox.addWidget(self._app_combo)

        reload_apps = QPushButton("↻ Apps")
        reload_apps.setStyleSheet(_BTN_PLAIN)
        reload_apps.setToolTip("Reload running app list")
        reload_apps.clicked.connect(self._refresh_apps)
        hbox.addWidget(reload_apps)

        fg_btn = QPushButton("⊙ Foreground")
        fg_btn.setStyleSheet(_BTN_PLAIN)
        fg_btn.setToolTip("Auto-detect the app currently in foreground")
        fg_btn.clicked.connect(self._detect_foreground)
        hbox.addWidget(fg_btn)

        hbox.addStretch()

        # --- Start / Stop ---
        self._start_btn = QPushButton("▶  Start")
        self._start_btn.setFixedWidth(110)
        self._start_btn.setStyleSheet(_BTN_START)
        self._start_btn.clicked.connect(self._toggle)
        hbox.addWidget(self._start_btn)

        return bar

    @staticmethod
    def _hline() -> QFrame:
        f = QFrame()
        f.setFrameShape(QFrame.Shape.HLine)
        f.setStyleSheet("color: #21262d;")
        return f

    @staticmethod
    def _vline() -> QFrame:
        f = QFrame()
        f.setFrameShape(QFrame.Shape.VLine)
        f.setStyleSheet("color: #21262d;")
        return f

    # ------------------------------------------------------------------ #
    # Device / App management
    # ------------------------------------------------------------------ #

    def _refresh_devices(self):
        self._dev_combo.clear()
        try:
            devices = list_android_devices()
        except RuntimeError as e:
            QMessageBox.warning(self, "ADB Error", str(e))
            return

        if not devices:
            self._dev_combo.addItem("No devices found")
            self._status.showMessage(
                "No Android devices detected.  "
                "Check USB connection and enable USB Debugging."
            )
            return

        for dev in devices:
            self._dev_combo.addItem(str(dev), userData=dev.serial)

        self._on_device_changed(0)

    def _on_device_changed(self, _index: int):
        serial = self._dev_combo.currentData()
        if not serial:
            return
        self._adb = ADB(serial)
        self._refresh_apps()

    def _refresh_apps(self):
        if not self._adb:
            return
        self._status.showMessage("Loading running app list …")
        apps = self._adb.list_running_apps()
        self._app_combo.clear()
        for app in apps:
            self._app_combo.addItem(app)
        self._status.showMessage(
            f"Found {len(apps)} running apps.  "
            "Select one or type a package name manually."
        )

    def _detect_foreground(self):
        if not self._adb:
            return
        pkg = self._adb.get_top_app()
        if pkg:
            idx = self._app_combo.findText(pkg)
            if idx >= 0:
                self._app_combo.setCurrentIndex(idx)
            else:
                self._app_combo.setEditText(pkg)
            self._status.showMessage(f"Foreground app detected: {pkg}")
        else:
            self._status.showMessage("Could not detect foreground app.")

    # ------------------------------------------------------------------ #
    # Session lifecycle
    # ------------------------------------------------------------------ #

    def _toggle(self):
        if self._session and self._session.isRunning():
            self._stop()
        else:
            self._start()

    def _start(self):
        serial  = self._dev_combo.currentData()
        package = self._app_combo.currentText().strip()

        if not serial:
            QMessageBox.warning(self, "No Device", "Please select a device first.")
            return
        if not package:
            QMessageBox.warning(self, "No App", "Please select or type a package name.")
            return

        self._charts.reset()
        self._stats.reset()

        self._db_session = RecordingSession(
            self._dev_combo.currentText(), package
        )
        self._session = PerfSession(serial, package)
        self._session.data_updated.connect(self._on_data)
        self._session.error_occurred.connect(self._on_error)
        self._session.status_changed.connect(self._status.showMessage)
        self._session.start()

        self._start_btn.setText("■  Stop")
        self._start_btn.setStyleSheet(_BTN_STOP)
        self._dev_combo.setEnabled(False)
        self._app_combo.setEnabled(False)

    def _stop(self):
        if self._session:
            self._session.stop()
            self._session = None
        if self._db_session:
            self._db_session.close()
            self._db_session = None

        self._start_btn.setText("▶  Start")
        self._start_btn.setStyleSheet(_BTN_START)
        self._dev_combo.setEnabled(True)
        self._app_combo.setEnabled(True)
        self._status.showMessage("Session stopped.")

    # ------------------------------------------------------------------ #
    # Slots
    # ------------------------------------------------------------------ #

    def _on_data(self, snap: dict):
        self._stats.update_data(snap)
        self._charts.update_data(snap)
        if self._db_session:
            self._db_session.record(snap)

    def _on_error(self, msg: str):
        self._stop()
        QMessageBox.critical(self, "Session Error", msg)

    def closeEvent(self, event):
        if self._session and self._session.isRunning():
            self._stop()
        event.accept()
