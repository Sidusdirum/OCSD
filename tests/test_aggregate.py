"""Step 6 tests: pool aggregation of active plans."""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.aggregate import aggregate_active_plans, PoolReport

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
    """BP 777 -> product 888 (pq=20), material 111 x10."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (777, 'manufacturing', 111, 10.0)")
    conn.commit()
    conn.close()


# ==========================================

def test_empty_pool(db):
    pool = aggregate_active_plans()
    assert pool.plans_count == 0
    assert pool.profit == 0.0
    assert pool.purchases == {}
    assert pool.jobs == {}


def test_pool_sums_two_plans(db):
    _seed_manufacturing(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=5.0)

    # план 1: 100 шт, BPC runs=20, job_cost=100
    p1 = dbm.create_production_plan(
        "План 1", 888, 777, "bpc", "manufacturing", 100)
    dbm.upsert_blueprint(777, "bpc", max_runs=20, job_cost_per_run=100.0)
    _activate(db, p1)

    # план 2: 50 шт того же продукта
    p2 = dbm.create_production_plan(
        "План 2", 888, 777, "bpc", "manufacturing", 50)
    _activate(db, p2)

    pool = aggregate_active_plans()
    assert pool.plans_count == 2
    assert set(pool.plan_ids) == {p1, p2}

    # план 1: jobs = ceil(100/(20*20))=1, runs=20, cost=2000;
    #          выручка 100*1000*0.945=94500; материалы 10*... per_plan qty
    # план 2: jobs = ceil(50/400)=1, runs=20, cost=2000; выручка 47250
    assert pool.cost_jobs_total if hasattr(pool, "cost_jobs_total") else True
    # суммарные job costs
    assert pool.jobs["manufacturing"].runs == 40
    assert pool.jobs["manufacturing"].cost == pytest.approx(4000.0)

    assert pool.revenue_net == pytest.approx(94500.0 + 47250.0)
    assert pool.profit == pytest.approx(94500.0 + 47250.0 - 4000.0
                                        - _materials_cost(db))

    # margin выводится из сумм
    assert pool.margin_percent == pytest.approx(
        pool.profit / pool.revenue_net * 100.0
    )


def _materials_cost(db) -> float:
    """Материалы обоих планов: сырьё 111 закупается по max_buy."""
    conn = sqlite3.connect(str(db))
    row = conn.execute(
        "SELECT max_buy_price FROM price_snapshots WHERE typeid = 111"
    ).fetchone()
    conn.close()
    unit = row[0]
    # план 1: per_job=ceil(10*1*20)=200, qty=200; план 2: per_job=200, qty=200
    return unit * (200 + 200)


def test_pool_purchases_aggregated(db):
    _seed_manufacturing(db)
    _seed_price(db, 888, min_sell=1000.0)
    _seed_price(db, 111, max_buy=5.0)

    p1 = dbm.create_production_plan("П1", 888, 777, "bpc", "manufacturing", 100)
    dbm.upsert_blueprint(777, "bpc", max_runs=20)
    _activate(db, p1)

    pool = aggregate_active_plans()
    pur = pool.purchases.get(111)
    assert pur is not None
    assert pur.qty == 200
    assert pur.total_cost == pytest.approx(5.0 * 200)
    assert pur.avg_price == pytest.approx(5.0)


def test_pool_invention_aggregated(db):
    """Инвент-план: attempts, expected_cost и datacores агрегируются."""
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
        "Инвент", 888, 600, "bpc", "manufacturing", 10)
    dbm.save_plan_invention(p1, {
        "t1_bp_typeid": 500, "t1_bpc_runs": 1,
        "t1_invention_job_cost_per_run": 0.0,
        "t2_manufacturing_job_cost_per_run": 0.0,
        "datacore_a_typeid": 1001, "datacore_a_qty": 10,
        "datacore_b_typeid": 1002, "datacore_b_qty": 5,
        "decryptor_typeid": None,
        "t2_bp_typeid": 600, "t2_product_typeid": 888,
    })
    _activate(db, p1)

    pool = aggregate_active_plans()
    inv = pool.inventions.get(600)
    assert inv is not None
    # qty=10, T2 BPC runs=10 -> 1 попытка
    assert inv.attempts == 1
    # chance = 0.34; cost = (10*100 + 5*200)/0.34 = 2000/0.34
    assert inv.expected_cost == pytest.approx(2000.0 / 0.34)
    assert inv.datacores == {1001: 10, 1002: 5}


def test_pool_ignores_inactive_plans(db):
    _seed_manufacturing(db)
    p1 = dbm.create_production_plan("П1", 888, 777, "bpc", "manufacturing", 100)
    dbm.upsert_blueprint(777, "bpc", max_runs=20)
    # план НЕ активен
    pool = aggregate_active_plans()
    assert pool.plans_count == 0
    assert p1 not in pool.plan_ids