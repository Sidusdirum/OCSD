"""Run-model verification tests (Stage 3 reference cases).

Reference cases fixed in the design doc (5_Run_model.md §3, ocsd.md §4.2):
  - ceil is taken ONCE PER LAUNCH over aggregated consumption:
    base=3, ME=10%, 10 runs -> one launch of 10 gives ceil(3*0.9*10)=27,
    while ten launches of 1 run give 10*ceil(3*0.9*1)=30 (packaging of runs
    into a launch affects raw-material waste);
  - EVE exception: a material with base==1 is NOT reduced by ME
    (Mobile Tractor Unit case: per_job stays at the full launch size);
  - structure ME bonus is applied AFTER the BPC ME (multiplicatively),
    still one ceil per launch.

These pin the runs_per_job plumbing introduced in Stage 3. With the default
(runs_per_job = max_runs) behaviour is identical to the pre-run-model tree.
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


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def _seed_bp(db, bp_typeid, product_typeid, pq, mat_typeid, mat_base, has_me=1):
    """One manufacturing blueprint: bp -> product(pq), material mat_base/run."""
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT OR IGNORE INTO blueprints VALUES (?, 100)", (bp_typeid,))
    conn.execute(
        "INSERT INTO blueprint_activities VALUES (?, 'manufacturing', 100.0, ?)",
        (bp_typeid, has_me))
    conn.execute(
        "INSERT INTO blueprint_products VALUES (?, 'manufacturing', ?, ?, NULL)",
        (bp_typeid, product_typeid, pq))
    conn.execute(
        "INSERT INTO blueprint_materials VALUES (?, 'manufacturing', ?, ?)",
        (bp_typeid, mat_typeid, mat_base))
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


def test_ceil_per_launch_27_vs_30(db):
    """Packaging runs into launches changes raw-material waste (27 vs 30)."""
    # bp 500 -> product 600 (pq=1), material 700 base 3, has_me=1.
    _seed_bp(db, 500, 600, 1, 700, 3.0)

    # One launch of 10 runs: ceil(3 * 0.9 * 10) = 27.
    tree_full = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        runs_per_job=10, jobs_root_override=1)
    assert _find_node(tree_full, 700)["qty"] == 27

    # Ten launches of 1 run each: 10 * ceil(3 * 0.9 * 1) = 30.
    tree_split = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        runs_per_job=1, jobs_root_override=10)
    assert _find_node(tree_split, 700)["qty"] == 30


def test_base_one_me_exception_mtu(db):
    """base==1 material is NOT reduced by ME: per_job stays full launch size."""
    # bp 500 -> product 600 (pq=1), material 700 base 1, has_me=1.
    _seed_bp(db, 500, 600, 1, 700, 1.0)

    # ME=10 would give ceil(1 * 0.9 * 10) = 9, but base==1 -> ME ignored.
    tree = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        runs_per_job=10, jobs_root_override=1)
    assert _find_node(tree, 700)["qty"] == 10


def test_bonus_applied_after_me(db):
    """Structure ME bonus multiplies after BPC ME; still one ceil per launch."""
    # bp 500 -> product 600 (pq=1), material 700 base 10, has_me=1.
    _seed_bp(db, 500, 600, 1, 700, 10.0)

    # ME=10 then bonus=10: ceil(10 * 0.9 * 0.9 * 10) = 81.
    tree = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        runs_per_job=10, jobs_root_override=1, structure_me_bonus=10.0)
    assert _find_node(tree, 700)["qty"] == 81


def test_runs_per_job_defaults_to_max_runs(db):
    """Omitting runs_per_job -> full launch (identical to bpc_max_runs)."""
    _seed_bp(db, 500, 600, 1, 700, 3.0)

    tree_default = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        jobs_root_override=1)
    tree_explicit = build_scenario_tree(
        bp_typeid=500, total_product_qty=10, me=10, bpc_max_runs=10,
        runs_per_job=10, jobs_root_override=1)
    assert _find_node(tree_default, 700)["qty"] == 27
    assert _find_node(tree_default, 700)["qty"] == \
        _find_node(tree_explicit, 700)["qty"]