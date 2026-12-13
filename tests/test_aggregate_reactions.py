"""Roadmap step 5 tests: reaction pooling in pool aggregation.

World used by the tests:
  reaction bp 900: product 555 (product_quantity=3), raw 111 x1 per bp;
  manufacturing bp 777 -> product 888 (pq=20), material 555 x1;
  user BPC 777 (max_runs=4): one job consumes ceil(1*4) = 4 units of 555.

Per-plan reaction expansion (run_count=4 -> demand 4 of 555):
  runs = ceil(4/3) = 2; raw 111: per_run = ceil((1/3*4)/2) = 1 -> qty 2.
Pool batch (demand 4+4=8):
  runs = ceil(8/3) = 3; raw 111: per_run = ceil((8/3)/3) = 1 -> qty 3.
Summed per-plan purchases would be 4 -> pooling saves 1 unit (111).
"""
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
NET_FACTOR = 1 - (2.5 + 3.0) / 100   # taxes from app_settings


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


def _seed_reaction_world(db):
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (900, 'reaction', 0.0, 0)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (777, 'manufacturing', 555, 1.0)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (900, 'reaction', 555, 3, NULL)")
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (900, 'reaction', 111, 1.0)")
    conn.commit()
    conn.close()


def _seed_plans(db, count):
    """Plans of product 888 on BPC 777 (max_runs=4), each run_count=4 (= 1 full launch)."""
    dbm.upsert_blueprint(777, "bpc", max_runs=4)
    ids = []
    for i in range(count):
        pid = dbm.create_production_plan(
            f"Plan {i}", 888, 4, 777, "bpc", "manufacturing")
        _activate(db, pid)
        ids.append(pid)
    return ids


def test_reaction_pooling_netting(db):
    """Two plans sharing a reaction -> ONE pool batch, netted raw purchases."""
    _seed_reaction_world(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=1.0)
    _seed_plans(db, 2)

    pool = aggregate_active_plans()
    assert pool.plans_count == 2

    # --- pool batch ---
    rx = pool.reactions.get(555)
    assert rx is not None
    assert rx.demand_qty == 8
    assert rx.runs == 3                     # ceil(8/3), not 2+2 per-plan jobs
    assert rx.raw_materials == {111: 3}      # ceil artifacts netted

    # --- purchases: reaction product itself is never purchased ---
    assert 555 not in pool.purchases
    # per-plan sum would be 2+2=4; pooled batch buys 3
    assert pool.purchases[111].qty == 3
    assert pool.purchases[111].total_cost == pytest.approx(3.0)
    assert pool.purchases[111].avg_price == pytest.approx(1.0)

    # --- money: pool profit rises by the raw-material saving ---
    # per plan: items = 1*4*20 = 80; materials = 2 raw * 1.0 * 1.03 (broker)
    per_plan_profit = 80 * 1000.0 * NET_FACTOR - 2.0 * 1.03
    per_plan_cost = 2.0 * 1.03
    assert pool.cost_total == pytest.approx(2 * per_plan_cost - 1.0)
    assert pool.profit == pytest.approx(2 * per_plan_profit + 1.0)

    # --- jobs: reaction group reflects the pool batch ---
    assert pool.jobs["reaction"].runs == 3
    assert pool.jobs["reaction"].cost == pytest.approx(0.0)   # no run cost configured


def test_single_plan_pooling_keeps_numbers(db):
    """One plan: pooled batch == per-plan expansion, delta is zero."""
    _seed_reaction_world(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=1.0)
    _seed_plans(db, 1)

    pool = aggregate_active_plans()

    rx = pool.reactions.get(555)
    assert rx.demand_qty == 4
    assert rx.runs == 2                      # ceil(4/3)
    assert rx.raw_materials == {111: 2}      # same as the per-plan tree

    report = pool.reports[pool.plan_ids[0]]
    assert pool.purchases[111].qty == 2
    assert pool.cost_total == pytest.approx(report.cost_total)
    assert pool.profit == pytest.approx(report.profit)


def test_reaction_run_cost_charged_on_pool_batch(db):
    """Run cost configured for the reaction product -> charged on batch runs."""
    _seed_reaction_world(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=1.0)
    _seed_plans(db, 2)
    dbm.set_run_price(555, 10.0, activity="reaction")  # per-RUN reaction rate

    pool = aggregate_active_plans()

    assert pool.jobs["reaction"].runs == 3
    assert pool.jobs["reaction"].cost == pytest.approx(30.0)   # 3 runs * 10

    # saving of 1 raw unit (+1) minus run costs (30)
    per_plan_profit = 80 * 1000.0 * NET_FACTOR - 2.0 * 1.03
    per_plan_cost = 2.0 * 1.03
    assert pool.cost_total == pytest.approx(2 * per_plan_cost - 1.0 + 30.0)
    assert pool.profit == pytest.approx(2 * per_plan_profit + 1.0 - 30.0)


def test_inactive_plan_reactions_excluded(db):
    """Only active plans contribute reaction demand."""
    _seed_reaction_world(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=1.0)
    _seed_plans(db, 2)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "UPDATE production_plan SET is_active = 0 WHERE id = (SELECT MAX(id) "
        "FROM production_plan)")
    conn.commit()
    conn.close()

    pool = aggregate_active_plans()
    assert pool.plans_count == 1

    rx = pool.reactions.get(555)
    assert rx.demand_qty == 4
    assert rx.runs == 2
    assert pool.purchases[111].qty == 2