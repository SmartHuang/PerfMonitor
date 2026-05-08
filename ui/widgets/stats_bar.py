from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget


class _StatCard(QFrame):
    def __init__(self, label: str, unit: str, color: str):
        super().__init__()
        self.setFrameShape(QFrame.Shape.Box)
        self.setStyleSheet("""
            QFrame {
                background: #161b22;
                border: 1px solid #30363d;
                border-radius: 6px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setSpacing(1)
        layout.setContentsMargins(10, 6, 10, 6)

        lbl = QLabel(label)
        lbl.setStyleSheet("color: #8b949e; font-size: 10px; border: none;")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._value = QLabel("--")
        font = QFont("Consolas", 22, QFont.Weight.Bold)
        self._value.setFont(font)
        self._value.setStyleSheet(f"color: {color}; border: none;")
        self._value.setAlignment(Qt.AlignmentFlag.AlignCenter)

        unit_lbl = QLabel(unit)
        unit_lbl.setStyleSheet("color: #6e7681; font-size: 9px; border: none;")
        unit_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(lbl)
        layout.addWidget(self._value)
        layout.addWidget(unit_lbl)

    def set_value(self, text: str):
        self._value.setText(text)


class StatsBar(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(0, 4, 0, 4)

        self._cards = {
            "fps":        _StatCard("FPS",        "frames/s", "#58d68d"),
            "cpu_app":    _StatCard("CPU App",    "%",        "#5dade2"),
            "cpu_system": _StatCard("CPU System", "%",        "#85c1e9"),
            "mem_pss":    _StatCard("Memory",     "MB",       "#f39c12"),
            "gpu":        _StatCard("GPU",        "%",        "#a569bd"),
            "battery":    _StatCard("Battery",    "%",        "#48c9b0"),
        }
        for card in self._cards.values():
            layout.addWidget(card)

    def update_data(self, snap: dict):
        self._cards["fps"].set_value(f"{snap.get('fps', 0):.1f}")
        self._cards["cpu_app"].set_value(f"{snap.get('cpu_app', 0):.1f}")
        self._cards["cpu_system"].set_value(f"{snap.get('cpu_system', 0):.1f}")

        mem_mb = snap.get("mem_pss_kb", 0) / 1024.0
        self._cards["mem_pss"].set_value(f"{mem_mb:.0f}")

        gpu = snap.get("gpu_usage", -1)
        self._cards["gpu"].set_value("N/A" if gpu < 0 else f"{gpu:.1f}")

        self._cards["battery"].set_value(str(snap.get("battery_level", 0)))

    def reset(self):
        for card in self._cards.values():
            card.set_value("--")
