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
    """Минимальные SDE-данные: чертёж 777 производит продукт 888."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (888, 'Test Product', 'Тестовый продукт')")
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.commit()
    conn.close()


def test_create_scenario_creates_plan_and_blueprint(db):
    _seed_sde(db)
    sid = create_scenario(
        bp_typeid=777, label="Тест", total_product_qty=1,
        bpc_max_runs=10, me=5, te=2, user_bpc_id=777, job_cost_per_run=1500.0,
    )
    assert sid is not None

    s = get_scenario_by_id(sid)
    assert s is not None
    assert s['label'] == "Тест"
    assert s['bp_typeid'] == 777
    assert s['me'] == 5
    assert s['te'] == 2
    assert s['bpc_max_runs'] == 10
    assert s['job_cost_per_run'] == 1500.0
    assert s['user_bpc_id'] == 777
    assert s['product_typeid'] == 888
    assert s['product_name'] == "Тестовый продукт"
    assert s['status'] == "planned"
    assert s['is_invention_scenario'] is False

    # запись BPC реально создана в таблице blueprint
    entry = dbm.get_blueprint_entry(777, "bpc")
    assert entry is not None
    assert entry['max_runs'] == 10
    assert entry['job_cost_per_run'] == 1500.0


def test_duplicate_label_raises(db):
    _seed_sde(db)
    create_scenario(777, "Дубль", 1, 1, 0)
    with pytest.raises(ValueError, match="уже существует"):
        create_scenario(777, "Дубль", 1, 1, 0)


def test_unknown_bp_raises(db):
    with pytest.raises(ValueError, match="не найден"):
        create_scenario(999999, "X", 1, 1, 0)


def test_list_and_group(db):
    _seed_sde(db)
    id1 = create_scenario(777, "План 1", 1, 5, 0)
    id2 = create_scenario(777, "План 2", 1, 10, 3)

    scenarios = list_all_scenarios()
    assert len(scenarios) == 2
    assert {s['label'] for s in scenarios} == {"План 1", "План 2"}

    groups = group_scenarios_by_product()
    assert list(groups.keys()) == [888]
    assert len(groups[888]) == 2


def test_active_scenario_switch(db):
    _seed_sde(db)
    id1 = create_scenario(777, "Один", 1, 5, 0)
    id2 = create_scenario(777, "Два", 1, 5, 0)

    set_active_scenario(id1)
    assert dbm.get_active_plan()['id'] == id1
    set_active_scenario(id2)
    active = dbm.get_active_plan()
    assert active['id'] == id2
    assert get_scenario_by_id(id1)['is_active'] == 0

    with pytest.raises(ValueError, match="не найден"):
        set_active_scenario(999999)


def test_strategy_roundtrip(db):
    _seed_sde(db)
    sid = create_scenario(777, "Стратегия", 1, 5, 0)

    set_component_strategy(sid, 111, True)
    set_component_strategy(sid, 222, False)
    set_component_strategy(sid, 111, False)  # upsert

    assert get_strategy_map_for_scenario(sid) == {111: False, 222: False}


def test_delete_plan(db):
    _seed_sde(db)
    sid = create_scenario(777, "Удалить", 1, 5, 0)
    set_component_strategy(sid, 111, True)

    assert delete_plan(sid) is True
    assert get_scenario_by_id(sid) is None
    assert get_strategy_map_for_scenario(sid) == {}
    assert list_all_scenarios() == []


def test_get_plan_full(db):
    _seed_sde(db)
    sid = create_scenario(777, "Полный", 1, 5, 2)
    set_component_strategy(sid, 111, True)

    full = get_plan_full(sid)
    assert full['plan']['label'] == "Полный"
    assert full['blueprint']['me'] == 2
    assert full['strategy'] == {111: True}
    assert full['invention'] is None
    assert get_plan_full(999999) is None


def test_user_bpc_legacy_api(db):
    """Совместимость create_user_bpc / list_user_bpcs_for_bp_with_source."""
    new_id = dbm.create_user_bpc(
        bp_typeid=777, label=" whatever ", me=7, te=1, max_runs=25,
        is_t2=False, source_type="market", base_cost=123.0,
    )
    assert new_id == 777

    bpcs = dbm.list_user_bpcs_for_bp_with_source(777)
    assert len(bpcs) == 1
    b = bpcs[0]
    assert b['id'] == 777
    assert b['max_runs'] == 25
    assert b['me_current'] == 7
    assert b['source_type'] == "market"
    assert b['base_cost'] == 123.0

def test_create_scenario_preserves_bpc_base_cost(db):
    """Save сценария не должен затирать base_cost, введённый в NewBPCDialog."""
    _seed_sde(db)
    # BPC создан с ценой покупки
    dbm.create_user_bpc(777, label="Gila BPC", me=0, te=0, max_runs=1,
                        source_type="market", base_cost=150_000_000.0)

    sid = create_scenario(777, "Gila", 1, 1, 0, te=0, user_bpc_id=777,
                          job_cost_per_run=0.0)

    entry = dbm.get_blueprint_entry(777, "bpc")
    assert entry['base_cost'] == pytest.approx(150_000_000.0)
    assert entry['max_runs'] == 1

    # и в отчёте экономики стоимость BPC видна
    from src.core.profit import calculate_profit
    _seed_price_for_profit(db)
    report = calculate_profit(tree=[], total_product_qty=1,
                              product_typeid=888, scenario_id=sid)
    assert report.cost_bpc == pytest.approx(150_000_000.0)


def _seed_price_for_profit(db):
    import sqlite3
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO price_snapshots (typeid, region_id, min_sell_price) "
        "VALUES (888, 10000002, 200000.0)"
    )
    conn.commit()
    conn.close()