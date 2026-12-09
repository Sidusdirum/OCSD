"""Step 7 tests: user blueprints & plans manager."""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
import src.core.blueprints as bpsm


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _seed_sde(db):
    """BP 777 -> продукт 888 (manufacturing)."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (888, 'Test', 'Тест')")
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.commit()
    conn.close()


# ==========================================
# User blueprints
# ==========================================

def test_list_user_blueprints_with_details(db):
    _seed_sde(db)
    bpsm.create_user_blueprint(777, "bpc", me=5, max_runs=10, base_cost=1000.0)
    bpsm.create_user_blueprint(888, "bpo")  # нет SDE-строки для 888 как BP

    rows = bpsm.list_user_blueprints()
    assert len(rows) == 2
    by_id = {r['bp_typeid']: r for r in rows}
    assert by_id[777]['product_typeid'] == 888
    assert by_id[777]['product_name'] == "Тест"
    assert by_id[888]['product_typeid'] is None


def test_list_filter_by_kind(db):
    _seed_sde(db)
    bpsm.create_user_blueprint(777, "bpc")
    bpsm.create_user_blueprint(777, "bpo")
    assert len(bpsm.list_user_blueprints(kind="bpc")) == 1
    assert len(bpsm.list_user_blueprints(kind="bpo")) == 1
    with pytest.raises(ValueError):
        bpsm.list_user_blueprints(kind="bad")


def test_create_update_delete_cycle(db):
    bpsm.create_user_blueprint(1234, "bpc", me=1, max_runs=5)
    entry = bpsm.get_user_blueprint(1234, "bpc")
    assert entry is not None and entry['me'] == 1

    assert bpsm.update_user_blueprint(1234, "bpc", me=3, base_cost=50.0) is True
    assert bpsm.get_user_blueprint(1234, "bpc")['me'] == 3

    # недопустимое поле: обновление не выполняется (ничего не изменено)
    assert bpsm.update_user_blueprint(1234, "bpc", bad_field=1) is False
    entry_after = bpsm.get_user_blueprint(1234, "bpc")
    assert entry_after['me'] == 3            # данные не тронуты
    assert entry_after['base_cost'] == 50.0  # предыдущее обновление сохранилось,
    # bad_field не просочился

    assert bpsm.delete_user_blueprint(1234, "bpc") is True
    assert bpsm.get_user_blueprint(1234, "bpc") is None


def test_delete_blocked_by_references(db):
    _seed_sde(db)
    bpsm.create_user_blueprint(777, "bpc", max_runs=10)
    plan_id = bpsm.create_plan("План", 888, 1, 777, "bpc", "manufacturing")

    refs = bpsm.blueprint_references(777, "bpc")
    assert plan_id in refs["plans"]

    with pytest.raises(ValueError, match="используется"):
        bpsm.delete_user_blueprint(777, "bpc")

    # force=True обходит проверку
    assert bpsm.delete_user_blueprint(777, "bpc", force=True) is True


# ==========================================
# Plans & pool
# ==========================================

def test_plan_lifecycle(db):
    _seed_sde(db)
    plan_id = bpsm.create_plan("План", 888, 2, 777, "bpc", "manufacturing")

    plan = bpsm.get_plan(plan_id)
    assert plan is not None and plan['label'] == "План"
    assert plan['run_count'] == 2
    assert bpsm.get_plan_with_invention(plan_id)['invention'] is None

    # пул
    bpsm.set_plan_in_pool(plan_id, True)
    assert len(bpsm.list_pool_plans()) == 1
    bpsm.set_plan_in_pool(plan_id, False)
    assert bpsm.list_pool_plans() == []

    assert bpsm.delete_plan(plan_id) is True
    assert bpsm.get_plan(plan_id) is None


def test_pool_many_active_plans(db):
    """is_active = «в пуле»: активных может быть много."""
    _seed_sde(db)
    p1 = bpsm.create_plan("П1", 888, 1, 777, "bpc", "manufacturing")
    p2 = bpsm.create_plan("П2", 888, 1, 777, "bpc", "manufacturing")
    bpsm.set_plan_in_pool(p1, True)
    bpsm.set_plan_in_pool(p2, True)
    pool_ids = {p['id'] for p in bpsm.list_pool_plans()}
    assert pool_ids == {p1, p2}


def test_create_t2_plan_with_invention(db):
    _seed_sde(db)
    plan_id = bpsm.create_t2_plan_with_invention(
        label="Инвент",
        t2_product_typeid=888,
        t2_bp_typeid=777,
        run_count=1,
        invention_params={
            "t1_bp_typeid": 500, "t1_bpc_runs": 1,
            "t1_invention_job_cost_per_run": 0.0,
            "t2_manufacturing_job_cost_per_run": 0.0,
            "datacore_a_typeid": 1001, "datacore_a_qty": 10,
            "datacore_b_typeid": 1002, "datacore_b_qty": 5,
            "decryptor_typeid": None,
            "t2_bp_typeid": 777, "t2_product_typeid": 888,
        },
        activate=True,
    )
    full = bpsm.get_plan_with_invention(plan_id)
    assert full['invention'] is not None
    assert full['invention']['t1_bp_typeid'] == 500
    # активен по умолчанию
    assert plan_id in {p['id'] for p in bpsm.list_pool_plans()}