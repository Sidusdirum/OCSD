"""Тесты дополнения к Шагу 2: проверка ссылок при удалении чертежа
и обратный поиск реакция-рецептур."""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _seed_sde(db):
    """Минимальный SDE: BP 777 -> продукт 888; reaction BP 900: 111+222 -> 333."""
    conn = sqlite3.connect(str(db))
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
        label="План", product_typeid=888, blueprint_bp_typeid=777,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=10,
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
        label="Инвент", product_typeid=888, blueprint_bp_typeid=777,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=10,
    )
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 1,
        "t1_invention_job_cost_per_run": 0.0,
        "t2_manufacturing_job_cost_per_run": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 777, "t2_product_typeid": 888,
    })
    # даже если план ссылается на 777 как T2 инвента - удаление запрещено
    refs = dbm.find_blueprint_references(777, "bpc")
    assert 777 in refs["inventions"] or plan_id in refs["inventions"]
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