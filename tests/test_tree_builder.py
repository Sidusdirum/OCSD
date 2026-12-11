import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.tree_builder import (
    build_scenario_tree,
    apply_scenario,
)

REGION = 10000002  # DEFAULT_REGION_ID (The Forge)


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


def _seed_sde(db):
    """
    Двухуровневое дерево:
      BP 500 производит компонент 700 (10 за ран),
      материалы 500: сырьё 111 × 5.
      BP 600 производит продукт 888 (20 за ран),
      материалы 600: компонент 700 × 10.
    """
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (111, 'Raw', 'Сырьё')")
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (700, 'Comp', 'Компонент')")
    conn.execute("INSERT INTO items (typeid, name_en, name_ru) VALUES (888, 'Product', 'Продукт')")
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (600, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (500, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_activities VALUES (600, 'manufacturing', 100.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (500, 'manufacturing', 700, 10, NULL)")
    conn.execute("INSERT INTO blueprint_products VALUES (600, 'manufacturing', 888, 20, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (500, 'manufacturing', 111, 5.0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (600, 'manufacturing', 700, 10.0)")
    conn.commit()
    conn.close()


# ==========================================
# apply_scenario: валидация и количества
# ==========================================

def test_apply_scenario_validation():
    tree = [{"typeid": 1, "quantity_per_run": 1.0, "has_me": 1, "children": []}]
    with pytest.raises(ValueError, match="ME"):
        apply_scenario(tree, total_product_qty=10, me=25, bpc_max_runs=10)
    with pytest.raises(ValueError, match="bpc_max_runs"):
        apply_scenario(tree, total_product_qty=10, me=0, bpc_max_runs=0)
    with pytest.raises(ValueError, match="total_product_qty"):
        apply_scenario(tree, total_product_qty=0, me=0, bpc_max_runs=10)


def test_apply_scenario_quantities():
    tree = [{"typeid": 1, "quantity_per_run": 10.0, "has_me": 1, "children": []}]
    # qty=100, runs=20 → jobs = ceil(100/20) = 5
    # per_job = ceil(10*0.95*20) = 190, qty = 190*5 = 950
    result = apply_scenario(tree, total_product_qty=100, me=5, bpc_max_runs=20)
    assert result[0]["qty_per_job"] == 190
    assert result[0]["qty"] == 950
    assert result[0]["actual_runs"] == 100  # 5 джобов × 20 ранов

    # has_me=0 → ME игнорируется: per_job = 10*20 = 200, qty = 1000
    tree_nomme = [{"typeid": 1, "quantity_per_run": 10.0, "has_me": 0, "children": []}]
    result = apply_scenario(tree_nomme, total_product_qty=100, me=5, bpc_max_runs=20)
    assert result[0]["qty"] == 1000


# ==========================================
# build_scenario_tree: цены в узлах
# ==========================================
# Семантика (согласована с profit.py default), цены — ЗА ОДНУ ЕДИНИЦУ (display-only):
#   buy  = max_buy_price        (закупка за единицу)
#   sell = min_sell_price       (продажа за единицу)
#   produce = себестоимость за единицу (сырьё по max_buy_price, рекурсивно)

def test_tree_prices_single_level(db):
    """Дерево из сырья: buy/sell — за единицу (max_buy / min_sell)."""
    _seed_sde(db)
    _seed_price(db, 111, min_sell=100.0, max_buy=90.0)

    tree = build_scenario_tree(bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10)
    # BP 500: сырьё 111 × 5 за ран; runs=10 → 1 job → qty = ceil(5*10)*1 = 50
    assert len(tree) == 1
    node = tree[0]
    assert node["typeid"] == 111
    assert node["qty"] == 50

    assert node["buy_price"] == pytest.approx(90.0)    # 90 за единицу
    assert node["sell_price"] == pytest.approx(100.0)  # 100 за единицу
    # сырьё «производим» (children нет) → produce_unit_cost = max_buy = 90
    assert node["produce_price"] == pytest.approx(90.0)


def test_tree_prices_two_levels(db):
    """Двухуровневое дерево: produce_price компонента учитывает сырьё."""
    _seed_sde(db)
    _seed_price(db, 111, min_sell=100.0, max_buy=90.0)  # сырьё

    # дерево от BP 600: компонент 700 × 10 (produce=True, есть свой BP 500)
    tree = build_scenario_tree(bp_typeid=600, total_product_qty=20, me=0, bpc_max_runs=20)
    assert len(tree) == 1
    comp = tree[0]
    assert comp["typeid"] == 700
    # runs=20 → 1 job → qty = ceil(10*20) = 200
    assert comp["qty"] == 200

    # у компонента нет рыночных цен (мы его производим) → buy/sell пустые
    assert "buy_price" not in comp
    assert "sell_price" not in comp
    # produce_unit_cost(700) = (90×5) / pq(10) = 45 → produce_price = 45 за единицу
    assert comp["produce_price"] == pytest.approx(45.0)

    # вложенный сырьевой узел: buy — за единицу
    raw = comp["children"][0]
    assert raw["typeid"] == 111
    assert raw["buy_price"] == pytest.approx(90.0)


def test_tree_prices_missing(db):
    """Нет цен в БД → полей цен нет (модель покажет пустую ячейку)."""
    _seed_sde(db)
    tree = build_scenario_tree(bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10)
    node = tree[0]
    assert "buy_price" not in node
    assert "sell_price" not in node
    assert "produce_price" not in node


def test_tree_strategy_buy_nodes(db):
    """Узлы 'покупаем' (produce=False) не имеют produce_price."""
    _seed_sde(db)
    _seed_price(db, 111, min_sell=100.0, max_buy=90.0)

    tree = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10,
        strategy_map={111: False},
    )
    node = tree[0]
    assert node["produce"] is False
    assert node["buy_price"] == pytest.approx(90.0)
    assert "produce_price" not in node


def test_tree_prices_consistent_with_profit(db):
    """Дерево: buy за единицу; profit.cost_materials = закупка на весь объём."""
    _seed_sde(db)
    _seed_price(db, 111, min_sell=100.0, max_buy=90.0)

    tree = build_scenario_tree(bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10)

    from src.core.profit import calculate_profit
    report = calculate_profit(
        tree=tree, total_product_qty=10, product_typeid=700,
        price_mode="default",
    )
    # в default-режиме закупка (side="sell") = max_buy_price → 90 × qty сырья
    expected_materials = 90.0 * tree[0]["qty"]
    assert report.cost_materials == pytest.approx(expected_materials)
    # колонка Buy в дереве — ЗА ЕДИНИЦУ (display-only): равна unit max_buy
    assert tree[0]["buy_price"] == pytest.approx(90.0)