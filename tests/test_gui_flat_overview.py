"""Регрессионные тесты страницы Overview нового GUI (gui_flat, волна 1).

Баг (18.12.2026): при повторных вызовах refresh_data хвостовая строка
сценария оставалась СВЕРХУ layout'а — паттерн очистки «keep last item»
(count > 1) сохранял последний элемент, а единственный stretch стоял в
НАЧАЛЕ layout'а. Симптом у пользователя: «сверху план на Guardian торчит»
(последний план в порядке list_plans — created_at DESC).

Тесты герметичны: фикстура db (корневой conftest) патчит пути БД во
временные Main/SDE/Market.
"""
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="PySide6 not installed")

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from PySide6.QtWidgets import QApplication, QLabel
import src.db.db_manager as dbm
from src.gui_flat.pages.overview_page import OverviewPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _content_items(page):
    layout = page.content_layout
    return [layout.itemAt(i).widget() for i in range(layout.count())]


def test_repeated_refresh_keeps_title_first(qapp, db):
    """Повторный refresh не оставляет хвостовую строку сценария сверху.

    До фикса: первый элемент после второго refresh — QFrame (строка
    плана), а не QLabel «Overview».
    """
    for i in range(2):
        dbm.create_production_plan(
            f"P{i}", 200, 10, 100, "bpc", "manufacturing")

    page = OverviewPage()
    page.refresh_data()
    count_first = page.content_layout.count()

    page.refresh_data()  # второй refresh (возврат на вкладку)

    layout = page.content_layout
    first = layout.itemAt(0).widget()
    assert isinstance(first, QLabel)
    assert first.text() == "Overview"
    # хвост — stretch (виджета нет)
    assert layout.itemAt(layout.count() - 1).widget() is None
    # количество элементов стабильно (нет призрачных строк)
    assert layout.count() == count_first


def test_scenario_rows_render(qapp, db):
    """Синти: строки планов рендерятся (вход в редактор)."""
    dbm.create_production_plan(
        "G", 200, 10, 100, "bpc", "manufacturing")

    page = OverviewPage()
    page.refresh_data()

    frames = [w for w in _content_items(page)
              if w is not None and type(w).__name__ == "QFrame"]
    assert len(frames) == 1  # одна строка плана (пул пуст — карточки нет)