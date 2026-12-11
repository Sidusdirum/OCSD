"""Тесты Шага 3: update_production_plan (частичное обновление плана)."""
import sys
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


def _make_plan(label="План", product=888, runs=1, bp=777, kind="bpc", activity="manufacturing"):
    return dbm.create_production_plan(
        label=label, product_typeid=product, run_count=runs,
        blueprint_bp_typeid=bp, blueprint_kind=kind, activity=activity,
    )


def test_update_single_field(db):
    pid = _make_plan()
    dbm.update_production_plan(pid, run_count=5)
    assert dbm.get_production_plan(pid)["run_count"] == 5


def test_update_multiple_fields(db):
    pid = _make_plan()
    dbm.update_production_plan(
        pid, label="Новый", product_typeid=999, run_count=3,
        blueprint_bp_typeid=555, blueprint_kind="bpo", activity="reaction",
    )
    p = dbm.get_production_plan(pid)
    assert p["label"] == "Новый"
    assert p["product_typeid"] == 999
    assert p["run_count"] == 3
    assert p["blueprint_bp_typeid"] == 555
    assert p["blueprint_kind"] == "bpo"
    assert p["activity"] == "reaction"


def test_update_is_active_bool_and_int(db):
    pid = _make_plan()
    dbm.update_production_plan(pid, is_active=True)
    assert dbm.get_production_plan(pid)["is_active"] == 1
    dbm.update_production_plan(pid, is_active=False)
    assert dbm.get_production_plan(pid)["is_active"] == 0
    dbm.update_production_plan(pid, is_active=1)
    assert dbm.get_production_plan(pid)["is_active"] == 1


def test_update_label_stripped(db):
    pid = _make_plan()
    dbm.update_production_plan(pid, label="  Обрезать  ")
    assert dbm.get_production_plan(pid)["label"] == "Обрезать"


def test_unknown_plan_raises_keyerror(db):
    with pytest.raises(KeyError):
        dbm.update_production_plan(424242, run_count=2)


def test_unknown_field_raises_valueerror(db):
    pid = _make_plan()
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, nonsense=1)
    assert dbm.get_production_plan(pid)["run_count"] == 1


def test_no_fields_raises_valueerror(db):
    pid = _make_plan()
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid)


def test_empty_label_raises_valueerror(db):
    pid = _make_plan()
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, label="")
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, label="   ")
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, label=None)


def test_invalid_run_count(db):
    pid = _make_plan()
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, run_count=0)
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, run_count=-5)
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, run_count=None)


def test_invalid_blueprint_kind(db):
    pid = _make_plan()
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, blueprint_kind="wrong")


def test_invalid_activity(db):
    pid = _make_plan()
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, activity="copying")


def test_duplicate_label_raises_valueerror(db):
    pid1 = _make_plan(label="Первый")
    pid2 = _make_plan(label="Второй")
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid2, label="Первый")
    assert dbm.get_production_plan(pid2)["label"] == "Второй"
    assert dbm.get_production_plan(pid1)["label"] == "Первый"


def test_same_label_allowed(db):
    pid = _make_plan(label="Метка")
    dbm.update_production_plan(pid, label="Метка", run_count=7)
    assert dbm.get_production_plan(pid)["run_count"] == 7


def test_atomic_on_validation_error(db):
    pid = _make_plan(runs=1)
    with pytest.raises(ValueError):
        dbm.update_production_plan(pid, run_count=9, blueprint_kind="bad")
    assert dbm.get_production_plan(pid)["run_count"] == 1