import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from tests.db_helpers import connect_test_db

def test_schema_has_new_tables_and_no_legacy(db):
    import sqlite3
    conn = connect_test_db(db)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    conn.close()

    for t in ("blueprint", "invention_skills", "app_settings",
              "production_plan", "plan_strategy", "plan_invention"):
        assert t in tables, f"нет таблицы {t}"
    for legacy in ("user_bpc", "bpc_sources", "production_scenarios",
                   "scenario_components", "scenario_invention"):
        assert legacy not in tables, f"старая таблица {legacy} не удалена"

    # Data-reform: SDE и Market — отдельные файлы БД
    sde_conn = sqlite3.connect(str(db / "SDE.sqlite"))
    sde_tables = {r[0] for r in sde_conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    sde_conn.close()
    for t in ("items", "blueprints", "regions", "decryptors"):
        assert t in sde_tables, f"нет SDE-таблицы {t}"

    market_conn = sqlite3.connect(str(db / "Market.sqlite"))
    market_tables = {r[0] for r in market_conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    market_conn.close()
    assert "price_snapshots" in market_tables

def test_app_settings_default(db):
    settings = dbm.get_app_settings()
    assert settings["id"] == 1
    assert settings["sales_tax_percent"] == 2.5
    assert settings["broker_fee_percent"] == 3.0

    dbm.update_app_settings(sales_tax_percent=3.0)
    assert dbm.get_app_settings()["sales_tax_percent"] == 3.0

def test_blueprint_upsert_and_find(db):
    dbm.upsert_blueprint(1234, "bpc", me=4, te=5, max_runs=10, bpc_cost=100.0)
    entry = dbm.get_blueprint_entry(1234, "bpc")
    assert entry is not None
    assert entry["me"] == 4 and entry["max_runs"] == 10

    # upsert обновляет ту же строку
    dbm.upsert_blueprint(1234, "bpc", me=10, te=5, max_runs=10, bpc_cost=100.0)
    assert dbm.get_blueprint_entry(1234, "bpc")["me"] == 10
    assert len(dbm.list_blueprints()) == 1

    # идентичный поиск
    found = dbm.find_identical_blueprint(1234, "bpc", me=10, te=5, max_runs=10, bpc_cost=100.0)
    assert found is not None
    assert dbm.find_identical_blueprint(1234, "bpc", me=9, te=5, max_runs=10, bpc_cost=100.0) is None

    # другой kind — отдельная запись
    dbm.upsert_blueprint(1234, "bpo")
    assert len(dbm.list_blueprints()) == 2

    assert dbm.delete_blueprint(1234, "bpc") is True
    assert dbm.get_blueprint_entry(1234, "bpc") is None

def test_blueprint_validation(db):
    with pytest.raises(ValueError):
        dbm.upsert_blueprint(1, "not_a_kind")
    with pytest.raises(ValueError):
        dbm.upsert_blueprint(1, "bpc", max_runs=0)
    with pytest.raises(ValueError):
        dbm.upsert_blueprint(1, "bpc", quantity=0)

def test_invention_skills(db):
    assert dbm.get_invention_skill_bonus(500) == 0.0
    dbm.set_invention_skill_bonus(500, 0.25)
    assert dbm.get_invention_skill_bonus(500) == 0.25
    dbm.set_invention_skill_bonus(500, 0.30)  # upsert
    assert dbm.get_invention_skill_bonus(500) == 0.30
    assert len(dbm.list_invention_skills()) == 1

def _make_minimal_sde(db):
    """Минимальные SDE-строки для get_effective_blueprint."""
    import sqlite3
    conn = connect_test_db(db)
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.commit()
    conn.close()

def test_effective_blueprint(db):
    _make_minimal_sde(db)
    dbm.upsert_blueprint(777, "bpc", me=5, te=2, max_runs=20, bpc_cost=50.0)

    eff = dbm.get_effective_blueprint(777, "bpc", "manufacturing")
    assert eff is not None
    assert eff["me"] == 5
    assert eff["max_production_limit"] == 100
    assert eff["time_seconds"] == 300.0
    assert eff["has_me"] == 1
    assert eff["product_typeid"] == 888
    assert eff["product_quantity"] == 20

    # нет пользовательской записи → None
    assert dbm.get_effective_blueprint(999, "bpc") is None

def test_plan_lifecycle_and_cascade(db):
    plan_id = dbm.create_production_plan(
        label="Тест", product_typeid=888, run_count=2,
        blueprint_bp_typeid=777, blueprint_kind="bpc", activity="manufacturing",
    )
    assert plan_id == 1

    dbm.set_plan_strategy(plan_id, 111, True)
    dbm.set_plan_strategy(plan_id, 222, False)
    assert dbm.get_plan_strategy(plan_id) == {111: True, 222: False}

    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 10,
        "datacore_a_typeid": 1001, "datacore_a_qty": 100,
        "datacore_b_typeid": 1002, "datacore_b_qty": 50,
        "decryptor_typeid": 34201,
        "t2_bp_typeid": 777, "t2_product_typeid": 888,
    })
    inv = dbm.get_plan_invention(plan_id)
    assert inv["datacore_a_qty"] == 100
    assert inv["decryptor_typeid"] == 34201

    # пул: is_active — флаг «план в пуле» (активных может быть много)
    dbm.set_plan_active(plan_id, True)
    assert {p["id"] for p in dbm.get_pool_plans()} == {plan_id}
    plan_id2 = dbm.create_production_plan(
        label="Тест2", product_typeid=999, run_count=1,
        blueprint_bp_typeid=1, blueprint_kind="bpo", activity="reaction",
    )
    dbm.set_plan_active(plan_id2, True)
    dbm.set_plan_active(plan_id, False)
    assert {p["id"] for p in dbm.get_pool_plans()} == {plan_id2}

    # каскад: удаление плана чистит стратегию и инвент
    assert dbm.delete_production_plan(plan_id2) is True
    assert dbm.get_plan_invention(plan_id) is not None  # первый план жив
    assert dbm.delete_production_plan(plan_id) is True
    assert dbm.get_plan_strategy(plan_id) == {}
    assert dbm.get_plan_invention(plan_id) is None

def test_plan_validation(db):
    with pytest.raises(ValueError):
        dbm.create_production_plan("x", 1, 1, 1, "bpc", "invention")  # активность не допускается
    with pytest.raises(ValueError):
        dbm.create_production_plan("x", 1, 0, 1, "bpc", "manufacturing")  # run_count < 1

def test_module_getattr_fallback(db):
    """Неизвестное старое имя импортируется как заглушка (защита старых импортов)."""
    stub = dbm.some_old_function_that_no_longer_exists
    assert callable(stub)
    with pytest.raises(NotImplementedError):
        stub(1, 2, 3)