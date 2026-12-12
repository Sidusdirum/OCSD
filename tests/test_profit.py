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
    """Blueprint 777 produces product 888 (pq=20 per run, has_me=1)."""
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
# Basic calculation without a plan
# ==========================================

def test_profit_basic(db):
    _seed_price(db, 111, min_sell=10.0, max_buy=5.0)
    _seed_price(db, 888, min_sell=1000.0)

    report = calculate_profit(
        tree=SIMPLE_TREE,
        total_product_qty=20,
        product_typeid=888,
        job_cost_per_job=100.0,   # live override for the ROOT job cost
        bpc_max_runs=20,
    )
    # materials: purchase by max_buy (default, side="sell") = 5 * 100 = 500
    assert report.cost_materials == pytest.approx(500.0)
    # root jobs (fallback): pq=1 (no plan) -> jobs = ceil(20/(20*1)) = 1;
    # job cost is the price of ONE FULL JOB -> 100 * 1
    assert report.cost_jobs == pytest.approx(100.0)
    assert report.revenue_gross_default == pytest.approx(20000.0)
    assert report.revenue_net_default == pytest.approx(20000.0 * 0.945)
    assert report.cost_bpc == 0.0
    assert report.is_complete is True
    # broker fee applies to market purchases (materials): 500 * 3% = 15
    expected_profit = 20000.0 * 0.945 - (500.0 * 1.03 + 100.0)
    assert report.profit == pytest.approx(expected_profit)
    # tax breakdown (rates: sales tax 2.5%, broker 3.0% from app_settings)
    assert report.broker_fee_purchase_isk == pytest.approx(15.0)
    assert report.broker_fee_sales_isk == pytest.approx(600.0)
    assert report.sales_tax_isk == pytest.approx(500.0)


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
# Plan: run_count-based jobs, BPC cost, taxes
# ==========================================

def test_profit_from_plan(db):
    """Root jobs come from the plan's run_count (full BPC launches)."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_job_cost(888, 100.0)   # job cost of the PRODUCT (per full job)

    plan_id = dbm.create_production_plan(
        label="Тест", product_typeid=888, run_count=3,
        blueprint_bp_typeid=777, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.upsert_blueprint(777, "bpc", me=0, max_runs=20, base_cost=5000.0)

    report = calculate_profit(tree=[], total_product_qty=60,
                              product_typeid=888, scenario_id=plan_id)
    # jobs = run_count = 3; job cost per FULL job -> 100 * 3
    assert report.cost_jobs == pytest.approx(100.0 * 3)
    # BPC: base_cost * jobs = 5000 * 3
    assert report.cost_bpc == pytest.approx(15000.0)


def test_profit_root_job_cost_override(db):
    """Explicit job_cost_per_job overrides the DB value (live calc)."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_job_cost(888, 100.0)

    report = calculate_profit(
        tree=[], total_product_qty=20, product_typeid=888,
        job_cost_per_job=7.0, bpc_max_runs=20,
    )
    # override wins over DB (100); fallback jobs = ceil(20/(20*1)) = 1
    assert report.cost_jobs == pytest.approx(7.0)


def test_profit_root_job_cost_from_db(db):
    """Without override the job cost comes from production_job_costs."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_job_cost(888, 42.0)

    report = calculate_profit(
        tree=[], total_product_qty=20, product_typeid=888, bpc_max_runs=20,
    )
    # no plan -> fallback jobs = ceil(20/(20*1)) = 1
    assert report.cost_jobs == pytest.approx(42.0)


def test_profit_root_product_quantity_override(db):
    """Explicit root_product_quantity is accounted for in jobs (fallback path)."""
    _seed_price(db, 888, min_sell=1000.0)
    report = calculate_profit(
        tree=[], total_product_qty=1000, product_typeid=888,
        bpc_max_runs=10, job_cost_per_job=1.0,
        root_product_quantity=100,
    )
    # jobs = ceil(1000/(10*100)) = 1 -> one full job
    assert report.cost_jobs == pytest.approx(1.0)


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
        scenario_id=999999, job_cost_per_job=10.0,
    )
    # runs=1 -> actual=1... but job cost is per FULL job: 10 * jobs(1) = 10
    assert report.cost_jobs == pytest.approx(10.0)


# ==========================================
# Per-node job costs (job cost = item property, per full job)
# ==========================================

def _seed_two_level(db):
    """
    Root BP 950 -> product 999 (pq=1), material 901 x4.
    Comp BP 900 -> product 901 (pq=10), material 902 x2.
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
    """cost_jobs = root + produced nodes; node cost from production_job_costs."""
    _seed_two_level(db)
    dbm.upsert_blueprint(900, "bpc", me=0, max_runs=10)
    dbm.set_job_cost(999, 100.0)   # root product 999 (per full job)
    dbm.set_job_cost(901, 33.0)    # component product 901 (per full job)

    tree = build_scenario_tree(bp_typeid=950, total_product_qty=100,
                               me=0, bpc_max_runs=10)
    # jobs_root = ceil(100/10) = 10; comp qty = ceil(4*10)*10 = 400
    # jobs_comp = ceil(400/(10*10)) = 4, actual_comp = 40
    report = calculate_profit(
        tree=tree, total_product_qty=100, product_typeid=999,
        bpc_max_runs=10,
    )
    # root: 10 full jobs x 100 = 1000; node: 4 full jobs x 33 = 132
    assert report.cost_jobs == pytest.approx(1000.0 + 132.0)


def test_profit_no_job_costs_zero(db):
    """No production_job_costs entries -> zero job costs (not crash)."""
    _seed_two_level(db)
    tree = build_scenario_tree(bp_typeid=950, total_product_qty=100,
                               me=0, bpc_max_runs=10)
    report = calculate_profit(
        tree=tree, total_product_qty=100, product_typeid=999, bpc_max_runs=10,
    )
    assert report.cost_jobs == pytest.approx(0.0)


# ==========================================
# bpc_shortage
# ==========================================

def test_bpc_shortage(db):
    _seed_two_level(db)
    plan_id = dbm.create_production_plan(
        label="Дефицит", product_typeid=999, run_count=10,
        blueprint_bp_typeid=950, blueprint_kind="bpc", activity="manufacturing",
    )
    # BPC: quantity=1, max_runs=10 -> capacity = 10 runs
    dbm.upsert_blueprint(950, "bpc", max_runs=10, quantity=1)

    report = calculate_profit(
        tree=[], total_product_qty=100, product_typeid=999,
        scenario_id=plan_id,
    )
    # jobs = run_count = 10, actual = 100 > capacity 10 -> shortage 90
    assert report.bpc_shortage == 90


def test_no_shortage_with_sufficient_bpc(db):
    _seed_two_level(db)
    plan_id = dbm.create_production_plan(
        label="Хватает", product_typeid=999, run_count=1,
        blueprint_bp_typeid=950, blueprint_kind="bpc", activity="manufacturing",
    )
    # quantity=2 x max_runs=100 -> capacity = 200 >= actual(100)
    dbm.upsert_blueprint(950, "bpc", max_runs=100, quantity=2)

    report = calculate_profit(
        tree=[], total_product_qty=100, product_typeid=999,
        scenario_id=plan_id,
    )
    assert report.bpc_shortage == 0


# ==========================================
# Invention plans
# ==========================================

def _seed_invention_sde(db, probability=0.34):
    """
    T1 BP 500 -> invention -> T2 BP 600 -> product 888 (pq=20).
    Invention materials of 500: 1001 x10, 1002 x5.
    """
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (600, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (600, 'manufacturing', 300.0, 1)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (500, 'invention', 600, 10, ?)",
        (probability,),
    )
    conn.execute("INSERT INTO blueprint_products VALUES (600, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1001, 10.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1002, 5.0)")
    conn.commit()
    conn.close()


def _make_invention_plan(db, plan_label="Инвент"):
    plan_id = dbm.create_production_plan(
        label=plan_label, product_typeid=888, run_count=1,
        blueprint_bp_typeid=600, blueprint_kind="bpc", activity="manufacturing",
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
    _seed_price(db, 1001, min_sell=100.0)   # 10 x 100 = 1000
    _seed_price(db, 1002, min_sell=200.0)   # 5 x 200 = 1000
    _seed_price(db, 888, min_sell=5000.0)

    plan_id = _make_invention_plan(db)
    # Global "Skills and Implants" invention bonus (percent in app_settings);
    # the per-BP invention_skills table is a future refinement, not read here.
    dbm.update_app_settings(skills_implants_invention_bonus=10.0)

    report = calculate_profit(
        tree=[], total_product_qty=10, product_typeid=888, scenario_id=plan_id,
    )
    assert report.is_invention is True
    assert report.invention_error is None
    # chance = 0.34 * (1 + 0.10) * 1.0 = 0.374
    assert report.invention_chance == pytest.approx(0.374)
    # market inputs (datacores) carry the broker fee: 2000 * 1.03 = 2060
    # -> expected = 2060/0.374
    expected_bpc = 2060.0 / 0.374
    assert report.invention_cost == pytest.approx(expected_bpc)
    # runs=10 >= qty=10 -> 1 attempt
    assert report.cost_bpc == pytest.approx(expected_bpc)


def test_profit_invention_with_decryptor(db):
    _seed_invention_sde(db)
    _seed_price(db, 1001, min_sell=100.0)
    _seed_price(db, 1002, min_sell=200.0)
    _seed_price(db, 34203, min_sell=1000.0) # Augmentation
    _seed_price(db, 888, min_sell=5000.0)

    plan_id = dbm.create_production_plan(
        label="Инвент+декр", product_typeid=888, run_count=1,
        blueprint_bp_typeid=600, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 1,
        "t1_invention_job_cost_per_run": 0.0,
        "t2_manufacturing_job_cost_per_run": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": 34203,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })

    report = calculate_profit(
        tree=[], total_product_qty=19, product_typeid=888, scenario_id=plan_id,
    )
    # chance = 0.34 * 0.6 = 0.204
    assert report.invention_chance == pytest.approx(0.204)
    # market inputs: 2000 (datacores) + 1000 (decryptor) = 3000 * 1.03 = 3090
    expected_bpc = 3090.0 / 0.204
    # T2 BPC runs = 10 + 9 = 19 -> 1 attempt for 19 units
    assert report.cost_bpc == pytest.approx(expected_bpc)


def test_profit_invention_error_handled(db):
    """Zero chance (probability=0) -> invention_error, calculation survives."""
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
    # error message is in English (logging/GUI language switch)
    assert "chance" in report.invention_error.lower()
    assert report.invention_chance is None
    assert report.cost_bpc == 0.0