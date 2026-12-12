"""Settings integration tests: structure ME bonus + global invention bonus.

Covers:
  - tree_builder: structure_me_bonus reduces the ROOT product's material
    usage (applied after BPC ME), base==1 exception follows the bonus,
    per-node materials are NOT bonus-affected (future story);
  - invention: calculate_invention_cost uses the global app_settings bonus
    (percent -> fraction); the per-BP invention_skills table is not read;
  - db_manager: create/update production_plan with structure_me_bonus_key,
    resolve_structure_me_bonus;
  - aggregate: a plan with a bonus key gets reduced purchases in the pool.
"""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.tree_builder import build_scenario_tree
from src.core.invention import calculate_invention_cost
from src.core.aggregate import aggregate_active_plans

REGION = 10000002


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _activate(db, plan_id):
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE production_plan SET is_active = 1 WHERE id = ?", (plan_id,))
    conn.commit()
    conn.close()


def _seed_price(db, typeid, min_sell=None, max_buy=None):
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT OR REPLACE INTO price_snapshots "
        "(typeid, region_id, min_sell_price, max_buy_price) VALUES (?, ?, ?, ?)",
        (typeid, REGION, min_sell, max_buy),
    )
    conn.commit()
    conn.close()


def _seed_two_level_world(db):
    """
    bp 500 -> product 600 (pq=1), material 700 base 10;
    bp 501 -> product 700 (pq=1), material 702 base 5;
    BPC 500: max_runs=10, me=0.
    """
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (501, 100)")
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (500, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (501, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (500, 'manufacturing', 600, 1, NULL)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (501, 'manufacturing', 700, 1, NULL)")
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (500, 'manufacturing', 700, 10.0)")
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (501, 'manufacturing', 702, 5.0)")
    conn.commit()
    conn.close()


def _find_node(tree, typeid):
    for n in tree:
        if n["typeid"] == typeid:
            return n
        found = _find_node(n.get("children", []), typeid)
        if found:
            return found
    return None


# ==========================================
# tree_builder: structure ME bonus
# ==========================================

def test_structure_bonus_reduces_root_materials(db):
    _seed_two_level_world(db)
    dbm.upsert_blueprint(500, "bpc", max_runs=10)

    tree_plain = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10,
        jobs_root_override=1)
    tree_bonus = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10,
        jobs_root_override=1, structure_me_bonus=10.0)

    # per_job = ceil(10 * 1 * 1 * 10) = 100 plain; ceil(10 * 0.9 * 10) = 90 bonus
    assert _find_node(tree_plain, 700)["qty"] == 100
    assert _find_node(tree_bonus, 700)["qty"] == 90


def test_structure_bonus_applies_after_bpc_me(db):
    _seed_two_level_world(db)
    dbm.upsert_blueprint(500, "bpc", max_runs=10, me=10)

    tree = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        jobs_root_override=1, structure_me_bonus=10.0)

    # factors multiply: ceil(10 * 0.9 * 0.9 * 10) = 81
    assert _find_node(tree, 700)["qty"] == 81


def test_structure_bonus_follows_base_one_exception(db):
    """base==1 materials are NOT reduced by ME; the bonus follows the rule."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (510, 100)")
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (510, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (510, 'manufacturing', 610, 1, NULL)")
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (510, 'manufacturing', 710, 1.0)")
    conn.commit()
    conn.close()

    tree = build_scenario_tree(
        bp_typeid=510, total_product_qty=10, me=0, bpc_max_runs=10,
        jobs_root_override=1, structure_me_bonus=50.0)

    # without the exception it would be ceil(1 * 0.5 * 10) = 5
    assert _find_node(tree, 710)["qty"] == 10


def test_structure_bonus_does_not_affect_node_materials(db):
    """Per-node ME is a future story: the bonus must NOT cascade."""
    _seed_two_level_world(db)
    dbm.upsert_blueprint(500, "bpc", max_runs=10)

    tree = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10,
        jobs_root_override=1, structure_me_bonus=10.0)

    node700 = _find_node(tree, 700)
    node702 = _find_node(tree, 702)
    # root material shrinks (qty 90), but the node's own material formula
    # is untouched: per_job = ceil(5 * 1 * 1) = 5 regardless of the bonus
    assert node700["qty"] == 90
    assert node702["qty_per_job"] == 5
    # node jobs follow the shrunk parent qty: ceil(90 / (1 * 1)) = 90
    assert node702["qty"] == 5 * 90


def test_structure_bonus_out_of_range(db):
    with pytest.raises(ValueError):
        build_scenario_tree(
            bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10,
            structure_me_bonus=150.0)
    with pytest.raises(ValueError):
        build_scenario_tree(
            bp_typeid=500, total_product_qty=10, me=0, bpc_max_runs=10,
            structure_me_bonus=-1.0)


# ==========================================
# invention: global Skills & Implants bonus
# ==========================================

def _seed_invention_world(db):
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (500, 100)")
    conn.execute("INSERT INTO blueprints VALUES (600, 100)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (500, 'invention', 600, 10, 0.34)")
    conn.commit()
    conn.close()


def test_invention_uses_global_bonus(db):
    _seed_invention_world(db)

    # default: no bonus -> base chance
    v = calculate_invention_cost(t1_bp_typeid=500)
    assert v.success_chance == pytest.approx(0.34)

    # global bonus 20% -> 0.34 * 1.20 = 0.408
    dbm.update_app_settings(skills_implants_invention_bonus=20.0)
    v = calculate_invention_cost(t1_bp_typeid=500)
    assert v.success_chance == pytest.approx(0.408)


def test_invention_ignores_per_bp_table(db):
    """The invention_skills table is a future refinement: not read."""
    _seed_invention_world(db)
    dbm.set_invention_skill_bonus(500, 0.10)
    dbm.update_app_settings(skills_implants_invention_bonus=20.0)

    v = calculate_invention_cost(t1_bp_typeid=500)
    # 0.34 * (1 + 0.20 global) — the table's 0.10 is ignored
    assert v.success_chance == pytest.approx(0.408)


def test_invention_explicit_bonus_still_wins(db):
    """Live-calc override (editor preview path) keeps working."""
    _seed_invention_world(db)
    dbm.update_app_settings(skills_implants_invention_bonus=20.0)

    v = calculate_invention_cost(t1_bp_typeid=500, skill_bonus=0.0)
    assert v.success_chance == pytest.approx(0.34)


# ==========================================
# db_manager: plan bonus key + resolve
# ==========================================

def test_plan_bonus_key_crud(db):
    pid = dbm.create_production_plan(
        "План", 600, 1, 500, "bpc", "manufacturing")
    assert dbm.get_production_plan(pid)["structure_me_bonus_key"] == "none"

    with pytest.raises(ValueError):
        dbm.create_production_plan(
            "План2", 600, 1, 500, "bpc", "manufacturing",
            structure_me_bonus_key="bogus")

    dbm.update_production_plan(pid, structure_me_bonus_key="t1_ships")
    assert dbm.get_production_plan(pid)["structure_me_bonus_key"] == "t1_ships"

    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, structure_me_bonus_key="bogus")


def test_resolve_structure_me_bonus(db):
    dbm.update_app_settings(structure_me_bonus_t1=7.5)
    assert dbm.resolve_structure_me_bonus("t1_ships") == pytest.approx(7.5)
    assert dbm.resolve_structure_me_bonus("none") == 0.0
    assert dbm.resolve_structure_me_bonus(None) == 0.0
    assert dbm.resolve_structure_me_bonus("upwell") == 0.0


# ==========================================
# aggregate: bonus changes pool purchases
# ==========================================

def test_pool_purchases_reflect_plan_bonus(db):
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (777, 100)")
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (777, 'manufacturing', 100.0, 1)")
    conn.execute(
        "INSERT INTO blueprint_products VALUES (777, 'manufacturing', 888, 20, NULL)")
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (777, 'manufacturing', 111, 10.0)")
    conn.commit()
    conn.close()
    _seed_price(db, 111, max_buy=1.0)

    dbm.upsert_blueprint(777, "bpc", max_runs=20)
    dbm.update_app_settings(structure_me_bonus_t1=10.0)

    # plan WITH bonus: per_job = ceil(10 * 0.9 * 20) = 180
    p1 = dbm.create_production_plan(
        "Бонус", 888, 1, 777, "bpc", "manufacturing",
        structure_me_bonus_key="t1_ships")
    _activate(db, p1)

    # plan WITHOUT bonus: per_job = ceil(10 * 20) = 200
    p2 = dbm.create_production_plan(
        "Без бонуса", 888, 1, 777, "bpc", "manufacturing")
    _activate(db, p2)

    pool = aggregate_active_plans()
    assert pool.purchases[111].qty == 180 + 200
    assert pool.purchases[111].total_cost == pytest.approx(380.0)