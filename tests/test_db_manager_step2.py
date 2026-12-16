"""Тесты дополнения к Шагу 2: проверка ссылок при удалении чертежа
и обратный поиск реакция-рецептур."""
import logging
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from tests.db_helpers import connect_test_db

def _seed_sde(db):
    """Минимальный SDE: BP 777 -> продукт 888; reaction BP 900: 111+222 -> 333."""
    conn = connect_test_db(db)
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    # реакция: BP 900 использует материалы 111 и 222, продукт 333
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (900, 'reaction', 100.0, 0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'reaction', 111, 2.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'reaction', 222, 1.0)")
    conn.execute("INSERT INTO blueprint_products VALUES (900, 'reaction', 333, 10, NULL)")
    conn.commit()
    conn.close()

# ==========================================
# delete_blueprint: проверка ссылок
# ==========================================

def test_delete_blueprint_free_when_unused(db):
    dbm.upsert_blueprint(1234, "bpc", me=1, max_runs=5)
    assert dbm.delete_blueprint(1234, "bpc") is True
    assert dbm.get_blueprint_entry(1234, "bpc") is None

def test_delete_blueprint_blocked_by_plan(db):
    _seed_sde(db)
    dbm.upsert_blueprint(777, "bpc", max_runs=10)
    plan_id = dbm.create_production_plan(
        label="План", product_typeid=888, run_count=1,
        blueprint_bp_typeid=777, blueprint_kind="bpc", activity="manufacturing",
    )
    # чертёж используется планом -> удаление запрещено
    with pytest.raises(ValueError, match="используется"):
        dbm.delete_blueprint(777, "bpc")
    # force=True удаляет принудительно
    assert dbm.delete_blueprint(777, "bpc", force=True) is True
    # план остался (FK на SDE-чертеж не навешен - удаление BPC план не ломает)
    assert dbm.get_production_plan(plan_id) is not None

def test_delete_blueprint_blocked_by_invention(db):
    _seed_sde(db)
    dbm.upsert_blueprint(777, "bpc", max_runs=10)
    plan_id = dbm.create_production_plan(
        label="Инвент", product_typeid=888, run_count=1,
        blueprint_bp_typeid=777, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 777, "t2_product_typeid": 888,
    })
    refs = dbm.find_blueprint_references(777, "bpc")
    assert plan_id in refs["inventions"] or plan_id in refs["plans"]
    with pytest.raises(ValueError):
        dbm.delete_blueprint(777, "bpc")

def test_find_blueprint_references_empty(db):
    refs = dbm.find_blueprint_references(1234, "bpc")
    assert refs == {"plans": [], "inventions": []}

# ==========================================
# get_reaction_products_for_materials
# ==========================================

def test_reaction_products_found(db):
    _seed_sde(db)
    # ищем реакцию, ПРОИЗВОДЯЩУЮ материал 333.
    # Реакция 900 использует два сырья (111 и 222) -> две строки результата.
    results = dbm.get_reaction_products_for_materials([333, 999])
    assert len(results) == 2

    by_material = {r["material_typeid"]: r for r in results}
    assert set(by_material.keys()) == {111, 222}

    for r in results:
        assert r["blueprint_typeid"] == 900
        assert r["product_typeid"] == 333
        assert r["product_quantity"] == 10

    assert by_material[111]["material_quantity_per_bp"] == 2.0
    assert by_material[222]["material_quantity_per_bp"] == 1.0

def test_reaction_products_empty(db):
    _seed_sde(db)
    # материал без реакция-рецептур
    assert dbm.get_reaction_products_for_materials([12345]) == []
    # пустой вход
    assert dbm.get_reaction_products_for_materials([]) == []


def test_reaction_products_single_bp_no_warning(db, caplog):
    """Обычный случай: один reaction-чертёж на продукт — варнинга нет."""
    _seed_sde(db)
    with caplog.at_level(logging.WARNING, logger="ocsd.db"):
        dbm.get_reaction_products_for_materials([333])
    assert not any("multiple reaction blueprints" in rec.getMessage()
                   for rec in caplog.records)


def test_reaction_products_duplicate_bp_guard(db, caplog):
    """Гард 3 (Global-tree): два reaction-чертежа на один продукт —
    детерминированный порядок (первый по blueprint_typeid) + warning."""
    conn = connect_test_db(db)
    # BP 900: 111+222 -> 333 (pq 10)
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (900, 'reaction', 100.0, 0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'reaction', 111, 2.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'reaction', 222, 1.0)")
    conn.execute("INSERT INTO blueprint_products VALUES (900, 'reaction', 333, 10, NULL)")
    # BP 901: 444+555 -> 333 (pq 5) — аномалия SDE-данных
    conn.execute("INSERT INTO blueprints VALUES (901, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (901, 'reaction', 120.0, 0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (901, 'reaction', 444, 3.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (901, 'reaction', 555, 1.0)")
    conn.execute("INSERT INTO blueprint_products VALUES (901, 'reaction', 333, 5, NULL)")
    conn.commit()
    conn.close()

    with caplog.at_level(logging.WARNING, logger="ocsd.db"):
        results = dbm.get_reaction_products_for_materials([333])

    assert len(results) == 4
    # детерминированный порядок: blueprint_typeid, затем material_typeid
    assert [(r["blueprint_typeid"], r["material_typeid"]) for r in results] == [
        (900, 111), (900, 222), (901, 444), (901, 555),
    ]
    # строки каждого BP несут свой выход рецепта
    assert results[0]["product_quantity"] == 10
    assert results[2]["product_quantity"] == 5
    # варнинг об аномалии данных
    assert any("multiple reaction blueprints produce item 333"
               in rec.getMessage() for rec in caplog.records)