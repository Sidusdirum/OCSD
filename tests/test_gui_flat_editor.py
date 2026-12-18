"""Функциональный тест порта Scenario editor (gui_flat, волна 1).

Проверяет главный вход в редактор: load_scenario(pid) заполняет форму
(продукт/BPC/run_count/delete) из нативного API планов. Мир — синтетика
как в test_global_netting (без data/): bp 100 → продукт 200 (pq=10),
материал 300 x2; bp 101 → продукт 300 (pq=5), материал 400 x3; BPC-записи
100/101 (max_runs=10); план P1.

Герметичность: фикстура db (корневой conftest) патчит пути БД.
Экономика/дерево в тесте не проверяются (зависят от цен/run_costs) —
лишь что загрузка не падает и поля заполнены.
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
from tests.db_helpers import connect_test_db
from src.gui_flat.pages.scenario_editor_page import ScenarioEditorPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _seed_world(db):
    """SDE-чертежи + BPC-записи + план P1 (продукт 200, run_count=10)."""
    conn = connect_test_db(db)
    for sql in [
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprints VALUES (101, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (101, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_products VALUES (101, 'manufacturing', 300, 5, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        "INSERT INTO blueprint_materials VALUES (101, 'manufacturing', 400, 3.0)",
    ]:
        conn.execute(sql)
    conn.commit()
    conn.close()
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(101, "bpc", max_runs=10)
    return dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")


def test_load_scenario_populates_form(qapp, db):
    """load_scenario заполняет форму из нативного API планов."""
    plan_id = _seed_world(db)

    page = ScenarioEditorPage()
    page.load_scenario(plan_id)

    assert page.current_scenario_id == plan_id
    assert page.current_product_id == 200
    assert page.current_bp_typeid == 100
    assert page.input_run_count.text() == "10"
    assert page.btn_delete.isEnabled()
    # BPC-запись предмета распознана (строка BPC — не «not found»)
    assert page._bpc_data
    assert page.lbl_bpc_value.text() != "BPC not found"
    # заголовок страницы нового дизайна (уровень «OCSD Flow»; переименован
    # в «Plan editor» 18.12.2026)
    titles = [lbl.text() for lbl in page.findChildren(QLabel)
              if lbl.property("class") == "PageTitle"]
    assert titles == ["Plan editor"]


def test_reset_to_new(qapp, db):
    """reset_to_new (кнопка «Add plan» в Netting) — форма в новый план."""
    plan_id = _seed_world(db)
    page = ScenarioEditorPage()
    page.load_scenario(plan_id)
    assert page.current_scenario_id == plan_id

    page.reset_to_new()

    assert page.current_scenario_id is None
    assert page.input_scenario_name.text() == "New scenario"
    assert not page.btn_delete.isEnabled()
    assert page.input_produce.text() == ""
    assert page.input_run_count.text() == "1"


def test_load_nonexistent_plan_no_crash(qapp, db):
    """load_scenario(несуществующий id) — тихий выход, без исключения."""
    _seed_world(db)
    page = ScenarioEditorPage()
    page.load_scenario(999999)
    assert page.current_scenario_id is None