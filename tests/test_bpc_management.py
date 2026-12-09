"""Compat-layer tests: legacy 'scenario' API over the new schema.

Volume model under test:
- the plan stores ONLY run_count (full BPC launches); volume is derived
  (run_count * runs_per_copy * product_quantity);
- BPC copy params (me/te/max_runs/base_cost) belong to the blueprint entry;
  create_scenario NEVER overwrites an existing copy;
- job cost is the price of ONE FULL JOB: stored via set_job_cost
  (production_job_costs), an item property;
- error messages are in English.
"""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.bpc_management import (
    create_scenario,
    get_scenario_by_id,
    list_all_scenarios,
    group_scenarios_by_product,
    set_active_scenario,
    set_component_strategy,
    get_strategy_map_for_scenario,
    delete_plan,
    get_plan_full,
)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _seed_sde(db):
    """Minimal SDE: BP 777 produces product 888 (pq=20 per run)."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (888, 'Test', 'Тест')")
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.commit()
    conn.close()


def test_create_scenario_keeps_existing_bpc_params(db):
    """Existing BPC copy is never modified by create_scenario;
    job cost goes to production_job_costs (item property)."""
    _seed_sde(db)
    dbm.upsert_blueprint(777, "bpc", me=5, max_runs=10, base_cost=123.0)

    sid = create_scenario(
        bp_typeid=777, label="Gila", run_count=2,
        user_bpc_id=777, job_cost_per_job=1500.0,
    )

    # copy untouched
    entry = dbm.get_blueprint_entry(777, "bpc")
    assert entry['me'] == 5
    assert entry['max_runs'] == 10
    assert entry['base_cost'] == pytest.approx(123.0)

    # job cost stored as item property
    assert dbm.get_job_cost(888) == pytest.approx(1500.0)

    # compat view reflects both sources
    s = get_scenario_by_id(sid)
    assert s is not None
    assert s['label'] == "Gila"
    assert s['bp_typeid'] == 777
    assert s['me'] == 5                    # from the BPC copy
    assert s['run_count'] == 2
    assert s['bpc_max_runs'] == 10         # from the BPC copy
    # derived volume: 2 * 10 runs * 20 pq = 400
    assert s['total_product_qty'] == 400
    assert s['user_bpc_id'] == 777
    assert s['job_cost_per_run'] == pytest.approx(1500.0)
    assert s['product_typeid'] == 888
    assert s['product_name'] == "Тест"
    assert s['status'] == "planned"
    assert s['is_invention_scenario'] is False


def test_create_scenario_creates_missing_copy_with_defaults(db):
    """Missing BPC copy is created with defaults."""
    _seed_sde(db)
    sid = create_scenario(777, "New", 1, user_bpc_id=None,
                          job_cost_per_job=50.0)
    entry = dbm.get_blueprint_entry(777, "bpc")
    assert entry is not None
    assert entry['max_runs'] == 1          # default
    assert entry['me'] == 0
    assert entry['base_cost'] == 0.0
    assert dbm.get_job_cost(888) == pytest.approx(50.0)
    assert get_scenario_by_id(sid)['bp_typeid'] == 777


def test_duplicate_label_raises(db):
    _seed_sde(db)
    create_scenario(777, "Дубль", 1)
    with pytest.raises(ValueError, match="already exists"):
        create_scenario(777, "Дубль", 1)


def test_unknown_bp_raises(db):
    with pytest.raises(ValueError, match="not found"):
        create_scenario(999999, "X", 1)


def test_list_and_group(db):
    _seed_sde(db)
    create_scenario(777, "План 1", 1)
    create_scenario(777, "План 2", 2)

    scenarios = list_all_scenarios()
    assert len(scenarios) == 2
    assert {s['label'] for s in scenarios} == {"План 1", "План 2"}

    groups = group_scenarios_by_product()
    assert list(groups.keys()) == [888]
    assert len(groups[888]) == 2


def test_active_scenario_switch(db):
    _seed_sde(db)
    id1 = create_scenario(777, "Один", 1)
    id2 = create_scenario(777, "Два", 1)

    set_active_scenario(id1)
    assert dbm.get_active_plan()['id'] == id1
    set_active_scenario(id2)
    assert dbm.get_active_plan()['id'] == id2
    assert get_scenario_by_id(id1)['is_active'] == 0

    with pytest.raises(ValueError, match="not found"):
        set_active_scenario(999999)


def test_strategy_roundtrip(db):
    _seed_sde(db)
    sid = create_scenario(777, "Стратегия", 1)

    set_component_strategy(sid, 111, True)
    set_component_strategy(sid, 222, False)
    set_component_strategy(sid, 111, False)  # upsert

    assert get_strategy_map_for_scenario(sid) == {111: False, 222: False}


def test_delete_plan(db):
    _seed_sde(db)
    sid = create_scenario(777, "Удалить", 1)
    set_component_strategy(sid, 111, True)

    assert delete_plan(sid) is True
    assert get_scenario_by_id(sid) is None
    assert get_strategy_map_for_scenario(sid) == {}
    assert list_all_scenarios() == []

    # NOTE: job cost survives plan deletion (it is an item property)
    assert dbm.get_job_cost(888) >= 0.0


def test_get_plan_full(db):
    _seed_sde(db)
    dbm.upsert_blueprint(777, "bpc", me=2, max_runs=5)
    sid = create_scenario(777, "Полный", 1, user_bpc_id=777)
    set_component_strategy(sid, 111, True)

    full = get_plan_full(sid)
    assert full['plan']['label'] == "Полный"
    assert full['blueprint']['me'] == 2      # from the BPC copy
    assert full['strategy'] == {111: True}
    assert full['invention'] is None
    assert get_plan_full(999999) is None