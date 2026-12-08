from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class _StatCard(QFrame):
    def __init__(self, label: str, unit: str, color: str):
        super().__init__()
        self._default_unit = unit
        self._default_color = color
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

        self._unit_lbl = QLabel(unit)
        self._unit_lbl.setStyleSheet("color: #6e7681; font-size: 9px; border: none;")
        self._unit_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(lbl)
        layout.addWidget(self._value)
        layout.addWidget(self._unit_lbl)

    def set_value(self, text: str):
        self._value.setText(text)

    def set_unit(self, text: str):
        self._unit_lbl.setText(text)

    def set_color(self, color: str):
        self._value.setStyleSheet(f"color: {color}; border: none;")

    def reset_card(self):
        self._value.setText("--")
        self._unit_lbl.setText(self._default_unit)
        self.set_color(self._default_color)


class StatsBar(QWidget):
    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setSpacing(6)
        root.setContentsMargins(0, 4, 0, 4)

        # Top row: real-time Bottleneck Banner
        banner = QFrame()
        banner.setFixedHeight(34)
        banner.setStyleSheet("""
            QFrame {
                background: #161b22;
                border: 1px solid #30363d;
                border-radius: 6px;
            }
        """)
        b_layout = QHBoxLayout(banner)
        b_layout.setContentsMargins(10, 4, 10, 4)
        b_layout.setSpacing(10)

        self._bn_badge = QLabel("● 等待采样")
        self._bn_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._apply_badge_style("#8b949e")

        self._bn_reason = QLabel("点击 Start 开始采集并分析 CPU / GPU 瓶颈")
        self._bn_reason.setStyleSheet("color: #c9d1d9; font-size: 11px; border: none;")
        self._bn_reason.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self._bn_meta = QLabel("")
        self._bn_meta.setStyleSheet("color: #8b949e; font-size: 10px; border: none;")
        self._bn_meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        b_layout.addWidget(self._bn_badge)
        b_layout.addWidget(self._bn_reason)
        b_layout.addWidget(self._bn_meta)
        root.addWidget(banner)

        # Bottom row: 6 metric cards
        cards_row = QHBoxLayout()
        cards_row.setSpacing(8)
        cards_row.setContentsMargins(0, 0, 0, 0)

        self._cards = {
            "fps":      _StatCard("FPS",      "frames/s",   "#58d68d"),
            "cpu_app":  _StatCard("CPU App",  "%",          "#5dade2"),
            "cpu_core": _StatCard("CPU 单核", "top thread", "#5dade2"),
            "mem_pss":  _StatCard("Memory",   "MB",         "#f39c12"),
            "gpu":      _StatCard("GPU",      "%",          "#a569bd"),
            "battery":  _StatCard("Battery",  "%",          "#48c9b0"),
        }
        for card in self._cards.values():
            cards_row.addWidget(card)
        root.addLayout(cards_row)

    @staticmethod
    def _badge_css(color: str) -> str:
        return (
            f"color: {color}; background: #21262d; border: 1px solid {color}; "
            "border-radius: 10px; padding: 2px 10px; font-size: 11px; font-weight: bold;"
        )

    def _apply_badge_style(self, color: str):
        self._bn_badge.setStyleSheet(self._badge_css(color))

    def update_data(self, snap: dict):
        # Banner
        bn_label = snap.get("bottleneck_label")
        if bn_label:
            color = snap.get("bottleneck_color", "#8b949e")
            self._bn_badge.setText(f"● {bn_label}")
            self._apply_badge_style(color)
            self._bn_reason.setText(snap.get("bottleneck_reason", ""))

        gpu_src = snap.get("gpu_source", "")
        if gpu_src:
            self._bn_meta.setText(f"GPU源: {gpu_src}")

        # FPS
        fps = snap.get("fps", 0.0)
        hz = snap.get("refresh_hz", 0.0)
        jank = snap.get("jank_count", 0)
        self._cards["fps"].set_value(f"{fps:.1f}")
        hz_txt = f"{hz:.0f}Hz" if hz and hz > 0 else "frames/s"
        self._cards["fps"].set_unit(f"{hz_txt} · Jank {jank}")

        # CPU App
        cpu_app = snap.get("cpu_app", 0.0)
        cpu_sys = snap.get("cpu_system", 0.0)
        self._cards["cpu_app"].set_value(f"{cpu_app:.1f}")
        self._cards["cpu_app"].set_unit(f"% · Sys {cpu_sys:.0f}%")

        # CPU single-core top thread
        top_pct = snap.get("cpu_top_thread_pct", -1.0)
        top_name = snap.get("cpu_top_thread_name", "")
        if top_pct >= 0:
            self._cards["cpu_core"].set_value(f"{top_pct:.1f}")
            self._cards["cpu_core"].set_color("#f0883e" if top_pct >= 80.0 else "#5dade2")
            short_name = top_name[:18] if top_name else "top thread"
            self._cards["cpu_core"].set_unit(short_name)
        else:
            self._cards["cpu_core"].set_value("--")
            self._cards["cpu_core"].set_color("#5dade2")
            self._cards["cpu_core"].set_unit("top thread")

        # Memory
        mem_mb = snap.get("mem_pss_kb", 0) / 1024.0
        gfx_mb = snap.get("mem_graphics_kb", 0) / 1024.0
        self._cards["mem_pss"].set_value(f"{mem_mb:.0f}")
        self._cards["mem_pss"].set_unit(f"MB · Gfx {gfx_mb:.0f}M" if gfx_mb > 0 else "MB")

        # GPU
        gpu = snap.get("gpu_usage", -1.0)
        freq_mhz = snap.get("gpu_freq_mhz", -1.0)
        freq_pct = snap.get("gpu_freq_pct", -1.0)
        if gpu >= 0:
            self._cards["gpu"].set_value(f"{gpu:.1f}")
            if freq_mhz > 0 and freq_pct > 0:
                self._cards["gpu"].set_unit(f"% · {freq_mhz:.0f}MHz ({freq_pct:.0f}%)")
            elif freq_mhz > 0:
                self._cards["gpu"].set_unit(f"% · {freq_mhz:.0f}MHz")
            else:
                self._cards["gpu"].set_unit("%")
        elif freq_mhz > 0:
            self._cards["gpu"].set_value(f"{freq_mhz:.0f}M")
            self._cards["gpu"].set_unit(
                f"MHz ({freq_pct:.0f}%)" if freq_pct > 0 else "MHz (freq only)"
            )
        else:
            self._cards["gpu"].set_value("N/A")
            self._cards["gpu"].set_unit("N/A (SELinux)")

        # Battery
        bat = snap.get("battery_level", 0)
        temp = snap.get("battery_temp", 0.0)
        self._cards["battery"].set_value(str(bat))
        self._cards["battery"].set_unit(f"% · {temp:.1f}°C" if temp and temp > 0 else "%")

    def reset(self):
        self._bn_badge.setText("● 等待采样")
        self._apply_badge_style("#8b949e")
        self._bn_reason.setText("点击 Start 开始采集并分析 CPU / GPU 瓶颈")
        self._bn_meta.setText("")
        for card in self._cards.values():
            card.reset_card()
