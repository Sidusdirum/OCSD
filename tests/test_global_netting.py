"""Тесты движка глобального неттинга (фаза 7, шаг 1).

Мир (синтетика, без data/):
  SDE: bp 100 -> продукт 200 (pq=10), материал 300 x2;
       bp 101 -> продукт 300 (pq=5), материал 400 x3 (чистое сырьё, без bp);
       реакция bp 900: сырьё 400 x2 -> продукт 300 (pq=6).
  Main: BPC-записи 100/101/102 (max_runs=10), реакция 900; планы.

Проверяется: пул потребности, сплит закуп/производство (Вариант 1 —
уважаем стратегию), ёмкость + излишек (capacity − demand), каскад сырья от
ёмкости родителя, закуп сырья без записи.
"""
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import src.db.db_manager as dbm
from tests.db_helpers import connect_test_db
from src.core.global_netting import compute_global_netting

REGION = 10000002


def _seed_price(db, typeid, min_sell=None, max_buy=None):
    conn = connect_test_db(db)
    conn.execute(
        "INSERT OR REPLACE INTO price_snapshots "
        "(typeid, region_id, min_sell_price, max_buy_price) "
        "VALUES (?, ?, ?, ?)",
        (typeid, REGION, min_sell, max_buy),
    )
    conn.commit()
    conn.close()


def _activate(db, plan_id):
    conn = connect_test_db(db)
    conn.execute(
        "UPDATE production_plan SET is_active = 1 WHERE id = ?", (plan_id,))
    conn.commit()
    conn.close()


def _seed_sde(db, statements):
    conn = connect_test_db(db)
    for sql in statements:
        conn.execute(sql)
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Мир 1: базовый неттинг + излишек component + закуп сырья
# ---------------------------------------------------------------------------

def _seed_basic_world(db):
    _seed_sde(db, [
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprints VALUES (101, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (101, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_products VALUES (101, 'manufacturing', 300, 5, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        "INSERT INTO blueprint_materials VALUES (101, 'manufacturing', 400, 3.0)",
    ])
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(101, "bpc", max_runs=10)


def test_basic_netting_surplus_and_buy(db):
    _seed_basic_world(db)
    _seed_price(db, 200, min_sell=1000.0)
    _seed_price(db, 400, max_buy=100.0)
    pid = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid)

    report = compute_global_netting(REGION)

    # 300: потребность 20 (2 * max_runs 10 * jobs_root 1), cap_per_job=50
    # (max_runs 10 * pq 5) -> capacity 50, излишек 30, jobs 1, runs 10.
    prod = {p.typeid: p for p in report.produce_list}
    assert 300 in prod
    p300 = prod[300]
    assert p300.demand == 20
    assert p300.capacity == 50
    assert p300.surplus == 30
    assert p300.jobs == 1
    assert p300.runs == 10
    assert p300.activity == "manufacturing"
    assert report.surpluses[300] == 30

    # 400: чистое сырьё (нет записи) -> закуп каскадом от ёмкости 300:
    # capacity 50 * (3/5) = 30.
    buy = {b.typeid: b for b in report.buy_list}
    assert 400 in buy
    assert buy[400].qty == 30
    # цена материалов 300 = сырьё 400 по рынку: 30 * 100 = 3000
    assert p300.material_cost_isks == pytest.approx(3000.0)
    assert buy[400].total_isks == pytest.approx(3000.0)


# ---------------------------------------------------------------------------
# Мир 2: Вариант 1 — компонент производит план A, покупает план B
# ---------------------------------------------------------------------------

def _seed_variant_world(db):
    _seed_sde(db, [
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprints VALUES (101, NULL)",
        "INSERT INTO blueprints VALUES (102, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (101, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (102, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_products VALUES (101, 'manufacturing', 300, 5, NULL)",
        "INSERT INTO blueprint_products VALUES (102, 'manufacturing', 202, 10, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        "INSERT INTO blueprint_materials VALUES (102, 'manufacturing', 300, 1.0)",
        "INSERT INTO blueprint_materials VALUES (101, 'manufacturing', 400, 1.0)",
    ])
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(101, "bpc", max_runs=10)
    dbm.upsert_blueprint(102, "bpc", max_runs=10)


def test_variant1_produce_and_buy_same_component(db):
    _seed_variant_world(db)
    _seed_price(db, 400, max_buy=100.0)
    # план A: продукт 200, материал 300 x2 (производит 300 — дефолт, запись есть)
    pid_a = dbm.create_production_plan(
        "A", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_a)
    # план B: продукт 202, материал 300 x1, стратегия {300: False} (покупает)
    pid_b = dbm.create_production_plan(
        "B", 202, 10, 102, "bpc", "manufacturing")
    _activate(db, pid_b)
    dbm.set_plan_strategy(pid_b, 300, False)

    report = compute_global_netting(REGION)

    prod = {p.typeid: p for p in report.produce_list}
    buy = {b.typeid: b for b in report.buy_list}

    # 300 производится на потребность плана A (20): capacity 50, surplus 30
    assert 300 in prod
    assert prod[300].demand == 20
    assert prod[300].capacity == 50
    assert prod[300].surplus == 30
    # 300 ALSO закупается на потребность плана B (10) — Вариант 1
    assert 300 in buy
    assert buy[300].qty == 10
    # сырьё 400 (нет записи) — закуп каскадом от capacity 300: 50 * 1/5 = 10
    assert 400 in buy
    assert buy[400].qty == 10


# ---------------------------------------------------------------------------
# Мир 3: реакция — производимый продукт реакции + закуп сырья
# ---------------------------------------------------------------------------

def _seed_reaction_world(db):
    _seed_sde(db, [
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprints VALUES (900, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (900, 'reaction', 100.0, 0)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_products VALUES (900, 'reaction', 300, 6, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        "INSERT INTO blueprint_materials VALUES (900, 'reaction', 400, 2.0)",
    ])
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(900, "reaction")


def test_reaction_produced_with_capacity_and_surplus(db):
    _seed_reaction_world(db)
    _seed_price(db, 400, max_buy=100.0)
    pid = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid)

    report = compute_global_netting(REGION)

    # 300 — продукт реакции (r_pq=6): потребность 20, cap_per_job=6
    # -> jobs=ceil(20/6)=4, capacity=24, surplus=4, runs=jobs=4 (реакция).
    prod = {p.typeid: p for p in report.produce_list}
    assert 300 in prod
    p300 = prod[300]
    assert p300.activity == "reaction"
    assert p300.demand == 20
    assert p300.capacity == 24
    assert p300.surplus == 4
    assert p300.jobs == 4
    assert p300.runs == 4
    assert report.surpluses[300] == 4

    # сырьё 400 (нет записи) — закуп каскадом: capacity 24 * (2/6) = 8
    buy = {b.typeid: b for b in report.buy_list}
    assert 400 in buy
    assert buy[400].qty == 8


# ---------------------------------------------------------------------------
# Мир 1 (базовый): стоимость излишков — sell-цена за вычетом налогов
# ---------------------------------------------------------------------------

def test_surplus_value_sell_with_taxes(db):
    """Склад (шаг 2): стоимость излишка = излишек * min_sell_price *
    (1 - sales_tax - broker_fee) — те же ставки, что в profit.py."""
    _seed_basic_world(db)
    _seed_price(db, 300, min_sell=1000.0)
    dbm.update_app_settings(sales_tax_percent=10.0, broker_fee_percent=5.0)
    pid = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid)

    report = compute_global_netting(REGION)

    # 300: излишек 30, sell 1000, net factor = 1 - 0.10 - 0.05 = 0.85
    # -> стоимость излишка = 30 * 1000 * 0.85 = 25500
    prod = {p.typeid: p for p in report.produce_list}
    assert prod[300].surplus == 30
    assert prod[300].surplus_value_isks == pytest.approx(25500.0)
    assert report.total_surplus_value_isks == pytest.approx(25500.0)