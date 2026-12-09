"""Step 4 tests: per-node parameters, product_quantity, reaction nodes."""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm
from src.core.tree_builder import build_scenario_tree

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


# ==========================================
# 1. Per-node ME: component ME comes from its OWN BPC
# ==========================================

def _seed_two_level(db):
    """
    Root BP 600 produces product 888 (pq=20), material: comp 700 x10.
    Comp BP 500: material raw 111 x5, product 700 (pq=10).
    """
    conn = sqlite3.connect(str(db))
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


def test_per_node_me_from_own_bpc(db):
    _seed_two_level(db)
    # user BPC for the component: ME=20, runs=10
    dbm.upsert_blueprint(500, "bpc", me=20, max_runs=10,
                         job_cost_per_run=77.0)

    # root: total=20, runs=20, me=0; root pq=20 -> jobs_root=1
    tree = build_scenario_tree(bp_typeid=600, total_product_qty=20,
                               me=0, bpc_max_runs=20)
    comp = tree[0]
    assert comp["typeid"] == 700

    # comp qty = ceil(10 * (1-0/100) * 20) * 1 = 200 (root ME, not comp ME)
    assert comp["qty"] == 200

    # comp's OWN params from its BPC entry
    assert comp["me"] == 20
    assert comp["max_runs"] == 10
    assert comp["job_cost_per_run"] == pytest.approx(77.0)
    assert comp["product_quantity"] == 10
    # jobs_comp = ceil(200 / (10*10)) = 2, actual_runs = 20
    assert comp["jobs_needed"] == 2
    assert comp["actual_runs"] == 20

    # raw under comp: per_job = ceil(5 * (1-20/100) * 10) = 40 (comp ME!)
    # qty = 40 * jobs_comp(2) = 80
    raw = comp["children"][0]
    assert raw["typeid"] == 111
    assert raw["qty"] == 80


def test_no_bpc_entry_defaults(db):
    """Without a user BPC entry: me=0, max_runs=1, job_cost=0."""
    _seed_two_level(db)
    tree = build_scenario_tree(bp_typeid=600, total_product_qty=20,
                               me=0, bpc_max_runs=20)
    comp = tree[0]
    assert comp["me"] == 0
    assert comp["max_runs"] == 1
    assert comp["job_cost_per_run"] == pytest.approx(0.0)
    # jobs_comp = ceil(200 / (1*10)) = 20
    assert comp["jobs_needed"] == 20
    raw = comp["children"][0]
    # per_job = ceil(5 * 1 * 1) = 5; qty = 5*20 = 100
    assert raw["qty"] == 100


# ==========================================
# 2. product_quantity > 1 (ammo-like)
# ==========================================

def test_product_quantity_root(db):
    """Root bp produces 100 units per run: jobs = ceil(total/(runs*pq))."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (800, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (800, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (800, 'manufacturing', 801, 100, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (800, 'manufacturing', 802, 5.0)")
    conn.commit()
    conn.close()

    # total=1000, runs=10, pq=100 -> jobs_root = ceil(1000/(10*100)) = 1
    tree = build_scenario_tree(bp_typeid=800, total_product_qty=1000,
                               me=0, bpc_max_runs=10)
    mat = tree[0]
    assert mat["typeid"] == 802
    # per_job = ceil(5*1*10) = 50; qty = 50*1 = 50
    assert mat["qty"] == 50


def test_product_quantity_component(db):
    """Component with pq>1: fewer jobs than units."""
    conn = sqlite3.connect(str(db))
    # root: product 999 pq=1, material 901 x4
    conn.execute("INSERT INTO blueprints VALUES (950, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (950, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (950, 'manufacturing', 999, 1, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (950, 'manufacturing', 901, 4.0)")
    # component: product 901 pq=50, material 902 x2
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (900, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (900, 'manufacturing', 901, 50, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'manufacturing', 902, 2.0)")
    conn.commit()
    conn.close()

    # total=100, runs=10 -> jobs_root = ceil(100/(10*1)) = 10 (root pq=1!)
    # comp qty = ceil(4*1*10) * 10 = 400
    # comp pq=50 -> jobs_comp = ceil(400/50) = 8
    tree = build_scenario_tree(bp_typeid=950, total_product_qty=100,
                               me=0, bpc_max_runs=10)
    comp = tree[0]
    assert comp["typeid"] == 901
    assert comp["qty"] == 400
    assert comp["product_quantity"] == 50
    assert comp["jobs_needed"] == 8


# ==========================================
# 3. Reaction nodes
# ==========================================

def _seed_reaction(db):
    """
    Root BP 950 produces 999 (pq=1), material 333 x5.
    333 has NO manufacturing bp; reaction BP 900: raw 111 x2 -> 333 x10.
    """
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO blueprints VALUES (950, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (950, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (950, 'manufacturing', 999, 1, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (950, 'manufacturing', 333, 5.0)")
    # reaction
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (900, 'reaction', 100.0, 0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'reaction', 111, 2.0)")
    conn.execute("INSERT INTO blueprint_products VALUES (900, 'reaction', 333, 10, NULL)")
    conn.commit()
    conn.close()


def test_reaction_node(db):
    _seed_reaction(db)

    # total=10, runs=10 -> jobs_root = ceil(10/(10*1)) = 1
    # node 333: per_job = ceil(5*1*10)=50, qty=50
    # reaction pq=10 -> jobs = ceil(50/10) = 5
    tree = build_scenario_tree(bp_typeid=950, total_product_qty=10,
                               me=0, bpc_max_runs=10)
    node = tree[0]
    assert node["typeid"] == 333
    assert node["activity"] == "reaction"
    assert node["produce"] is True
    assert node["has_own_bp"] is False
    assert node["qty"] == 50
    assert node["product_quantity"] == 10
    assert node["jobs_needed"] == 5
    assert node["me"] == 0  # no ME in reactions

    # raw 111 under reaction: per_job = ceil(2 * scale), scale = 50/(5*10) = 1
    # raw_per_job = ceil(2*1) = 2, qty = 2*5 = 10
    raw = node["children"][0]
    assert raw["typeid"] == 111
    assert raw["produce"] is False
    assert raw["qty"] == 10
    assert raw["has_me"] == 0


def test_reaction_partial_output_scaling(db):
    """
    Need 5 units of 333, reaction yields 10 per pass -> jobs=1,
    scale = 5/10 = 0.5 -> raw materials halved (5 instead of 10).
    """
    conn = sqlite3.connect(str(db))
    # root: product 999 (pq=1), material 333 x5
    conn.execute("INSERT INTO blueprints VALUES (950, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (950, 'manufacturing', 10.0, 1)")
    conn.execute("INSERT INTO blueprint_products VALUES (950, 'manufacturing', 999, 1, NULL)")
    conn.execute("INSERT INTO blueprint_materials VALUES (950, 'manufacturing', 333, 5.0)")
    # reaction: raw 111 x2 -> 333 x10
    conn.execute("INSERT INTO blueprints VALUES (900, 100)")
    conn.execute("INSERT INTO blueprint_activities VALUES (900, 'reaction', 100.0, 0)")
    conn.execute("INSERT INTO blueprint_materials VALUES (900, 'reaction', 111, 2.0)")
    conn.execute("INSERT INTO blueprint_products VALUES (900, 'reaction', 333, 10, NULL)")
    conn.commit()
    conn.close()

    # total=1, runs=1 -> jobs_root=1; node 333: per_job=5, qty=5
    # reaction pq=10 -> jobs=1 (one pass yields 10, need 5)
    # scale = 5 / (1*10) = 0.5
    tree = build_scenario_tree(bp_typeid=950, total_product_qty=1,
                               me=0, bpc_max_runs=1)
    node = tree[0]
    assert node["qty"] == 5
    assert node["jobs_needed"] == 1

    raw = node["children"][0]
    # raw_per_job = ceil(2 * 0.5) = 1; qty = 1 * 1 = 1
    assert raw["typeid"] == 111
    assert raw["qty"] == 1


def test_reaction_disabled_by_strategy(db):
    """Strategy 'buy 333' -> no reaction node, plain purchased leaf."""
    _seed_reaction(db)
    tree = build_scenario_tree(bp_typeid=950, total_product_qty=10,
                               me=0, bpc_max_runs=10,
                               strategy_map={333: False})
    node = tree[0]
    assert node["produce"] is False
    assert node["children"] == []
    assert node["qty"] == 50


# ==========================================
# 4. Validation & depth limit
# ==========================================

def test_validation(db):
    _seed_two_level(db)
    with pytest.raises(ValueError):
        build_scenario_tree(600, 10, 25, 10)   # ME > 20
    with pytest.raises(ValueError):
        build_scenario_tree(600, 10, 0, 0)     # runs < 1
    with pytest.raises(ValueError):
        build_scenario_tree(600, 0, 0, 10)     # qty < 1


def test_depth_limit(db):
    """depth_limit=0 -> materials of root are built, but no children below."""
    _seed_two_level(db)
    tree = build_scenario_tree(bp_typeid=600, total_product_qty=20,
                               me=0, bpc_max_runs=20, depth_limit=0)
    comp = tree[0]
    # materials of root exist, but their children are not built
    assert comp["children"] == []


def test_depth_limit_two_levels(db):
    """depth_limit=1 -> one level of children under the component."""
    _seed_two_level(db)
    tree = build_scenario_tree(bp_typeid=600, total_product_qty=20,
                               me=0, bpc_max_runs=20, depth_limit=1)
    comp = tree[0]
    # component's children (raw under comp) ARE built at depth 1
    assert len(comp["children"]) == 1
    raw = comp["children"][0]
    assert raw["typeid"] == 111
    # but raw has no children (depth exhausted)
    assert raw["children"] == []