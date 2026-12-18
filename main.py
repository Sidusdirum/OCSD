"""Точка входа GUI (фаза 9, gui_flat).

Bootstrap: логирование, тёмная схема + Fusion, шрифты OpenMono (шаблон),
qss из gui_flat/style. Старый GUI (src/gui) снят 18.12.2026.
"""
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from src.gui_flat.main_window import MainWindow
from src.gui_flat.style.style_loader import load_stylesheet, load_fonts
from src.gui_flat.debug_console import setup_core_logging


def main():
    setup_core_logging()

    app = QApplication(sys.argv)

    # Тёмная схема (Qt 6.8+) + Fusion (корректные палитры на Windows).
    QGuiApplication.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")

    # Шрифты (OpenMono) и стили — gui_flat/style (стилевая дисциплина).
    load_fonts(app)
    app.setStyleSheet(load_stylesheet("main.qss"))

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()