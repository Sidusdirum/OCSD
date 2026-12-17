"""Тесты движка глобального неттинга (фаза 7, Фаза B — чистый MRP).

Мир (синтетика, без data/):
  SDE: bp 100 -> продукт 200 (pq=10), материал 300 x2;
       bp 101 -> продукт 300 (pq=5), материал 400 x3 (чистое сырьё, без bp).
  Main: BPC-записи 100/101 (max_runs=10); планы.

Модель Фазы B (чистый MRP): производство = план. produced(X) = есть план
на X (выпуск > 0). Запись НЕ гард (его гарантирует редактор): предмет с
записью, но без плана — ЗАКУПЕН. Сырьё производимого предмета идёт из
его собственного плана (by_plan), не каскадом. Непокрытая потребность
(потребность > выпуск) — закуп (вариант а); излишек выпуска (выпуск >
потребность) — на продажу (plan_surpluses, склад).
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


def _seed_basic_world(db):
    conn = connect_test_db(db)
    for sql in [
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprints VALUES (101, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (101, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_products VALUES (101, 'manufacturing', 300, 5, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        "INSERT INTO blueprint_materials VALUES (101, 'manufacturing', 400, 3.0)",
    ]:
        conn.execute(sql)
    conn.commit()
    conn.close()
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(101, "bpc", max_runs=10)


# ---------------------------------------------------------------------------
# Тест 1: план производит компонент, излишек — на продажу, сырьё — закуп
# ---------------------------------------------------------------------------

def test_plan_output_produces_component_surplus_and_raw_buy(db):
    """P2 производит 300 (выпуск 200); P1 потребляет 300 x20. Неттинг: 300
    производится (выпуск покрывает потребность), излишек 180 — на продажу;
    сырьё 400 закупается из дерева P2 (120), не двойным счётом."""
    _seed_basic_world(db)
    _seed_price(db, 300, min_sell=1000.0)
    _seed_price(db, 400, max_buy=100.0)
    dbm.update_app_settings(sales_tax_percent=10.0, broker_fee_percent=5.0)
    # P1: продукт 200, материал 300 x2 -> потребность 300 = 20
    pid_p1 = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_p1)
    # P2: продукт 300 (выпуск 200: jobs=4 * rpj=10 * pq=5)
    pid_p2 = dbm.create_production_plan(
        "P2", 300, 40, 101, "bpc", "manufacturing")
    _activate(db, pid_p2)

    report = compute_global_netting(REGION)

    # 300 производится (есть план): потребность 20, выпуск (capacity) 200,
    # излишек 180.
    prod = {p.typeid: p for p in report.produce_list}
    assert 300 in prod
    assert prod[300].demand == 20
    assert prod[300].capacity == 200
    assert prod[300].surplus == 180
    # план-излишек 180 (на продажу)
    assert report.plan_surpluses.get(300) == 180
    ps = {p.typeid: p for p in report.plan_surplus_list}
    assert ps[300].receipt == 200
    assert ps[300].covered == 20
    assert ps[300].surplus == 180
    # сырьё 400 закупается из дерева P2: per_job=ceil(3*10)=30, qty=30*4=120
    buy = {b.typeid: b for b in report.buy_list}
    assert buy[400].qty == 120
    # склад: 180 * 1000 * (1 - 0.10 - 0.05) = 153000
    assert report.total_surplus_value_isks == pytest.approx(153000.0)
    assert ps[300].surplus_value_isks == pytest.approx(153000.0)


# ---------------------------------------------------------------------------
# Тест 2: запись без плана — ЗАКУП (смена поведения Фазы B)
# ---------------------------------------------------------------------------

def test_record_without_plan_is_purchased(db):
    """300 имеет запись (101), но плана на него НЕТ -> закупен (Фаза B:
    производство = план, запись не гард). Потребность 300 = 20 -> закуп 20."""
    _seed_basic_world(db)
    _seed_price(db, 400, max_buy=100.0)
    # Только P1: продукт 200, потребность 300 = 20. Плана на 300 нет.
    pid = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid)

    report = compute_global_netting(REGION)

    # 300 не производится (нет плана) — закупается целиком
    prod = {p.typeid: p for p in report.produce_list}
    assert 300 not in prod
    buy = {b.typeid: b for b in report.buy_list}
    assert buy[300].qty == 20
    # план-излишков нет; сырьё 400 не нужно (300 закупен, не произведён)
    assert not report.plan_surpluses
    assert 400 not in buy
    assert report.total_surplus_value_isks == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Тест 3: непокрытая потребность — закуп (вариант а)
# ---------------------------------------------------------------------------

def test_excess_demand_is_purchased_variant_a(db):
    """P1 потребляет 300 x80; P2 производит 300 (выпуск 50). Покрыто 50,
    излишек 0, непокрытые 30 — ЗАКУПлены (вариант а: excess не до-производится)."""
    _seed_basic_world(db)
    _seed_price(db, 400, max_buy=100.0)
    # P1: продукт 200, run_count=40 -> потребность 300 = 80 (20 * jobs_root 4)
    pid_p1 = dbm.create_production_plan(
        "P1", 200, 40, 100, "bpc", "manufacturing")
    _activate(db, pid_p1)
    # P2: продукт 300, run_count=10 -> выпуск 50 (jobs=1 * rpj=10 * pq=5)
    pid_p2 = dbm.create_production_plan(
        "P2", 300, 10, 101, "bpc", "manufacturing")
    _activate(db, pid_p2)

    report = compute_global_netting(REGION)

    # 300: потребность 80, выпуск 50, излишек 0, непокрытые 30 -> закуп
    prod = {p.typeid: p for p in report.produce_list}
    assert 300 in prod
    assert prod[300].demand == 80
    assert prod[300].capacity == 50
    assert prod[300].surplus == 0
    buy = {b.typeid: b for b in report.buy_list}
    assert buy[300].qty == 30
    # излишка нет (выпуск не покрывает всю потребность)
    assert not report.plan_surpluses.get(300)


# ---------------------------------------------------------------------------
# Тест 4: реакция-план (реакция-корень починен) — продукт реакции
#         производится через план, сырьё — закуп из его дерева
# ---------------------------------------------------------------------------

def test_reaction_plan_produces_reaction_product(db):
    """Реакция-план (product = продукт реакции) -> продукт производится
    через план (receipt > 0). Фикс реакция-корня: дерево реакция-плана
    строится из рецепта. Потребность другого плана покрыта; излишек —
    на продажу; сырьё реакции закупается из дерева реакция-плана."""
    conn = connect_test_db(db)
    for sql in [
        # manufacturing bp 100 -> 200 (pq=10), материал 300 x2 (потребитель)
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        # реакция bp 900: сырьё 400 x2 -> 300 (r_pq=6)
        "INSERT INTO blueprints VALUES (900, NULL)",
        "INSERT INTO blueprint_activities VALUES (900, 'reaction', 100.0, 0)",
        "INSERT INTO blueprint_products VALUES (900, 'reaction', 300, 6, NULL)",
        "INSERT INTO blueprint_materials VALUES (900, 'reaction', 400, 2.0)",
    ]:
        conn.execute(sql)
    conn.commit()
    conn.close()
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(900, "reaction", max_runs=1)

    # P1: продукт 200, run_count=10 -> потребность 300 = 20
    pid_p1 = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_p1)
    # Реакция-план: продукт 300, run_count=10, bp 900 (max_runs=1, r_pq=6)
    # -> выпуск 10*1*6 = 60
    pid_r = dbm.create_production_plan(
        "R", 300, 10, 900, "reaction", "reaction")
    _activate(db, pid_r)

    report = compute_global_netting(REGION)

    # 300 производится (есть реакция-план): потребность P1 (20) покрыта,
    # выпуск 60 -> излишек 40 на продажу
    prod = {p.typeid: p for p in report.produce_list}
    assert 300 in prod
    assert prod[300].demand == 20
    assert prod[300].capacity == 60
    assert prod[300].surplus == 40
    assert report.plan_surpluses.get(300) == 40
    # сырьё реакции 400 закупается из дерева реакция-плана:
    # per_job=ceil(2*1)=2, qty=2*jobs_root(10)=20
    buy = {b.typeid: b for b in report.buy_list}
    assert buy[400].qty == 20