import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.core.invention import (
    compute_invention_chance,
    compute_virtual_t2_bpc,
    VirtualT2BPC,
)


# ==========================================
# compute_invention_chance (мультипликативная формула, живая верификация)
# ==========================================

def test_chance_basic():
    # 0.34 * 1.0 * 1.0
    assert compute_invention_chance(0.34) == pytest.approx(0.34)

    # скилл-бонус как множитель (1 + bonus): 0.34 * 1.2 = 0.408
    assert compute_invention_chance(0.34, skill_bonus=0.20) == pytest.approx(0.408)

    # декриптор-множитель: 0.34 * 1.2 * 1.5 = 0.612
    assert compute_invention_chance(0.34, 0.20, 1.5) == pytest.approx(0.612)


def test_chance_clamped_to_unit():
    assert compute_invention_chance(0.8, 0.5, 2.0) == 1.0


def test_chance_zero_or_negative():
    assert compute_invention_chance(0.0) == 0.0
    # декриптор не должен давать отрицательный множитель,
    # но кламп снизу защищает от любых данных
    assert compute_invention_chance(-0.5) == 0.0


# ==========================================
# compute_virtual_t2_bpc (чистый расчёт)
# ==========================================

BASE_KWARGS = dict(
    t1_bp_typeid=100,
    t2_bp_typeid=200,
    t2_product_typeid=300,
    base_chance=0.34,
    t2_runs_per_bpc=10,
)


def _kwargs(**overrides):
    """BASE_KWARGS с переопределёнными ключами (без дублирования аргументов)."""
    kwargs = dict(BASE_KWARGS)
    kwargs.update(overrides)
    return kwargs


def test_virtual_bpc_no_decryptor():
    result = compute_virtual_t2_bpc(
        **_kwargs(),
        datacores=[{'typeid': 1001, 'quantity': 100}, {'typeid': 1002, 'quantity': 50}],
        datacore_prices={1001: 2.0, 1002: 3.0},
        t1_job_cost_per_attempt=50.0,
    )
    assert isinstance(result, VirtualT2BPC)
    assert result.success_chance == pytest.approx(0.34)
    # cost_per_attempt = 50 + 100*2 + 50*3 = 400
    assert result.expected_cost == pytest.approx(400 / 0.34)
    assert result.expected_cost_per_run == pytest.approx(result.expected_cost / 10)
    assert result.runs == 10
    assert result.me == 2
    assert result.te == 4


def test_virtual_bpc_with_decryptor():
    decryptor = {
        'typeid': 34201, 'name': 'Augmentation',
        'chance_multiplier': 0.6, 'runs_modifier': 9,
        'me_modifier': -2, 'te_modifier': 2,
    }
    result = compute_virtual_t2_bpc(
        **_kwargs(skill_bonus=0.10),
        decryptor=decryptor,
        datacores=[{'typeid': 1001, 'quantity': 10}],
        datacore_prices={1001: 1.0},
        decryptor_price=500.0,
    )
    # chance = 0.34 * (1 + 0.10) * 0.6 = 0.2244
    assert result.success_chance == pytest.approx(0.2244)
    # cost = 10*1 + 500 = 510
    assert result.expected_cost == pytest.approx(510 / 0.2244)
    # runs = 10 + 9 = 19, me = 2 + (-2) = 0, te = 4 + 2 = 6
    assert result.runs == 19
    assert result.me == 0
    assert result.te == 6


def test_virtual_bpc_missing_prices_treated_as_zero():
    result = compute_virtual_t2_bpc(
        **_kwargs(),
        datacores=[{'typeid': 1001, 'quantity': 100}],
        datacore_prices={},  # цен нет → 0
    )
    # cost_per_attempt = 0 → expected_cost = 0 (не краш)
    assert result.expected_cost == pytest.approx(0.0)


def test_virtual_bpc_zero_chance_raises():
    with pytest.raises(ValueError, match="Invention chance <= 0"):
        compute_virtual_t2_bpc(**_kwargs(base_chance=0.0))

    # отрицательный декриптор-множитель (защита от грязных данных)
    with pytest.raises(ValueError):
        compute_virtual_t2_bpc(
            **_kwargs(),
            decryptor={'chance_multiplier': -1.0},
        )


def test_virtual_bpc_runs_never_below_one():
    result = compute_virtual_t2_bpc(**_kwargs(t2_runs_per_bpc=0))
    assert result.runs >= 1


def test_virtual_bpc_skill_pushes_chance_to_one():
    # 0.34 * (1 + 2.0) = 1.02 -> clamp 1.0
    result = compute_virtual_t2_bpc(**_kwargs(skill_bonus=2.0))
    assert result.success_chance == 1.0
    # cost_per_attempt = 0, chance = 1.0 → expected_cost = 0
    assert result.expected_cost == pytest.approx(0.0)