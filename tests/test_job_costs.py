"""Tests for production_job_costs (job cost = property of the item's job)."""
import sys
import sqlite3
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql
import src.db.db_manager as dbm


@pytest.fixture()
def db(tmp_path, monkeypatch):
    test_db = tmp_path / "test.sqlite"
    monkeypatch.setattr(setup_sql, "DB_PATH", test_db)
    monkeypatch.setattr(dbm, "DB_PATH", test_db)
    setup_sql.init_schema()
    return test_db


def test_default_zero(db):
    assert dbm.get_job_cost(123) == 0.0


def test_set_and_get(db):
    dbm.set_job_cost(123, 42.5)
    assert dbm.get_job_cost(123) == 42.5

    # upsert semantics
    dbm.set_job_cost(123, 50.0)
    assert dbm.get_job_cost(123) == 50.0


def test_locations_isolated(db):
    dbm.set_job_cost(123, 10.0)                       # default
    dbm.set_job_cost(123, 99.0, location_key="jita")  # future SCC-ready key
    assert dbm.get_job_cost(123) == 10.0
    assert dbm.get_job_cost(123, location_key="jita") == 99.0


def test_negative_rejected(db):
    with pytest.raises(ValueError):
        dbm.set_job_cost(123, -1.0)


def test_list_job_costs(db):
    dbm.set_job_cost(1, 5.0)
    dbm.set_job_cost(2, 6.0)
    rows = dbm.list_job_costs()
    assert {r["product_typeid"]: r["job_cost_per_run"] for r in rows} == {1: 5.0, 2: 6.0}


def test_not_shared_between_items(db):
    dbm.set_job_cost(1, 5.0)
    assert dbm.get_job_cost(2) == 0.0


def test_survives_plan_deletion(db):
    """Job cost outlives plans: deleting a plan must not lose the price."""
    dbm.set_job_cost(888, 77.0)
    plan_id = dbm.create_production_plan(
        label="P", product_typeid=888, run_count=1,
        blueprint_bp_typeid=1, blueprint_kind="bpc", activity="manufacturing",
    )
    dbm.delete_production_plan(plan_id)
    assert dbm.get_job_cost(888) == 77.0