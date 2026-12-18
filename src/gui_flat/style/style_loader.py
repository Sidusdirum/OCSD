"""gui_flat style loader: QSS + подстановка палитры + загрузка шрифтов.

Организация как в старом GUI (src/gui/style_loader.py), но qss лежит
рядом с загрузчиком (style/main.qss) и добавлена загрузка шрифтов
OpenMono (шаблон gui_flat/sample.py) — согласно дисциплине стилей
шрифты и их размеры живут в style/, а не в страницах.
"""
import sys
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase

from src.gui_flat.style.theme import PALETTE, FONT_FAMILY, FONT_SIZE_BODY

_FONT_FILES = (
    "OpenMono-Regular.ttf",
    "OpenMono-Bold.ttf",
    "OpenMono-ExtraCondensed.ttf",
)


def load_stylesheet(qss_filename: str) -> str:
    """Загружает QSS из каталога style/ и подставляет @Name из PALETTE."""
    qss_path = Path(__file__).resolve().parent / qss_filename
    if not qss_path.exists():
        print(f"⚠️ QSS-файл не найден: {qss_path}", file=sys.stderr)
        return ""

    with qss_path.open("r", encoding="utf-8") as f:
        qss = f.read()

    # Сортируем по убыванию длины, чтобы избежать конфликтов (напр. Red и Red_dark)
    for name in sorted(PALETTE.keys(), key=len, reverse=True):
        qss = qss.replace(f"@{name}", PALETTE[name])

    return qss


def load_fonts(app) -> None:
    """Регистрирует OpenMono (тот же набор, что в шаблоне) и ставит
    шрифт приложения. Порядок поиска: <repo>/assets/fonts, <cwd>/assets/fonts.
    Шрифты не найдены → системный дефолт (warning в stderr).
    """
    candidates = [
        Path(__file__).resolve().parent.parent.parent.parent / "assets" / "fonts",
        Path.cwd() / "assets" / "fonts",
    ]
    loaded_ids = []
    for font_dir in candidates:
        if not (font_dir / _FONT_FILES[0]).exists():
            continue
        for font_file in _FONT_FILES:
            font_path = font_dir / font_file
            if font_path.exists():
                font_id = QFontDatabase.addApplicationFont(str(font_path))
                if font_id != -1:
                    loaded_ids.append(font_id)
        if loaded_ids:
            break

    if loaded_ids:
        app.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY))
    else:
        print(
            f"[style] WARN: {FONT_FAMILY} not found — system default font",
            file=sys.stderr,
        )