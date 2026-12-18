"""
debug_console.py — отладочная панель приложения.

Технический виджет внизу главного окна: принимает записи стандартного
logging (логгеры "ocsd.*" и корневой), показывает уровень/модуль/сообщение.

Использование в main_window.py:
    from src.gui_flat.debug_console import DebugConsole, install_debug_logging, setup_core_logging

    setup_core_logging()
    self.debug_console = DebugConsole()
    layout.addWidget(self.debug_console)      # внизу окна
    install_debug_logging(self.debug_console) # перехват logging -> панель

Ядро приложения НЕ знает об этом виджете: core пишет через logging,
панель только показывает.
"""
import html
import logging

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QPlainTextEdit,
    QLabel, QCheckBox, QComboBox, QApplication,
)
from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QFont

# Цвета уровней
_LEVEL_COLORS = {
    logging.DEBUG: "#888888",
    logging.INFO: "#4fc3f7",
    logging.WARNING: "#ffb74d",
    logging.ERROR: "#e57373",
    logging.CRITICAL: "#f44336",
}

# Короткие имена уровней для панели
_LEVEL_NAMES = {
    logging.DEBUG: "DBG",
    logging.INFO: "INF",
    logging.WARNING: "WRN",
    logging.ERROR: "ERR",
    logging.CRITICAL: "CRT",
}


class QtLogHandler(logging.Handler):
    """Logging handler: записи уходят в текстовое поле панели."""

    def __init__(self, console: "DebugConsole"):
        super().__init__()
        self.console = console

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:
            msg = "<unformattable message>"
        # Небольшая защита от очень длинных строк
        if len(msg) > 4000:
            msg = msg[:4000] + "... [truncated]"
        self.console.append_record(record.levelname, record.name, msg)


class DebugConsole(QWidget):
    """Панель отладки: прокручиваемый лог + управление видимостью."""

    MAX_LINES = 5000  # ограничение истории, чтобы не есть память

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DebugConsole")
        self._record_count = 0
        self._setup_ui()

    # ---------- UI ----------

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)

        # Панель инструментов
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.lbl_title = QLabel("🛠 Отладка")
        self.lbl_title.setStyleSheet("font-weight: bold; color: #aaaaaa;")
        toolbar.addWidget(self.lbl_title)

        self.chk_enabled = QCheckBox("Перехват логирования")
        self.chk_enabled.setChecked(True)
        self.chk_enabled.toggled.connect(self._on_enabled_toggled)
        toolbar.addWidget(self.chk_enabled)

        toolbar.addStretch(1)

        toolbar.addWidget(QLabel("Мин. уровень:"))
        self.combo_level = QComboBox()
        for name in ("DEBUG", "INFO", "WARNING", "ERROR"):
            self.combo_level.addItem(name)
        self.combo_level.setCurrentText("DEBUG")
        self.combo_level.currentTextChanged.connect(self._on_level_changed)
        toolbar.addWidget(self.combo_level)

        btn_clear = QPushButton("Очистить")
        btn_clear.clicked.connect(self.clear_log)
        toolbar.addWidget(btn_clear)

        btn_copy = QPushButton("Копировать")
        btn_copy.clicked.connect(self._copy_to_clipboard)
        toolbar.addWidget(btn_copy)

        self.btn_toggle = QPushButton("Показать ▲")
        self.btn_toggle.clicked.connect(self.toggle_visibility)
        toolbar.addWidget(self.btn_toggle)

        layout.addLayout(toolbar)

        # Текстовое поле лога
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(self.MAX_LINES)
        self.text.setFont(QFont("Consolas", 9))
        self.text.setStyleSheet(
            "QPlainTextEdit { background-color: #121218; color: #cccccc;"
            " border: 1px solid #2a2a35; border-radius: 4px; }"
        )
        self.text.setVisible(False)  # по умолчанию свёрнута
        layout.addWidget(self.text)

        self.setMinimumHeight(40)

    # ---------- Публичное API ----------

    @Slot()
    def toggle_visibility(self):
        """Показать/скрыть текстовое поле лога."""
        visible = not self.text.isVisible()
        self.text.setVisible(visible)
        self.btn_toggle.setText("Скрыть ▼" if visible else "Показать ▲")

    @Slot()
    def clear_log(self):
        self.text.clear()
        self._record_count = 0
        self.append_system("Лог очищен.")

    def append_system(self, message: str):
        """Служебная запись без уровня (системные сообщения панели)."""
        self._append_line("SYS", "#888888", "", message)

    def append_record(self, level_name: str, logger_name: str, message: str):
        """Вызывается QtLogHandler'ом."""
        if not self.chk_enabled.isChecked():
            return

        level_value = logging.getLevelName(level_name)
        min_level = logging.getLevelName(self.combo_level.currentText())
        if level_value < min_level:
            return

        color = _LEVEL_COLORS.get(level_value, "#cccccc")
        short_level = _LEVEL_NAMES.get(level_value, level_name)
        # Короткое имя модуля: ocsd.core.profit -> profit
        short_logger = logger_name.split(".")[-1] if logger_name else ""
        self._append_line(short_level, color, short_logger, message)

    # ---------- Внутреннее ----------

    def _append_line(self, level_name: str, color: str,
                     logger_name: str, message: str):
        self._record_count += 1
        safe_message = html.escape(message)
        line = f'<span style="color:{color}">[{level_name}]</span>'
        if logger_name:
            line += f' <span style="color:#6a9fb5">{logger_name}</span>: '
        else:
            line += " "
        line += f'<span style="color:#cccccc">{safe_message}</span>'
        self.text.appendHtml(line)

    def _copy_to_clipboard(self):
        clipboard = QApplication.clipboard()
        if clipboard:
            clipboard.setText(self.text.toPlainText())

    def _on_enabled_toggled(self, checked: bool):
        self.append_system(
            "Перехват логирования включён." if checked
            else "Перехват логирования ВЫКЛЮЧЕН (записи теряются)."
        )

    def _on_level_changed(self, level_name: str):
        self.append_system(f"Минимальный уровень логирования: {level_name}")


# ==========================================
# Интеграция с logging
# ==========================================

def install_debug_logging(console: DebugConsole, root_name: str = "") -> QtLogHandler:
    """
    Подключает панель к системе логирования Python.
    Возвращает handler (чтобы можно было снять: logging.getLogger(root_name).removeHandler(h)).
    Уровень handler'а — DEBUG (фильтрация по мин. уровню — внутри панели).
    """
    handler = QtLogHandler(console)
    handler.setLevel(logging.DEBUG)
    logger = logging.getLogger(root_name)  # "" = корневой логгер
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    console.append_system(
        f"Отладочное окно подключено к логгеру '{root_name or '<root>'}'."
    )
    return handler


def setup_core_logging() -> None:
    """
    Вызывать один раз при старте приложения: базовая настройка логгеров
    проекта "ocsd". Сам по себе ничего не выводит — вывод делает
    DebugConsole, если она подключена через install_debug_logging.
    """
    root = logging.getLogger("ocsd")
    if not root.handlers:
        root.addHandler(logging.NullHandler())