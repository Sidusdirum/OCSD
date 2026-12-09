import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit, ProfitReport

REGION = 10000002  # DEFAULT_REGION_ID


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _seed_price(db, typeid, min_sell=None, max_buy=None,
                buy_pct=None, sell_pct=None):
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT OR REPLACE INTO price_snapshots "
        "(typeid, region_id, max_buy_price, min_sell_price, "
        " buy_percentile, sell_percentile) VALUES (?, ?, ?, ?, ?, ?)",
        (typeid, REGION, max_buy, min_sell, buy_pct, sell_pct),
    )
    conn.commit()
    conn.close()


def _seed_sde(db):
    """Чертёж 777 производит продукт 888 (pq=20 за ран, has_me=1)."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (888, 'Test', 'Тест')")
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (111, 'Comp A', 'Комп А')")
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.commit()
    conn.close()


SIMPLE_TREE = [
    {
        "typeid": 111, "name": "Комп А", "qty": 100, "produce": False,
        "has_own_bp": False, "has_me": 1, "children": [],
    }
]


# ==========================================
# Базовый расчёт без плана
# ==========================================

def test_profit_basic(db):
    _seed_price(db, 111, min_sell=10.0, max_buy=5.0)
    _seed_price(db, 888, min_sell=1000.0)

    report = calculate_profit(
        tree=SIMPLE_TREE,
        total_product_qty=20,
        product_typeid=888,
        job_cost_per_run=100.0,
        bpc_max_runs=20,
    )
    # материалы: закупка по max_buy (default, side="sell") = 5 * 100 = 500
    assert report.cost_materials == pytest.approx(500.0)
    # джобы корня: pq=1 (нет плана) → jobs=1, actual=20 → 100 * 20 = 2000
    assert report.cost_jobs == pytest.approx(2000.0)
    assert report.revenue_gross_default == pytest.approx(20000.0)
    assert report.revenue_net_default == pytest.approx(20000.0 * 0.945)
    assert report.cost_bpc == 0.0
    assert report.is_complete is True
    expected_profit = 20000.0 * 0.945 - 2500.0
    assert report.profit == pytest.approx(expected_profit)


def test_profit_missing_prices(db):
    report = calculate_profit(
        tree=SIMPLE_TREE, total_product_qty=20, product_typeid=888,
    )
    assert report.is_complete is False
    assert 111 in report.missing_prices
    assert 888 in report.missing_prices


def test_price_modes(db):
    _seed_price(db, 888, min_sell=1000.0, max_buy=900.0,
                buy_pct=950.0, sell_pct=1100.0)
    kw = dict(tree=[], total_product_qty=1, product_typeid=888)
    assert calculate_profit(**kw).revenue_gross_default == pytest.approx(1000.0)
    assert calculate_profit(**kw).revenue_gross_best == pytest.approx(900.0)
    assert calculate_profit(**kw).revenue_gross_realistic == pytest.approx(950.0)


# ==========================================
# План: pq-aware jobs, BPC cost, налоги
# ==========================================

def test_profit_from_plan(db):
    """jobs = ceil(total / (runs * pq)); pq=20 из SDE."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)

    plan_id = dbm.create_production_plan(
        label="Тест", product_typeid=888, blueprint_bp_typeid=777,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=100,
    )
    dbm.upsert_blueprint(777, "bpc", me=0, max_runs=20,
                         base_cost=5000.0, job_cost_per_run=100.0)

    report = calculate_profit(tree=[], total_product_qty=100,
                              product_typeid=888, scenario_id=plan_id)
    # jobs = ceil(100 / (20*20)) = 1; actual_runs = 20
    assert report.cost_jobs == pytest.approx(100.0 * 20)
    # BPC: base_cost * jobs = 5000 * 1
    assert report.cost_bpc == pytest.approx(5000.0)


def test_profit_explicit_args_override_plan(db):
    _seed_sde(db)
    plan_id = dbm.create_production_plan(
        label="Тест", product_typeid=888, blueprint_bp_typeid=777,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=100,
    )
    dbm.upsert_blueprint(777, "bpc", max_runs=20, job_cost_per_run=100.0)

    report = calculate_profit(
        tree=[], total_product_qty=100, product_typeid=888, scenario_id=plan_id,
        job_cost_per_run=50.0, bpc_max_runs=50,
    )
    # explicit runs=50, pq=20 → jobs = ceil(100/(50*20)) = 1, actual=50
    assert report.cost_jobs == pytest.approx(50.0 * 50)


def test_profit_root_product_quantity_override(db):
    """Явный root_product_quantity учитывается в jobs."""
    _seed_price(db, 888, min_sell=1000.0)
    report = calculate_profit(
        tree=[], total_product_qty=1000, product_typeid=888,
        bpc_max_runs=10, job_cost_per_run=1.0,
        root_product_quantity=100,
    )
    # jobs = ceil(1000/(10*100)) = 1, actual = 10
    assert report.cost_jobs == pytest.approx(10.0)


def test_taxes_from_app_settings(db):
    _seed_price(db, 888, min_sell=1000.0)
    dbm.update_app_settings(sales_tax_percent=10.0, broker_fee_percent=0.0)

    report = calculate_profit(
        tree=[], total_product_qty=1, product_typeid=888,
    )
    assert report.revenue_net_default == pytest.approx(900.0)


def test_unknown_plan_falls_back_to_args(db):
    _seed_price(db, 888, min_sell=1000.0)
    report = calculate_profit(
        tree=[], total_product_qty=1, product_typeid=888,
        scenario_id=999999, job_cost_per_run=10.0,
    )
    assert report.cost_jobs == pytest.approx(10.0)  # runs=1 → actual=1


# ==========================================
# Поузловые job costs (Step 5b)
# ==========================================

def _seed_two_level(db):
    """
    Root BP 950 → продукт 999 (pq=1), материал 901 ×4.
    Comp BP 900 → продукт 901 (pq=10), материал 902 ×2.
    """
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (950, 100)")
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (950, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_activities VALUES (900, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (950, 'manufacturing', 999, 1, NULL)")
    conn.execute("INSERT INTO blueprint_products VALUES (900, 'manufacturing', 901, 10, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (950, 'manufacturing', 901, 4.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'manufacturing', 902, 2.0)")
    conn.commit()
    conn.close()


def test_profit_per_node_job_costs(db):
    """cost_jobs = корень + каждый производимый узел."""
    _seed_two_level(db)
    # BPC компонента: job_cost=33, runs=10
    dbm.upsert_blueprint(900, "bpc", me=0, max_runs=10, job_cost_per_run=33.0)

    tree = build_scenario_tree(bp_typeid=950, total_product_qty=100,
                               me=0, bpc_max_runs=10)
    # jobs_root = ceil(100/10) = 10; comp qty = ceil(4*10)*10 = 400
    # jobs_comp = ceil(400/(10*10)) = 4, actual_comp = 40
    report = calculate_profit(
        tree=tree, total_product_qty=100, product_typeid=999,
        job_cost_per_run=100.0, bpc_max_runs=10,
    )
    # корень: 100 × actual_root(100) = 10000; узел: 33 × 40 = 1320
    assert report.cost_jobs == pytest.approx(10000.0 + 1320.0)


def test_profit_legacy_tree_no_node_costs(db):
    """Дерево без per-node полей (legacy) → node costs = 0."""
    _seed_price(db, 999, min_sell=1000.0)
    report = calculate_profit(
        tree=SIMPLE_TREE, total_product_qty=20, product_typeid=888,
        job_cost_per_run=50.0, bpc_max_runs=10,
    )
    # только корень: 50 × 20 = 1000
    assert report.cost_jobs == pytest.approx(1000.0)


# ==========================================
# bpc_shortage (Step 5b)
# ==========================================

def test_bpc_shortage(db):
    _seed_two_level(db)
    plan_id = dbm.create_production_plan(
        label="Дефицит", product_typeid=999, blueprint_bp_typeid=950,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=100,
    )
    # BPC: quantity=1, max_runs=10 → capacity = 10 ранов
    dbm.upsert_blueprint(950, "bpc", max_runs=10, quantity=1)

    report = calculate_profit(
        tree=[], total_product_qty=100, product_typeid=999,
        scenario_id=plan_id,
    )
    # jobs = ceil(100/(10*1)) = 10, actual = 100 > capacity 10
    assert report.bpc_shortage == 90


def test_no_shortage_with_sufficient_bpc(db):
    _seed_two_level(db)
    plan_id = dbm.create_production_plan(
        label="Хватает", product_typeid=999, blueprint_bp_typeid=950,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=100,
    )
    # quantity=2 × max_runs=100 → capacity = 200 ≥ 100
    dbm.upsert_blueprint(950, "bpc", max_runs=100, quantity=2)

    report = calculate_profit(
        tree=[], total_product_qty=100, product_typeid=999,
        scenario_id=plan_id,
    )
    assert report.bpc_shortage == 0


# ==========================================
# Инвент-план
# ==========================================

def _seed_invention_sde(db, probability=0.34):
    """
    T1 BP 500 → инвент → T2 BP 600 → продукт 888 (pq=20).
    Дейтакоры invention у 500: 1001 ×10, 1002 ×5.
    """
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (600, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (600, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (500, 'invention', 600, 10, ?)",
                 (probability,))
    conn.execute("INSERT INTO blueprint_products VALUES (600, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1001, 10.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1002, 5.0)")
    conn.commit()
    conn.close()


def _make_invention_plan(db, plan_label="Инвент"):
    plan_id = dbm.create_production_plan(
        label=plan_label, product_typeid=888, blueprint_bp_typeid=600,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=10,
    )
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 1,
        "t1_invention_job_cost_per_run": 0.0,
        "t2_manufacturing_job_cost_per_run": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })
    return plan_id


def test_profit_invention_plan(db):
    _seed_invention_sde(db)
    _seed_price(db, 1001, min_sell=100.0)   # 10 × 100 = 1000
    _seed_price(db, 1002, min_sell=200.0)   # 5 × 200 = 1000
    _seed_price(db, 888, min_sell=5000.0)

    plan_id = _make_invention_plan(db)
    dbm.set_invention_skill_bonus(500, 0.10)

    report = calculate_profit(
        tree=[], total_product_qty=10, product_typeid=888, scenario_id=plan_id,
    )
    assert report.is_invention is True
    assert report.invention_error is None
    # chance = (0.34 + 0.10) * 1.0 = 0.44
    assert report.invention_chance == pytest.approx(0.44)
    # cost_per_attempt = 0 + 10*100 + 5*200 = 2000 → expected = 2000/0.44
    expected_bpc = 2000.0 / 0.44
    assert report.invention_cost == pytest.approx(expected_bpc)
    assert report.cost_bpc == pytest.approx(expected_bpc)  # runs=10 ≥ qty=10


def test_profit_invention_with_decryptor(db):
    _seed_invention_sde(db)
    _seed_price(db, 1001, min_sell=100.0)
    _seed_price(db, 1002, min_sell=200.0)
    _seed_price(db, 34201, min_sell=1000.0)  # Augmentation
    _seed_price(db, 888, min_sell=5000.0)

    plan_id = dbm.create_production_plan(
        label="Инвент+декр", product_typeid=888, blueprint_bp_typeid=600,
        blueprint_kind="bpc", activity="manufacturing", total_product_qty=19,
    )
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 1,
        "t1_invention_job_cost_per_run": 0.0,
        "t2_manufacturing_job_cost_per_run": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": 34201,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })

    report = calculate_profit(
        tree=[], total_product_qty=19, product_typeid=888, scenario_id=plan_id,
    )
    # chance = 0.34 * 0.6 = 0.204
    assert report.invention_chance == pytest.approx(0.204)
    # cost = 2000 + 1000 (декриптор) = 3000 → expected = 3000/0.204
    expected_bpc = 3000.0 / 0.204
    # T2 BPC runs = 10 + 9 = 19 → 1 job на 19 шт.
    assert report.cost_bpc == pytest.approx(expected_bpc)


def test_profit_invention_error_handled(db):
    """Нулевой шанс (probability=0) → invention_error, расчёт не падает."""
    _seed_invention_sde(db, probability=0.0)
    _seed_price(db, 1001, min_sell=100.0)
    _seed_price(db, 1002, min_sell=200.0)
    _seed_price(db, 888, min_sell=5000.0)

    plan_id = _make_invention_plan(db, "Сломанный инвент")

    report = calculate_profit(
        tree=[], total_product_qty=10, product_typeid=888, scenario_id=plan_id,
    )
    assert report.is_invention is True
    assert report.invention_error is not None
    # error message is now in English (logging/GUI language switch)
    assert "chance" in report.invention_error.lower()
    assert report.invention_chance is None
    assert report.cost_bpc == 0.0