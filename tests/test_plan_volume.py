"""Tests for derive_plan_volume: the single source of truth for plan volume."""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.core.invention import VirtualT2BPC, derive_plan_volume


def _virtual(runs=10, me=2, chance=0.5):
    return VirtualT2BPC(
        t1_bp_typeid=500, t2_bp_typeid=600, t2_product_typeid=888,
        runs=runs, me=me, te=4, success_chance=chance,
        expected_cost=100.0, expected_cost_per_run=10.0, datacores=[],
    )


def test_t1_volume():
    vol = derive_plan_volume(
        run_count=2, product_quantity=20, bpc_max_runs=20, bpc_me=5)
    assert vol.is_invention is False
    assert vol.runs_per_copy == 20
    assert vol.me == 5
    assert vol.total_items == 2 * 20 * 20
    assert vol.jobs_root == 2
    assert vol.attempts == 0
    assert vol.t2_bpcs == 0


def test_t2_volume_full_output():
    # run_count=5 T1 launches, 10 runs each -> 50 attempts, chance 0.5 -> 25 BPCs
    vol = derive_plan_volume(
        run_count=5, product_quantity=20, t1_bpc_runs=10,
        virtual=_virtual(runs=10, me=2, chance=0.5))
    assert vol.is_invention is True
    assert vol.attempts == 50
    assert vol.t2_bpcs == 25
    assert vol.runs_per_copy == 10
    assert vol.me == 2
    assert vol.total_items == 25 * 10 * 20
    assert vol.jobs_root == 25
    assert vol.success_chance == 0.5


def test_t2_volume_floors_bpcs():
    # 3 attempts * 0.3 = 0.9 -> 0 BPCs (floor, conservative)
    vol = derive_plan_volume(
        run_count=3, product_quantity=1, t1_bpc_runs=1,
        virtual=_virtual(runs=1, me=2, chance=0.3))
    assert vol.attempts == 3
    assert vol.t2_bpcs == 0
    assert vol.total_items == 0


def test_zero_run_count():
    vol = derive_plan_volume(run_count=0, product_quantity=20, bpc_max_runs=10)
    assert vol.total_items == 0
    assert vol.jobs_root == 0


def test_defaults_are_safe():
    vol = derive_plan_volume(run_count=1)
    assert vol.runs_per_copy == 1
    assert vol.product_quantity == 1
    assert vol.total_items == 1