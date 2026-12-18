"""Тесты страницы неттинга нового GUI (gui_flat, волна 2).

Мир — синтетика test_global_netting (импортируется: _seed_basic_world +
_activate): bp 100 → продукт 200 (pq=10), материал 300 x2; bp 101 →
продукт 300 (pq=5), материал 400 x3; BPC-записи 100/101.

Герметичность: фикстура db (корневой conftest) патчит пути БД.
Проверяется структура вкладок/деревьев (наша MRP-модель в плоском виде),
не значения ISK (цены не сеются).
"""
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="PySide6 not installed")

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from PySide6.QtWidgets import QApplication
import src.db.db_manager as dbm
from src.gui_flat.pages.netting_page import NettingPage
from tests.test_global_netting import _seed_basic_world, _activate


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_netting_page_empty_state(qapp, db):
    """Пустой пул — пустое состояние (вкладки/фильтры скрыты)."""
    page = NettingPage()
    assert len(page._tab_buttons) == 5
    assert not page.lbl_empty.isHidden()      # пустое состояние видимо
    assert page.body_widget.isHidden()        # тело скрыто


def test_netting_page_populates_with_plans(qapp, db):
    """Заполнение вкладок нашей MRP-моделью.

    P1 (продукт 200, материал 300 x2), P2 (продукт 300, материал 400 x3):
    - OUTPUT: 200 (без потребителей → весь выпуск) + 300 (излишек 180);
    - КОМПЛЕКТУЮЩИЕ: 300 (потребность 20 от P1) — одна группа уровней;
    - ЗАКУПКА: 400 (потребность 120 из дерева P2) — одна группа;
    - ИЗДЕЛИЯ: 2 карточки планов (+ хвостовой stretch).
    """
    _seed_basic_world(db)
    pid_p1 = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_p1)
    pid_p2 = dbm.create_production_plan(
        "P2", 300, 40, 101, "bpc", "manufacturing")
    _activate(db, pid_p2)

    page = NettingPage()

    assert page.lbl_empty.isHidden()           # пул непустой
    assert not page.body_widget.isHidden()
    # OUTPUT: план-продукты с излишком (200 → продажа; 300 → излишек 180)
    assert page.output_tree.topLevelItemCount() == 2
    # КОМПЛЕКТУЮЩИЕ: группа уровней (300 — единственная комплектующая)
    assert page.components_tree.topLevelItemCount() == 1
    assert page.components_tree.topLevelItem(0).childCount() == 1
    # ЗАКУПКА: группа (400)
    assert page.buy_tree.topLevelItemCount() == 1
    # ИЗДЕЛИЯ: 2 карточки + хвостовой stretch
    assert page.cards_layout.count() == 3
    # сводка заполнена (2.1: текст на английском)
    assert "Plans: 2" in page.stats.text()