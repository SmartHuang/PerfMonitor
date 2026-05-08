import sys

import pyqtgraph as pg
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

from ui.main_window import MainWindow


def _dark_palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window,          QColor("#0d1117"))
    p.setColor(QPalette.ColorRole.WindowText,      QColor("#c9d1d9"))
    p.setColor(QPalette.ColorRole.Base,            QColor("#161b22"))
    p.setColor(QPalette.ColorRole.AlternateBase,   QColor("#0d1117"))
    p.setColor(QPalette.ColorRole.ToolTipBase,     QColor("#161b22"))
    p.setColor(QPalette.ColorRole.ToolTipText,     QColor("#c9d1d9"))
    p.setColor(QPalette.ColorRole.Text,            QColor("#c9d1d9"))
    p.setColor(QPalette.ColorRole.Button,          QColor("#21262d"))
    p.setColor(QPalette.ColorRole.ButtonText,      QColor("#c9d1d9"))
    p.setColor(QPalette.ColorRole.BrightText,      QColor("#ff7b72"))
    p.setColor(QPalette.ColorRole.Link,            QColor("#58a6ff"))
    p.setColor(QPalette.ColorRole.Highlight,       QColor("#1f6feb"))
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    return p


def main():
    pg.setConfigOptions(antialias=True)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(_dark_palette())
    app.setStyleSheet("""
        QLabel  { color: #c9d1d9; }
        QComboBox {
            background: #21262d; color: #c9d1d9;
            border: 1px solid #30363d; border-radius: 4px;
            padding: 4px 8px;
        }
        QComboBox::drop-down { border: none; }
        QComboBox QAbstractItemView {
            background: #161b22; color: #c9d1d9;
            selection-background-color: #1f6feb;
        }
        QScrollBar:vertical {
            background: #0d1117; width: 8px; margin: 0;
        }
        QScrollBar::handle:vertical {
            background: #30363d; border-radius: 4px; min-height: 20px;
        }
    """)

    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
