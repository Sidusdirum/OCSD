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
    # run-centric: run_count = number of RUNS. 40 runs, copy holds 20
    # runs/launch -> 2 launches; pq=20 -> 800 items. BPC крутится полными
    # ранами -> root_runs = ёмкость = 2*20 = 40.
    vol = derive_plan_volume(
        run_count=40, product_quantity=20, bpc_max_runs=20, bpc_me=5)
    assert vol.is_invention is False
    assert vol.runs_per_copy == 20
    assert vol.runs_per_job == 20          # defaults to the copy's max_runs
    assert vol.me == 5
    assert vol.total_items == 40 * 20
    assert vol.jobs_root == 2              # ceil(40 / 20)
    assert vol.root_runs == 40             # jobs_root * runs_per_job
    assert vol.invention_attempts == 0
    assert vol.t2_bpcs == 0


def test_t1_runs_per_job_partial_launch():
    # 5 runs, 2 runs per launch -> ceil(5/2) = 3 launches; BPC крутится
    # полными ранами -> выпуск = полная ёмкость 3 * 2 = 6 items.
    vol = derive_plan_volume(
        run_count=5, product_quantity=1, bpc_max_runs=10, runs_per_job=2)
    assert vol.runs_per_job == 2
    assert vol.jobs_root == 3
    assert vol.total_items == 6
    assert vol.root_runs == 6              # 3 launches * 2 runs


def test_t1_full_launch_capacity_output():
    """Регрессия (16.12.2026): БПЦ всегда крутится полными ранами — выпуск
    = полная ёмкость джобов, а не запрошенные раны.

    БПЦ на 10 ранов: Runs=1 -> 1 джоб -> 10 items; Runs=11 -> 2 джоба ->
    20 items; Runs=20 (кратно) -> 2 джоба -> 20 items (как и раньше).
    Материалы и выручка считаются от одного базиса (ёмкости).
    """
    vol = derive_plan_volume(run_count=1, product_quantity=1, bpc_max_runs=10)
    assert vol.jobs_root == 1
    assert vol.total_items == 10
    assert vol.root_runs == 10             # 1 джоб * 10 ранов

    vol = derive_plan_volume(run_count=11, product_quantity=1, bpc_max_runs=10)
    assert vol.jobs_root == 2
    assert vol.total_items == 20
    assert vol.root_runs == 20             # 2 джоба * 10 ранов

    vol = derive_plan_volume(run_count=20, product_quantity=1, bpc_max_runs=10)
    assert vol.jobs_root == 2
    assert vol.total_items == 20
    assert vol.root_runs == 20

    # pq учитывается: 11 ранов * pq=3 -> 2 джоба * 10 * 3 = 60 items
    vol = derive_plan_volume(run_count=11, product_quantity=3, bpc_max_runs=10)
    assert vol.total_items == 60
    assert vol.root_runs == 20             # pq не влияет на раны


def test_t2_volume_full_output():
    # run-centric: an invention run = 1 attempt. run_count=50 -> 50 attempts,
    # chance 0.5 -> 25 T2 BPCs; virtual runs=10, pq=20 -> 25*10*20 items.
    vol = derive_plan_volume(
        run_count=50, product_quantity=20,
        virtual=_virtual(runs=10, me=2, chance=0.5))
    assert vol.is_invention is True
    assert vol.invention_attempts == 50
    assert vol.t2_bpcs == 25
    assert vol.runs_per_copy == 10
    assert vol.me == 2
    assert vol.total_items == 25 * 10 * 20
    assert vol.jobs_root == 25
    assert vol.root_runs == 25 * 10        # T2: manufacturing-раны
    assert vol.success_chance == 0.5


def test_t2_volume_floors_bpcs():
    # 3 attempts * 0.3 = 0.9 -> 0 BPCs (floor, conservative)
    vol = derive_plan_volume(
        run_count=3, product_quantity=1,
        virtual=_virtual(runs=1, me=2, chance=0.3))
    assert vol.invention_attempts == 3
    assert vol.t2_bpcs == 0
    assert vol.total_items == 0
    assert vol.root_runs == 0


def test_zero_run_count():
    vol = derive_plan_volume(run_count=0, product_quantity=20, bpc_max_runs=10)
    assert vol.total_items == 0
    assert vol.jobs_root == 0
    assert vol.root_runs == 0


def test_defaults_are_safe():
    vol = derive_plan_volume(run_count=1)
    assert vol.runs_per_copy == 1
    assert vol.product_quantity == 1
    assert vol.total_items == 1
    assert vol.root_runs == 1