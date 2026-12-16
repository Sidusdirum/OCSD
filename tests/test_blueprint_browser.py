"""Тесты слоя запросов браузера Blueprints (Global-tree-plus, шаг 1).

Сид-мир: категория Ships (888 ← BP 777 и 778 — мультипличность;
999 ← BP 790 — T2-продукт, инвент-строка 800 → 790),
Advanced components (555 ← реакция BP 900; 111 — только материал).
Пользовательские записи: 777 (bpc, me=5), 900 (reaction).
run_costs: 888 = 123.0 (manufacturing), 555 = 456.0 (reaction).
"""

import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import src.db.db_manager as dbm
from tests.db_helpers import connect_test_db


def _seed(db) -> None:
    conn = connect_test_db(db)
    # SDE-иераргия
    conn.execute("INSERT INTO sde.item_categories VALUES (6, 'Ships')")
    conn.execute("INSERT INTO sde.item_categories VALUES (9, 'Advanced Components')")
    conn.execute("INSERT INTO sde.item_groups VALUES (100, 6, 'Ships')")
    conn.execute("INSERT INTO sde.item_groups VALUES (200, 9, 'Advanced components')")
    conn.execute(
        "INSERT INTO sde.items VALUES (888, 'Test Product', 'Тест Продукт', 100)")
    conn.execute(
        "INSERT INTO sde.items VALUES (111, 'Test Comp', 'Тест Комп', 200)")
    conn.execute(
        "INSERT INTO sde.items "
        "VALUES (555, 'Test Reaction Product', 'Тест Реакт', 200)")
    # T2-продукт 999: BP 790 (manufacturing) — продукт инвент-строки 800
    conn.execute(
        "INSERT INTO sde.items "
        "VALUES (999, 'Test T2 Product', 'Тест Т2 Продукт', 100)")
    # SDE-чертежи: 777 и 778 производят 888 (мультипличность), 900 — реакция
    conn.execute("INSERT INTO sde.blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (778, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (790, 100)")
    conn.execute("INSERT INTO sde.blueprints VALUES (800, 100)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities VALUES (778, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities VALUES (900, 'reaction', 0.0, 0)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities VALUES (790, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO sde.blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products VALUES (778, 'manufacturing', 888, 20, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products VALUES (900, 'reaction', 555, 3, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_products VALUES (790, 'manufacturing', 999, 10, NULL)")
    # T1 BP 800 из которого инвентится T2 BP 790
    conn.execute(
        "INSERT INTO sde.blueprint_products "
        "VALUES (800, 'invention', 790, 10, 0.34)")
    conn.execute(
        "INSERT INTO sde.blueprint_materials VALUES (777, 'manufacturing', 111, 5.0)")
    conn.commit()
    conn.close()

    # Пользовательские записи
    dbm.upsert_blueprint(777, "bpc", me=5, te=2, max_runs=10, bpc_cost=100.0)
    dbm.upsert_blueprint(900, "reaction", max_runs=20)
    # Цены ранов
    dbm.set_run_price(888, 123.0)
    dbm.set_run_price(555, 456.0, activity="reaction")


@pytest.fixture()
def seeded(db):
    _seed(db)
    return db


def test_list_records_full(seeded):
    rows = dbm.list_blueprint_records_full()
    assert len(rows) == 2
    # Сортировка по категории: 'Advanced Components' < 'Ships'
    assert rows[0]["bp_typeid"] == 900
    assert rows[1]["bp_typeid"] == 777

    rec = rows[1]  # BPC 777 → продукт 888
    assert rec["kind"] == "bpc"
    assert rec["product_typeid"] == 888
    assert rec["product_name_en"] == "Test Product"
    assert rec["category_name"] == "Ships"
    assert rec["group_name"] == "Ships"
    assert rec["has_me"] == 1
    assert rec["product_quantity"] == 20
    assert rec["run_price"] == 123.0
    assert rec["me"] == 5 and rec["te"] == 2
    assert rec["max_runs"] == 10 and rec["bpc_cost"] == 100.0
    assert rec["quantity"] == 1  # дефолт

    rec_rxn = rows[0]  # Reaction 900 → продукт 555
    assert rec_rxn["kind"] == "reaction"
    assert rec_rxn["product_typeid"] == 555
    assert rec_rxn["category_name"] == "Advanced Components"
    assert rec_rxn["has_me"] == 0
    assert rec_rxn["product_quantity"] == 3
    assert rec_rxn["run_price"] == 456.0  # activity='reaction'


def test_list_records_full_no_run_price(seeded):
    # запись без run_costs → run_price NULL (UI показывает «—»)
    dbm.upsert_blueprint(778, "bpc", max_runs=5)
    rows = dbm.list_blueprint_records_full()
    rec = next(r for r in rows if r["bp_typeid"] == 778)
    assert rec["product_typeid"] == 888
    assert rec["run_price"] == 123.0  # run_costs по продукту 888 уже есть
    # другой продукт без цены:
    conn = connect_test_db(seeded)
    conn.execute(
        "INSERT INTO sde.blueprint_products VALUES (901, 'manufacturing', 111, 10, NULL)")
    conn.execute(
        "INSERT INTO sde.blueprint_activities VALUES (901, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO sde.blueprints VALUES (901, 100)")
    conn.commit()
    conn.close()
    dbm.upsert_blueprint(901, "bpc", max_runs=5)
    rows = dbm.list_blueprint_records_full()
    rec = next(r for r in rows if r["bp_typeid"] == 901)
    assert rec["product_typeid"] == 111
    assert rec["run_price"] is None


def test_find_record_for_item(seeded):
    rec = dbm.find_record_for_item(888)
    assert rec == {"bp_typeid": 777, "kind": "bpc"}
    rec_rxn = dbm.find_record_for_item(555)
    assert rec_rxn == {"bp_typeid": 900, "kind": "reaction"}
    # 111 — только материал, записи нет
    assert dbm.find_record_for_item(111) is None


def test_find_production_blueprints_multiplicity(seeded):
    bps = dbm.find_production_blueprints(888)
    assert len(bps) == 2
    assert [b["blueprint_typeid"] for b in bps] == [777, 778]
    assert all(b["activity"] == "manufacturing" for b in bps)
    assert bps[0]["product_quantity"] == 20
    assert bps[0]["has_me"] == 1

    rxn = dbm.find_production_blueprints(555)
    assert len(rxn) == 1
    assert rxn[0]["blueprint_typeid"] == 900
    assert rxn[0]["activity"] == "reaction"
    assert rxn[0]["has_me"] == 0


def test_find_producible_items_search(seeded):
    rows = dbm.find_producible_items("Test")
    typeids = {r["typeid"] for r in rows}
    assert typeids == {888, 555}  # 111 — не продукт; 999 — T2 (гард)
    # 888: две строки (два BP — мультипличность видна в поиске)
    rows_888 = [r for r in rows if r["typeid"] == 888]
    assert len(rows_888) == 2
    assert dbm.find_producible_items("zzz_nothing") == []


def test_find_producible_items_excludes_t2(seeded):
    """T2-гард (16.12.2026): T2-продукт не показывается в поиске BPC.

    999 — T2-продукт: BP 790 (manufacturing) является продуктом
    инвент-строки 800. T2 BPC виртуален (производится инвентом внутри
    плана) — запись BPC на него не заводится.
    """
    assert dbm.get_invention_info_for_t2_product(999) is not None
    rows = dbm.find_producible_items("Test")
    typeids = {r["typeid"] for r in rows}
    assert 999 not in typeids
    # T1-продукты и реакции ищутся как обычно
    assert 888 in typeids
    assert 555 in typeids


def test_map_deterministic_first_by_typeid(seeded):
    # 777 и 778 производят 888 — побеждает первый по typeid
    assert dbm.get_blueprint_map_for_products([888]) == {888: 777}
    assert dbm.find_bp_by_product(888) == 777
    # реакция в manufacturing-карту не попадает
    assert dbm.get_blueprint_map_for_products([555]) == {}
