import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from tests.db_helpers import connect_test_db
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit, ProfitReport
from src.core.invention import calculate_invention_cost, derive_plan_volume

REGION = 10000002  # DEFAULT_REGION_ID

def _seed_price(db, typeid, min_sell=None, max_buy=None,
                buy_pct=None, sell_pct=None):
    conn = connect_test_db(db)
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
    conn = connect_test_db(db)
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
        run_price=5.0,     # live override: per-run rate (5 ISK/run)
        bpc_max_runs=20,
    )
    # materials: purchase by max_buy (default, side="sell") = 5 * 100 = 500
    assert report.cost_materials == pytest.approx(500.0)
    # root jobs (fallback): pq=1 (no plan) -> jobs = ceil(20/(20*1)) = 1;
    # actual_runs = jobs * max_runs = 1 * 20 = 20; money = run_price * runs = 5 * 20
    assert report.cost_runs == pytest.approx(100.0)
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
    """Root jobs are derived from the plan's run_count (number of runs)."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_run_price(888, 5.0)     # run price of the PRODUCT (per run; 5*20=100 per full job)

    plan_id = dbm.create_production_plan(
        label="Тест", product_typeid=888, run_count=60,
        blueprint_bp_typeid=777, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.upsert_blueprint(777, "bpc", me=0, max_runs=20, bpc_cost=5000.0)

    report = calculate_profit(tree=[], total_product_qty=60,
                              product_typeid=888, scenario_id=plan_id)
    # run_count=60 runs / runs_per_job=20 -> 3 jobs; actual_runs=60; money = 5 * 60
    assert report.cost_runs == pytest.approx(5.0 * 60)
    # BPC: bpc_cost * jobs = 5000 * 3
    assert report.cost_bpc == pytest.approx(15000.0)

def test_profit_money_in_executed_runs_capacity(db):
    """Money basis (16.12.2026): money = за ФАКТИЧЕСКИ ВЫПОЛНЕННЫЕ раны.

    БПЦ всегда крутится полными ранами: run_count=45, max_runs=20 -> jobs=3,
    выполнено = ёмкость = 3*20 = 60 ранов. Money = rate * 60 = 600.
    (Старый базис «rate * run_count» давал 450 — недозачёт против ёмкости.)
    """
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_run_price(888, 10.0)   # per-run rate
    plan_id = dbm.create_production_plan(
        label="Некратный", product_typeid=888, run_count=45,
        blueprint_bp_typeid=777, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.upsert_blueprint(777, "bpc", me=0, max_runs=20)
    report = calculate_profit(tree=[], total_product_qty=45 * 20,
                              product_typeid=888, scenario_id=plan_id,
                              bpc_max_runs=20)
    # jobs = ceil(45/20) = 3 -> выполнено 60 ранов -> money = 600
    assert report.cost_runs == pytest.approx(600.0)

def test_profit_root_run_price_override(db):
    """Explicit run_price overrides the DB value (live calc)."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_run_price(888, 5.0)

    report = calculate_profit(
        tree=[], total_product_qty=20, product_typeid=888,
        run_price=0.35, bpc_max_runs=20,
    )
    # override wins over DB (5); actual_runs = 1 * 20 = 20; money = 0.35 * 20 = 7
    assert report.cost_runs == pytest.approx(7.0)

def test_profit_root_run_price_from_db(db):
    """Without override the job cost comes from run_costs."""
    _seed_sde(db)
    _seed_price(db, 888, min_sell=1000.0)
    dbm.set_run_price(888, 2.1)

    report = calculate_profit(
        tree=[], total_product_qty=20, product_typeid=888, bpc_max_runs=20,
    )
    # no plan -> fallback jobs = 1; actual_runs = 20; money = 2.1 * 20 = 42
    assert report.cost_runs == pytest.approx(42.0)

def test_profit_root_product_quantity_override(db):
    """Explicit root_product_quantity is accounted for in jobs (fallback path)."""
    _seed_price(db, 888, min_sell=1000.0)
    report = calculate_profit(
        tree=[], total_product_qty=1000, product_typeid=888,
        bpc_max_runs=10, run_price=0.1,
        root_product_quantity=100,
    )
    # jobs = ceil(1000/(10*100)) = 1; actual_runs = 1 * 10 = 10; money = 0.1 * 10 = 1
    assert report.cost_runs == pytest.approx(1.0)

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
        scenario_id=999999, run_price=10.0,
    )
    # runs=1 -> actual=1... but job cost is per FULL job: 10 * jobs(1) = 10
    assert report.cost_runs == pytest.approx(10.0)

# ==========================================
# Per-node job costs (job cost = item property, per full job)
# ==========================================

def _seed_two_level(db):
    """
    Root BP 950 -> product 999 (pq=1), material 901 x4.
    Comp BP 900 -> product 901 (pq=10), material 902 x2.
    """
    conn = connect_test_db(db)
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

def test_profit_per_node_run_costs(db):
    """cost_runs = root + produced nodes; node cost from run_costs."""
    _seed_two_level(db)
    dbm.upsert_blueprint(900, "bpc", me=0, max_runs=10)
    dbm.set_run_price(999, 10.0)   # root product 999 (per run; 10*10=100 per full job)
    dbm.set_run_price(901, 3.3)    # component product 901 (per run; 3.3*10=33 per full job)

    tree = build_scenario_tree(bp_typeid=950, total_product_qty=100,
                               me=0, bpc_max_runs=10)
    # jobs_root = ceil(100/10) = 10; comp qty = ceil(4*10)*10 = 400
    # jobs_comp = ceil(400/(10*10)) = 4, actual_comp = 40
    report = calculate_profit(
        tree=tree, total_product_qty=100, product_typeid=999,
        bpc_max_runs=10,
    )
    # root: actual_runs=100 -> 10 * 100 = 1000; node: actual_runs=40 -> 3.3 * 40 = 132
    assert report.cost_runs == pytest.approx(1000.0 + 132.0)

def test_profit_no_run_costs_zero(db):
    """No run_costs entries -> zero job costs (not crash)."""
    _seed_two_level(db)
    tree = build_scenario_tree(bp_typeid=950, total_product_qty=100,
                               me=0, bpc_max_runs=10)
    report = calculate_profit(
        tree=tree, total_product_qty=100, product_typeid=999, bpc_max_runs=10,
    )
    assert report.cost_runs == pytest.approx(0.0)

# ==========================================
# bpc_shortage
# ==========================================

def test_bpc_shortage(db):
    _seed_two_level(db)
    plan_id = dbm.create_production_plan(
        label="Дефицит", product_typeid=999, run_count=100,
        blueprint_bp_typeid=950, blueprint_kind="bpc", activity="manufacturing",
    )
    # BPC: quantity=1, max_runs=10 -> capacity = 10 runs
    dbm.upsert_blueprint(950, "bpc", max_runs=10, quantity=1)

    report = calculate_profit(
        tree=[], total_product_qty=100, product_typeid=999,
        scenario_id=plan_id,
    )
    # run_count=100 runs / runs_per_job=10 -> 10 jobs, actual=100 > capacity 10 -> shortage 90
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
    conn = connect_test_db(db)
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
    # plan_invention хранит только структурные параметры; цены ранов —
    # свойство предмета в run_costs (решение №2).
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500,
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
    # Market inputs (datacores) carry the broker fee: 2000 * 1.03 = 2060.
    # Invention run price = run_costs(T1-продукт, 'invention') = 0 (не задан).
    # attempt_cost = 2060; деньги инвента = attempt_cost * attempts (реальные
    # траты за ВСЕ попытки): 2060 * 1 = 2060. (expected_cost = 2060/0.374 —
    # аналитическая метрика «за один BPC», НЕ списываемая сумма.)
    assert report.invention_attempt_cost == pytest.approx(2060.0)
    assert report.cost_bpc == pytest.approx(2060.0)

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
        "t1_bp_typeid": 500,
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
    # market inputs: 2000 (datacores) + 1000 (decryptor) = 3000 * 1.03 = 3090;
    # invention run price = run_costs(T1-продукт, 'invention') = 0 (не задан)
    # деньги инвента = attempt_cost * attempts = 3090 * 1 = 3090
    assert report.invention_attempt_cost == pytest.approx(3090.0)
    assert report.cost_bpc == pytest.approx(3090.0)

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


def test_t2_economy_ignores_t1_manufacturing_price(db):
    """T2-экономика: цена manufacturing рана T1 BPC никуда не идёт.

    Три ячейки run_costs — три роли (решение №2, 16.12.2026):
      run_costs(T1-продукт, 'manufacturing') = 777 — экономика T1-планов
        (в T2 НЕ участвует);
      run_costs(T1-продукт, 'invention') = 20 — инвент-составляющая T2;
      run_costs(T2-продукт, 'manufacturing') = 50 — manufacturing-раны T2.
    """
    _seed_invention_sde(db)
    # T1 BP 500 имеет manufacturing-строку: продукт 100
    conn = connect_test_db(db)
    conn.execute("INSERT INTO blueprint_activities VALUES (500, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (500, 'manufacturing', 100, 1, NULL)")
    conn.commit()
    conn.close()

    _seed_price(db, 1001, min_sell=100.0)
    _seed_price(db, 1002, min_sell=200.0)
    dbm.set_run_price(100, 777.0)                        # T1 manufacturing
    dbm.set_run_price(888, 50.0)                         # T2 manufacturing
    dbm.set_run_price(100, 20.0, activity="invention")   # инвент

    plan_id = dbm.create_production_plan(
        label="T2 цены", product_typeid=888, run_count=10,
        blueprint_bp_typeid=600, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.save_plan_invention(plan_id, {
        "t1_bp_typeid": 500,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })

    virtual = calculate_invention_cost(
        t1_bp_typeid=500, decryptor_typeid=None, invention_run_price=20.0)
    vol = derive_plan_volume(run_count=10, product_quantity=20, virtual=virtual)
    report = calculate_profit(
        tree=[], total_product_qty=vol.total_items, product_typeid=888,
        scenario_id=plan_id, plan_volume=vol,
    )

    # chance=0.34, attempts=10 -> t2_bpcs=3; runs_per_copy=10; root_runs=30
    # деньги manufacturing = 50 * 30 = 1500 — T1-цена (777) НЕ участвует:
    assert report.cost_runs == pytest.approx(1500.0)
    # деньги invention = attempt_cost * attempts = (20 + 2060) * 10 = 20800
    assert report.invention_attempts == 10
    assert report.invention_cost == pytest.approx(20800.0)

# ==========================================
# Step 9 / Step 10 coverage
# ==========================================

def test_calc_node_bpc_costs_step10():
    """Step 10: component BPC bpc_cost summed per launch (tax-free)."""
    from src.core.profit import _calc_node_bpc_costs
    tree = [
        {"produce": True, "has_own_bp": True, "bpc_cost": 1000.0,
         "jobs_needed": 4, "children": []},
        {"produce": True, "has_own_bp": True, "bpc_cost": 500.0,
         "jobs_needed": 2, "children": []},
        {"produce": False, "has_own_bp": False, "children": []},
    ]
    # 1000*4 + 500*2 = 5000; purchased node contributes 0
    assert _calc_node_bpc_costs(tree) == pytest.approx(5000.0)

def test_invention_attempt_cost_breakdown_step9():
    """Step 9: VirtualT2BPC exposes the per-attempt cost breakdown."""
    from src.core.invention import compute_virtual_t2_bpc
    v = compute_virtual_t2_bpc(
        t1_bp_typeid=500, t2_bp_typeid=600, t2_product_typeid=888,
        base_chance=0.5,
        datacores=[{"typeid": 1001, "quantity": 10}],
        datacore_prices={1001: 100.0},
        decryptor_price=50.0,
        invention_run_price=20.0,
        market_fee_multiplier=1.03,
    )
    assert v.datacore_cost == pytest.approx(1000.0)      # 10 * 100
    assert v.decryptor_cost == pytest.approx(50.0)
    assert v.invention_run_cost == pytest.approx(20.0)   # tax-free
    assert v.market_broker_cost == pytest.approx((1000.0 + 50.0) * 0.03)
    assert v.attempt_cost == pytest.approx(20.0 + (1000.0 + 50.0) * 1.03)