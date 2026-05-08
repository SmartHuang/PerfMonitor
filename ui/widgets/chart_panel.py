from collections import deque

import pyqtgraph as pg
from PyQt6.QtWidgets import QVBoxLayout, QWidget

WINDOW = 120   # rolling window: 120 seconds at 1 Hz


class ChartPanel(QWidget):
    def __init__(self):
        super().__init__()

        self._xs = list(range(WINDOW))
        self._buf: dict[str, deque] = {
            "fps":        deque([0.0] * WINDOW, maxlen=WINDOW),
            "cpu_app":    deque([0.0] * WINDOW, maxlen=WINDOW),
            "cpu_system": deque([0.0] * WINDOW, maxlen=WINDOW),
            "mem_pss":    deque([0.0] * WINDOW, maxlen=WINDOW),
            "gpu":        deque([0.0] * WINDOW, maxlen=WINDOW),
        }

        layout = QVBoxLayout(self)
        layout.setSpacing(4)
        layout.setContentsMargins(0, 0, 0, 0)

        self._build_charts(layout)

    # ------------------------------------------------------------------ #

    def _plot(self, title: str, y_label: str, color: str,
              y_max: float = 0) -> pg.PlotWidget:
        pw = pg.PlotWidget()
        pw.setBackground("#0d1117")
        pw.setTitle(title, color=color, size="9pt")
        pw.setLabel("left", y_label, color="#6e7681", size="8pt")
        pw.showGrid(x=True, y=True, alpha=0.12)
        pw.setMouseEnabled(x=False, y=False)
        pw.setMenuEnabled(False)
        pw.setXRange(0, WINDOW, padding=0)
        if y_max > 0:
            pw.setYRange(0, y_max, padding=0.05)
        pw.getAxis("bottom").setStyle(showValues=False)
        pw.setFixedHeight(165)
        return pw

    def _build_charts(self, layout: QVBoxLayout):
        # FPS
        self._fps_pw = self._plot("FPS", "fps", "#58d68d", y_max=130)
        self._fps_c  = self._fps_pw.plot(
            self._xs, list(self._buf["fps"]),
            pen=pg.mkPen("#58d68d", width=2),
        )
        layout.addWidget(self._fps_pw)

        # CPU
        self._cpu_pw    = self._plot("CPU", "%", "#5dade2", y_max=105)
        self._cpu_app_c = self._cpu_pw.plot(
            self._xs, list(self._buf["cpu_app"]),
            pen=pg.mkPen("#5dade2", width=2), name="App",
        )
        self._cpu_sys_c = self._cpu_pw.plot(
            self._xs, list(self._buf["cpu_system"]),
            pen=pg.mkPen("#ec7063", width=1), name="System",
        )
        legend = self._cpu_pw.addLegend(
            offset=(10, 10),
            labelTextColor="#c9d1d9",
        )
        layout.addWidget(self._cpu_pw)

        # Memory
        self._mem_pw = self._plot("Memory", "MB", "#f39c12")
        self._mem_c  = self._mem_pw.plot(
            self._xs, list(self._buf["mem_pss"]),
            pen=pg.mkPen("#f39c12", width=2),
            fillLevel=0,
            brush=pg.mkBrush("#f39c1222"),
        )
        layout.addWidget(self._mem_pw)

        # GPU
        self._gpu_pw = self._plot("GPU", "%", "#a569bd", y_max=105)
        self._gpu_c  = self._gpu_pw.plot(
            self._xs, list(self._buf["gpu"]),
            pen=pg.mkPen("#a569bd", width=2),
        )
        layout.addWidget(self._gpu_pw)

        # Link X axes so all charts scroll together
        for pw in (self._cpu_pw, self._mem_pw, self._gpu_pw):
            pw.setXLink(self._fps_pw)

    # ------------------------------------------------------------------ #

    def update_data(self, snap: dict):
        self._buf["fps"].append(snap.get("fps", 0))
        self._buf["cpu_app"].append(snap.get("cpu_app", 0))
        self._buf["cpu_system"].append(snap.get("cpu_system", 0))
        self._buf["mem_pss"].append(snap.get("mem_pss_kb", 0) / 1024.0)
        gpu = snap.get("gpu_usage", -1)
        self._buf["gpu"].append(max(0.0, gpu) if gpu >= 0 else 0.0)

        xs = self._xs
        self._fps_c.setData(xs, list(self._buf["fps"]))
        self._cpu_app_c.setData(xs, list(self._buf["cpu_app"]))
        self._cpu_sys_c.setData(xs, list(self._buf["cpu_system"]))
        self._mem_c.setData(xs, list(self._buf["mem_pss"]))
        self._gpu_c.setData(xs, list(self._buf["gpu"]))

    def reset(self):
        for buf in self._buf.values():
            buf.clear()
            buf.extend([0.0] * WINDOW)
        self.update_data({})
