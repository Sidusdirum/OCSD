"""Step 6 tests: pool aggregation of active plans."""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.aggregate import aggregate_active_plans

REGION = 10000002


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _seed_price(db, typeid, min_sell=None, max_buy=None):
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT OR REPLACE INTO price_snapshots "
        "(typeid, region_id, min_sell_price, max_buy_price) VALUES (?, ?, ?, ?)",
        (typeid, REGION, min_sell, max_buy),
    )
    conn.commit()
    conn.close()


def _activate(db, plan_id):
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE production_plan SET is_active = 1 WHERE id = ?", (plan_id,))
    conn.commit()
    conn.close()


def _seed_manufacturing(db):
    """BP 777 -> product 888 (pq=20 per run), material 111 x10."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (777, 'manufacturing', 111, 10.0)")
    conn.commit()
    conn.close()


def test_empty_pool(db):
    pool = aggregate_active_plans()
    assert pool.plans_count == 0
    assert pool.profit == 0.0
    assert pool.purchases == {}
    assert pool.jobs == {}


def test_pool_sums_two_plans(db):
    """Self-consistent check: expectations derived from the same formulas
    the code uses, plus hard checks of the key numbers."""
    _seed_manufacturing(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=5.0)

    # план 1: run_count=20 runs, runs_per_job=20 -> 1 job, pq=20 -> 400 items
    p1 = dbm.create_production_plan(
        "План 1", 888, 20, 777, "bpc", "manufacturing")
    dbm.upsert_blueprint(777, "bpc", max_runs=20)
    dbm.set_run_price(888, 5.0)     # per-run price (5*20 = 100 per full job)
    _activate(db, p1)

    # план 2: run_count=40 runs, runs_per_job=20 -> 2 jobs, 800 items
    p2 = dbm.create_production_plan(
        "План 2", 888, 40, 777, "bpc", "manufacturing")
    _activate(db, p2)

    pool = aggregate_active_plans()
    assert pool.plans_count == 2
    assert set(pool.plan_ids) == {p1, p2}

    # --- reference values (same formulas as the code) ---
    net_factor = 1 - (2.5 + 3.0) / 100          # taxes from app_settings
    plan1_items = 20 * 20                       # run_count*pq
    plan2_items = 40 * 20
    revenue_net = (plan1_items + plan2_items) * 1000.0 * net_factor

    # materials: per_job = ceil(10 * 20) = 200 per job
    materials = 5.0 * (200 * 1 + 200 * 2)
    # runs: run_price * runs (plan1: 20 runs, plan2: 40 runs)
    run_costs = 5.0 * (20 + 40)
    # broker fee on market purchases (materials): 3000 * 3% = 90
    buy_broker = materials * 0.03

    expected_profit = revenue_net - materials - buy_broker - run_costs


    # hard checks of key numbers
    assert plan1_items == 400
    assert plan2_items == 800
    assert revenue_net == pytest.approx((400 + 800) * 1000.0 * 0.945)
    assert materials == pytest.approx(3000.0)   # было 1500 - ошибка счёта
    assert run_costs == pytest.approx(300.0)

    assert pool.revenue_net == pytest.approx(revenue_net)

    # --- DIAGNOSTICS (временно) ---
    for pid, r in pool.reports.items():
        print(f"plan {pid}: gross={r.revenue_gross_default} "
              f"net={r.revenue_net_default} materials={r.cost_materials} "
              f"bpc={r.cost_bpc} jobs={r.cost_runs} "
              f"total={r.cost_total} profit={r.profit}")
    print(f"POOL: revenue_net={pool.revenue_net} cost_total={pool.cost_total} "
          f"profit={pool.profit}")

    assert pool.profit == pytest.approx(expected_profit)

    assert pool.cost_total == pytest.approx(materials + buy_broker + run_costs)

    # jobs aggregated by activity: runs = planned runs, cost = run_price * runs
    assert pool.jobs["manufacturing"].runs == 60       # 20 + 40
    assert pool.jobs["manufacturing"].cost == pytest.approx(300.0)

    # margin derived from sums
    assert pool.margin_percent == pytest.approx(
        pool.profit / pool.revenue_net * 100.0
    )



def test_pool_purchases_aggregated(db):
    _seed_manufacturing(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=5.0)

    p1 = dbm.create_production_plan("П1", 888, 1, 777, "bpc", "manufacturing")
    dbm.upsert_blueprint(777, "bpc", max_runs=20)
    _activate(db, p1)

    pool = aggregate_active_plans()
    pur = pool.purchases.get(111)
    assert pur is not None
    # 1 job x 20 runs, per_job = ceil(10*20) = 200
    assert pur.qty == 200
    assert pur.total_cost == pytest.approx(5.0 * 200)
    assert pur.avg_price == pytest.approx(5.0)


def test_pool_invention_aggregated(db):
    """Invention plan: attempts, expected_cost and datacores aggregated."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (600, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (600, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (500, 'invention', 600, 10, 0.34)")
    conn.execute("INSERT INTO blueprint_products VALUES (600, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1001, 10.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1002, 5.0)")
    conn.commit()
    conn.close()

    _seed_price(db, 1001, min_sell=100.0)
    _seed_price(db, 1002, min_sell=200.0)
    _seed_price(db, 888, min_sell=5000.0)

    p1 = dbm.create_production_plan(
        "Инвент", 888, 10, 600, "bpc", "manufacturing")
    dbm.save_plan_invention(p1, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 10,
        "t1_invention_run_price": 0.0,
        "t2_manufacturing_run_price": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })
    _activate(db, p1)

    pool = aggregate_active_plans()
    inv = pool.inventions.get(600)
    assert inv is not None
    # Run-centric volume model (derive_plan_volume):
    #   attempts = run_count(10) = 10  (invention run = 1 attempt)
    #   t2_bpcs  = int(10 * 0.34) = 3  -> total_items = 3 * 10 * 20 = 600
    assert inv.attempts == 10
    # chance = 0.34; market inputs carry the broker fee:
    # cost per attempt = (10*100 + 5*200) * 1.03 / 0.34 = 2060/0.34
    # expected_cost = cost per attempt * ALL attempts
    assert inv.expected_cost == pytest.approx(10 * (2060.0 / 0.34))
    # datacores: qty per attempt * attempts
    assert inv.datacores == {1001: 100, 1002: 50}


def test_pool_ignores_inactive_plans(db):
    _seed_manufacturing(db)
    p1 = dbm.create_production_plan("П1", 888, 1, 777, "bpc", "manufacturing")
    dbm.upsert_blueprint(777, "bpc", max_runs=20)
    # план НЕ активен
    pool = aggregate_active_plans()
    assert pool.plans_count == 0
    assert p1 not in pool.plan_ids

def test_pool_invention_full_volume_and_inputs(db):
    """Regression: a T2 plan in the pool must use the FULL invention output
    volume (not 1 item) and must list datacores in purchases."""
    import src.db.db_manager as dbm
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (600, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (600, 'manufacturing', 300.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (500, 'invention', 600, 10, 0.5)")
    conn.execute("INSERT INTO blueprint_products VALUES (600, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (600, 'manufacturing', 700, 2.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1001, 10.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'invention', 1002, 5.0)")
    conn.commit()
    conn.close()

    _seed_price(db, 700, max_buy=1.0)
    _seed_price(db, 1001, max_buy=1.0)
    _seed_price(db, 1002, max_buy=1.0)
    _seed_price(db, 888, min_sell=1000.0)

    pid = dbm.create_production_plan(
        "T2 план", 888, 30, 600, "bpc", "manufacturing")
    dbm.save_plan_invention(pid, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 10,
        "t1_invention_run_price": 0.0,
        "t2_manufacturing_run_price": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })
    _activate(db, pid)

    pool = aggregate_active_plans()
    assert pool.plans_count == 1

    # attempts = run_count(30) = 30, chance 0.5 -> 15 T2 BPCs, virtual runs 10, pq 20
    # total items = 15*10*20 = 3000; material 700: base 2, parent me=2,
    # per_job = ceil(2*0.98*10) = 20, qty = 20 * 15 = 300
    assert pool.purchases[700].qty == 300

    # datacores are invention inputs -> must appear in purchases
    assert 1001 in pool.purchases and pool.purchases[1001].qty == 10 * 30
    assert 1002 in pool.purchases and pool.purchases[1002].qty == 5 * 30