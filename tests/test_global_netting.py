"""Тесты движка глобального неттинга (фаза 8, Фаза B — чистый MRP + deep-chain).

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

Deep-chain (18.12.2026): неттинг-цикл покрывает by_plan ∪ receipts.
План-продукт, которого нет прямым компонентом ни одного плана (например,
продукт реакции под закупленным компонентом), имеет потребность 0 — весь
его выпуск продаётся как конечный продукт. Каскад — только в производимые
(Вариант А): закупленные позиции не раскручиваются, их сырьё не нужно.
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


def _seed_deep_world(db):
    """Глубокая цепь (deep-chain): BU(200) → RCF(300) → CF(400) → сырьё(500).

    bp 100: продукт 200 (pq=10), материал 300 x2;
    bp 101: продукт 300 (pq=5), материал 400 x3;
    bp 102: продукт 400 (pq=2), материал 500 x1 (чистое сырьё).
    """
    conn = connect_test_db(db)
    for sql in [
        "INSERT INTO blueprints VALUES (100, NULL)",
        "INSERT INTO blueprints VALUES (101, NULL)",
        "INSERT INTO blueprints VALUES (102, NULL)",
        "INSERT INTO blueprint_activities VALUES (100, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (101, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_activities VALUES (102, 'manufacturing', 100.0, 1)",
        "INSERT INTO blueprint_products VALUES (100, 'manufacturing', 200, 10, NULL)",
        "INSERT INTO blueprint_products VALUES (101, 'manufacturing', 300, 5, NULL)",
        "INSERT INTO blueprint_products VALUES (102, 'manufacturing', 400, 2, NULL)",
        "INSERT INTO blueprint_materials VALUES (100, 'manufacturing', 300, 2.0)",
        "INSERT INTO blueprint_materials VALUES (101, 'manufacturing', 400, 3.0)",
        "INSERT INTO blueprint_materials VALUES (102, 'manufacturing', 500, 1.0)",
    ]:
        conn.execute(sql)
    conn.commit()
    conn.close()
    dbm.upsert_blueprint(100, "bpc", max_runs=10)
    dbm.upsert_blueprint(101, "bpc", max_runs=10)
    dbm.upsert_blueprint(102, "bpc", max_runs=10)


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
    # Выпуск плана 200 (потребителей в пуле нет) — весь излишек план-излишек
    # (на продажу; deep-chain правило: производимый без потребителей =
    # конечный продукт). 300 закупен — его план-излишка нет; сырьё 400 не
    # нужно (Вариант А: закупленная позиция не раскручивается).
    assert report.plan_surpluses.get(200) == 100
    assert not report.plan_surpluses.get(300)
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


# ---------------------------------------------------------------------------
# Тест 5 (deep-chain, репродукция): план-продукт без потребителей — виден
#         в неттинге, весь выпуск на продажу (кейс Carbon Fiber 57453)
# ---------------------------------------------------------------------------

def test_deep_chain_plan_product_without_consumers_is_sold(db):
    """Репродукция кейса CF (18.12.2026): план BU производит 200, потребляет
    RCF(300) x2; плана на RCF нет — он ЗАКУПЕН; в рецепте RCF есть CF(400),
    но CF — уровень 2 (вне by_plan). У CF есть план (выпуск 40). До фикса CF
    невидим в неттинге. После: неттинг покрывает receipts — CF виден:
    потребность 0, весь выпуск на продажу. Сырьё CF (500) закупается из его
    собственного плана."""
    _seed_deep_world(db)
    _seed_price(db, 400, min_sell=1000.0)
    dbm.update_app_settings(sales_tax_percent=10.0, broker_fee_percent=5.0)
    # P_BU: продукт 200, run_count=10 -> выпуск 100, материал 300 = 20
    pid_bu = dbm.create_production_plan(
        "P_BU", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_bu)
    # P_CF: продукт 400, run_count=20 -> выпуск 2*10*2 = 40, материал 500 = 20
    pid_cf = dbm.create_production_plan(
        "P_CF", 400, 20, 102, "bpc", "manufacturing")
    _activate(db, pid_cf)

    report = compute_global_netting(REGION)

    prod = {p.typeid: p for p in report.produce_list}
    # CF виден в неттинге (был баг — невидим)
    assert 400 in prod
    assert prod[400].demand == 0            # потребителей нет (RCF закуплен)
    assert prod[400].capacity == 40         # выпуск плана
    assert prod[400].surplus == 40          # весь выпуск — на продажу
    assert report.plan_surpluses.get(400) == 40
    # RCF закупается (плана нет); его CF не порождает потребность (Вариант А)
    buy = {b.typeid: b for b in report.buy_list}
    assert buy[300].qty == 20
    assert 400 not in buy                   # CF производится, не закупается
    # сырьё CF закупается из его собственного плана: per_job=10, qty=10*2=20
    assert buy[500].qty == 20
    # склад: 40 * 1000 * (1 - 0.10 - 0.05) = 34000
    assert report.total_surplus_value_isks == pytest.approx(34000.0)


# ---------------------------------------------------------------------------
# Тест 6 (deep-chain, гард Варианта А): уровень 2+ под закупленным родителем
#         без плана — невидим (закупленные позиции не раскручиваются)
# ---------------------------------------------------------------------------

def test_deep_item_under_purchased_parent_without_plan_is_invisible(db):
    """RCF(300) без плана — закуплен; его CF(400) уровня 2 без плана и без
    потребителей — полностью невидим в неттинге: каскад только в производимые
    (Вариант А), сырьё закупленных позиций не нужно."""
    _seed_deep_world(db)
    # Только план BU: продукт 200, материал 300 = 20.
    pid_bu = dbm.create_production_plan(
        "P_BU", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_bu)

    report = compute_global_netting(REGION)

    prod = {p.typeid: p for p in report.produce_list}
    assert 400 not in prod
    buy = {b.typeid: b for b in report.buy_list}
    assert 400 not in buy
    assert 500 not in buy                   # у CF нет плана — его сырьё не нужно
    assert buy[300].qty == 20               # RCF закупается
    assert not report.plan_surpluses.get(400)
    # Выпуск BU (200) — без потребителей, на продажу (цена не сеялась → 0 ISK)
    assert report.plan_surpluses.get(200) == 100


# ---------------------------------------------------------------------------
# Тест 7 (deep-chain): потребность глубокого предмета приходит от собственного
#         плана производимого родителя (механизм by_plan own-plan)
# ---------------------------------------------------------------------------

def test_deep_item_demand_from_produced_parent_own_plan(db):
    """Если у RCF(300) ЕСТЬ план, то CF(400) получает потребность из плана
    RCF (уровень 1 его дерева): потребность 30, выпуск 40 → излишек 10 на
    продажу. Сам 300: потребность 20 (BU), выпуск 50 → излишек 30."""
    _seed_deep_world(db)
    _seed_price(db, 400, min_sell=1000.0)
    dbm.update_app_settings(sales_tax_percent=10.0, broker_fee_percent=5.0)
    # P_BU: продукт 200, run_count=10 -> выпуск 100, материал 300 = 20
    pid_bu = dbm.create_production_plan(
        "P_BU", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_bu)
    # P_RCF: продукт 300, run_count=10 -> выпуск 1*10*5 = 50, материал 400 = 30
    pid_rcf = dbm.create_production_plan(
        "P_RCF", 300, 10, 101, "bpc", "manufacturing")
    _activate(db, pid_rcf)
    # P_CF: продукт 400, run_count=20 -> выпуск 40, материал 500 = 20
    pid_cf = dbm.create_production_plan(
        "P_CF", 400, 20, 102, "bpc", "manufacturing")
    _activate(db, pid_cf)

    report = compute_global_netting(REGION)

    prod = {p.typeid: p for p in report.produce_list}
    # 300 теперь производится (есть план): потребность 20, выпуск 50, излишек 30
    assert prod[300].demand == 20
    assert prod[300].capacity == 50
    assert prod[300].surplus == 30
    # 400: потребность 30 — из плана RCF (уровень 1 его дерева),
    # выпуск 40 → покрыто 30, излишек 10 на продажу
    assert prod[400].demand == 30
    assert prod[400].capacity == 40
    assert prod[400].surplus == 10
    assert report.plan_surpluses.get(400) == 10
    buy = {b.typeid: b for b in report.buy_list}
    assert 300 not in buy                   # RCF производится, не закупается
    assert buy[500].qty == 20               # сырьё CF — закуп из его плана
    # склад: CF излишек 10 * 1000 * 0.85 = 8500 (300/200 — без цены → 0)
    assert report.total_surplus_value_isks == pytest.approx(8500.0)


# ---------------------------------------------------------------------------
# Тест 8 (волна 2): отчёт экспонирует by_plan — потребность по планам
#         («используется в планах», shared ●, фильтр по плану неттинга)
# ---------------------------------------------------------------------------

def test_report_exposes_by_plan(db):
    """by_plan: tid -> {plan_id: qty} для предметов уровня 1 (прямых
    материалов планов). План-продукты (не прямые материалы) в by_plan нет."""
    _seed_basic_world(db)
    # P1: продукт 200, материал 300 x2 -> потребность 300 = 20
    pid_p1 = dbm.create_production_plan(
        "P1", 200, 10, 100, "bpc", "manufacturing")
    _activate(db, pid_p1)
    # P2: продукт 300 (выпуск 200), материал 400 x3 -> потребность 400 = 120
    pid_p2 = dbm.create_production_plan(
        "P2", 300, 40, 101, "bpc", "manufacturing")
    _activate(db, pid_p2)

    report = compute_global_netting(REGION)

    # 300 — прямой материал P1; 400 — прямой материал P2
    assert report.by_plan[300] == {pid_p1: 20}
    assert report.by_plan[400] == {pid_p2: 120}
    # план-продукты (200, 300-выпуск) прямыми материалами не являются —
    # 200 в by_plan нет; 300 есть только как материал P1
    assert 200 not in report.by_plan