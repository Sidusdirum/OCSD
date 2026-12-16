"""
invention.py — Step 3: expected T2 BPC cost via invention.

The module is split into two layers:

1. Pure functions (no DB):
   - compute_invention_chance — chance formula (additive, provisional);
   - compute_virtual_t2_bpc   — full VirtualT2BPC calculation from numbers.

2. DB wrapper:
   - calculate_invention_cost — loads invention SDE params, skill bonus,
     datacores and prices, then delegates to the pure calculation.

Chance formula (multiplicative, verified on live data):
    chance = clamp(base_chance * (1 + skill_bonus) * decryptor_multiplier, 0, 1)
where base_chance = blueprint_products.probability (SDE) for the T1 BPC
invention row (live check: 0.34 * (1 + 0.433 skills) * 1.5 Parity = 73.1%).
"""
import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Optional

from src.db.db_manager import (
    get_connection,
    get_app_settings,
    get_materials_for_blueprint,
)
from src.db.market import get_prices_bulk, DEFAULT_REGION_ID

log = logging.getLogger("ocsd.core.invention")

# Fallback chance if the SDE invention row is not filled (for modules).
DEFAULT_BASE_CHANCE = 0.34


@dataclass(slots=True)
class VirtualT2BPC:
    """Calculation result: virtual T2 BPC obtained via invention."""
    t1_bp_typeid: int
    t2_bp_typeid: int
    t2_product_typeid: int
    runs: int                      # runs in T2 BPC (decryptor applied)
    me: int                        # T2 BPC ME (after invention)
    te: int                        # T2 BPC TE (after invention)
    success_chance: float          # final invention chance (0..1)
    expected_cost: float           # expected cost of the whole T2 BPC, ISK
    expected_cost_per_run: float   # expected cost of one T2 BPC run, ISK
    datacores: List[Dict[str, Any]]  # [{'typeid', 'quantity'}, ...] — debug
    # Step 9: cost breakdown of ONE invention attempt (ISK)
    attempt_cost: float = 0.0            # total = installation fee + market inputs
    invention_run_cost: float = 0.0      # installation fee (tax-free)
    datacore_cost: float = 0.0           # market datacores, pre-broker
    decryptor_cost: float = 0.0          # market decryptor, pre-broker
    market_broker_cost: float = 0.0      # broker fee on market inputs


# ==========================================
# Pure functions (no DB, testable)
# ==========================================

def compute_invention_chance(
        base_chance: float,
        skill_bonus: float = 0.0,
        decryptor_multiplier: float = 1.0,
) -> float:
    """
    Final invention chance.

    Multiplicative formula (verified on live data: base 34% ×
    (1 + 43.3% skills & implants) × Parity 1.5 = 73.1%):
        chance = base_chance * (1 + skill_bonus) * decryptor_multiplier

    Result is clamped to [0, 1].
    """
    chance = base_chance * (1.0 + skill_bonus) * decryptor_multiplier
    return min(1.0, max(0.0, chance))


def compute_virtual_t2_bpc(
        *,
        t1_bp_typeid: int,
        t2_bp_typeid: int,
        t2_product_typeid: int,
        base_chance: float,
        skill_bonus: float = 0.0,
        decryptor: Optional[Dict[str, Any]] = None,
        datacores: Optional[List[Dict[str, Any]]] = None,
        datacore_prices: Optional[Dict[int, float]] = None,
        decryptor_price: float = 0.0,
        invention_run_price: float = 0.0,
        t2_runs_per_bpc: int = 1,
        market_fee_multiplier: float = 1.0,
) -> VirtualT2BPC:
    """
    Pure VirtualT2BPC calculation. All inputs are numbers and dicts,
    no DB access.

    Raises:
      ValueError — if the final chance <= 0 (invention impossible).
    """
    datacores = datacores or []
    datacore_prices = datacore_prices or {}

    # 1. Decryptor modifiers
    runs_mod = 0
    me_mod = 0
    te_mod = 0
    dec_multiplier = 1.0
    if decryptor:
        runs_mod = int(decryptor.get('runs_modifier', 0))
        me_mod = int(decryptor.get('me_modifier', 0))
        te_mod = int(decryptor.get('te_modifier', 0))
        dec_multiplier = float(decryptor.get('chance_multiplier', 1.0))

    # 2. Chance
    chance = compute_invention_chance(base_chance, skill_bonus, dec_multiplier)
    if chance <= 0:
        log.warning(
            "invention impossible: chance <= 0 (base=%s skill=%s dec_mult=%s)",
            base_chance, skill_bonus, dec_multiplier,
        )
        raise ValueError(
            f"Invention chance <= 0 (base={base_chance}, skill={skill_bonus}, "
            f"dec_mult={dec_multiplier}) — invention impossible."
        )

    # 3. Cost of one attempt
    # Market inputs (datacores + decryptor) carry the broker fee
    # (market_fee_multiplier); the invention run price is an installation
    # fee (not a market transaction) and stays tax-free.
    datacore_cost = sum(
        float(datacore_prices.get(dc['typeid'], 0.0)) * float(dc['quantity'])
        for dc in datacores
    )
    cost_per_attempt = (
        invention_run_price
        + (datacore_cost + decryptor_price) * market_fee_multiplier
    )

    # 4. Expected cost
    expected_cost = cost_per_attempt / chance

    # 5. Final BPC parameters
    #    Base ME/TE of an invented BPC: 2/4 (inherited from the original
    #    calculation; to be verified against real data during debugging).
    runs = max(1, int(t2_runs_per_bpc) + runs_mod)
    me = max(0, 2 + me_mod)
    te = max(0, 4 + te_mod)

    log.debug(
        "invention calc: t1_bp=%s base=%s skill=%s dec_mult=%s -> chance=%.4f | "
        "attempt_cost=%.2f (dc=%.2f dec=%.2f t1_run=%.2f) -> expected=%.2f | "
        "runs=%s me=%s te=%s",
        t1_bp_typeid, base_chance, skill_bonus, dec_multiplier, chance,
        cost_per_attempt, datacore_cost, decryptor_price,
        invention_run_price, expected_cost, runs, me, te,
    )

    market_broker_cost = (datacore_cost + decryptor_price) * (
        market_fee_multiplier - 1.0)
    return VirtualT2BPC(
        t1_bp_typeid=t1_bp_typeid,
        t2_bp_typeid=t2_bp_typeid,
        t2_product_typeid=t2_product_typeid,
        runs=runs,
        me=me,
        te=te,
        success_chance=chance,
        expected_cost=expected_cost,
        expected_cost_per_run=expected_cost / runs,
        datacores=list(datacores),
        attempt_cost=cost_per_attempt,
        invention_run_cost=invention_run_price,
        datacore_cost=datacore_cost,
        decryptor_cost=decryptor_price,
        market_broker_cost=market_broker_cost,
    )

@dataclass(slots=True)
class PlanVolume:
    """Derived production volume of one plan (SINGLE SOURCE OF TRUTH).

    Run-centric model (run = atom of output/money): run_count is the number
    of RUNS; launches (jobs) are derived: jobs_root = ceil(run_count /
    runs_per_job). runs_per_job defaults to the copy's max_runs.

    T1/normal mode (virtual=None):
        jobs_root          = ceil(run_count / runs_per_job)
        total_items        = jobs_root * runs_per_job * product_quantity
        # BPC всегда крутится полными ранами: запрошенные раны округляются
        # вверх до целых джобов; выпуск = полная ёмкость джобов (тот же
        # базис, что и у материалов).
        invention_attempts = 0
    T2/invention mode (virtual set): an invention run = 1 attempt.
        invention_attempts = run_count
        t2_bpcs            = int(invention_attempts * virtual.success_chance)
        # floor, conservative
        runs_per_copy      = virtual.runs
        me                 = virtual.me
        total_items        = t2_bpcs * runs_per_copy * product_quantity
        jobs_root          = t2_bpcs

    root_runs = jobs_root * runs_per_job — число ФАКТИЧЕСКИ ВЫПОЛНЕННЫХ
    ранов, единый базис денег: T1 = полная ёмкость джобов; T2 = раны
    manufacturing T2 (t2_bpcs * runs_per_copy).
    """
    is_invention: bool
    run_count: int
    product_quantity: int
    runs_per_copy: int
    runs_per_job: int
    me: int
    invention_attempts: int
    t2_bpcs: int
    total_items: int
    jobs_root: int
    root_runs: int
    virtual: Optional[VirtualT2BPC] = None
    success_chance: Optional[float] = None


def derive_plan_volume(
        *,
        run_count: int,
        runs_per_job: Optional[int] = None,
        product_quantity: int = 1,
        bpc_max_runs: int = 1,
        bpc_me: int = 0,
        virtual: Optional[VirtualT2BPC] = None,
) -> PlanVolume:
    """Single source of truth for a plan's production volume (see PlanVolume).

    Run-centric: `run_count` is the number of RUNS; launches (jobs) are
    derived via `runs_per_job` (default = the copy's max_runs). Callers pass
    `virtual` (a computed invention result) for T2 plans — an invention run
    is 1 attempt — and omit it for normal (T1) plans.
    """
    run_count = max(0, int(run_count))
    pq = max(1, int(product_quantity))

    if virtual is not None:
        invention_attempts = run_count  # invention run = 1 attempt
        t2_bpcs = int(invention_attempts * virtual.success_chance)  # floor
        runs_per_copy = max(1, int(virtual.runs))
        me = int(virtual.me)
        rpj = runs_per_job if runs_per_job is not None else runs_per_copy
        rpj = max(1, int(rpj))
        total_items = t2_bpcs * runs_per_copy * pq
        return PlanVolume(
            is_invention=True, run_count=run_count, product_quantity=pq,
            runs_per_copy=runs_per_copy, runs_per_job=rpj, me=me,
            invention_attempts=invention_attempts, t2_bpcs=t2_bpcs,
            total_items=total_items, jobs_root=t2_bpcs,
            root_runs=t2_bpcs * rpj, virtual=virtual,
            success_chance=virtual.success_chance,
        )

    runs_per_copy = max(1, int(bpc_max_runs))
    me = int(bpc_me)
    rpj = runs_per_job if runs_per_job is not None else runs_per_copy
    rpj = max(1, int(rpj))
    jobs_root = math.ceil(run_count / rpj) if run_count else 0
    # BPC всегда крутится полными ранами: выпуск — полная ёмкость джобов
    # (jobs_root * runs_per_job), тот же базис, что и у материалов. При
    # run_count, не кратном runs_per_job, материалы и выручка не расходятся.
    total_items = jobs_root * rpj * pq
    return PlanVolume(
        is_invention=False, run_count=run_count, product_quantity=pq,
        runs_per_copy=runs_per_copy, runs_per_job=rpj, me=me,
        invention_attempts=0, t2_bpcs=0, total_items=total_items,
        jobs_root=jobs_root, root_runs=jobs_root * rpj,
    )

# ==========================================
# DB access (thin layer over the pure calculation)
# ==========================================

@lru_cache(maxsize=32)
def _get_decryptor(decryptor_typeid: int) -> Optional[Dict[str, Any]]:
    """Cached decryptor lookup from the `decryptors` table."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT typeid, name, chance_multiplier, runs_modifier, "
            "       me_modifier, te_modifier "
            "FROM decryptors WHERE typeid = ?",
            (decryptor_typeid,),
        ).fetchone()
        return dict(row) if row else None


def get_invention_params_for_t1_bp(t1_bp_typeid: int) -> Optional[Dict[str, Any]]:
    """
    Invention params for a T1 blueprint (from SDE blueprint_products):
      t2_bp_typeid, t2_runs_per_bpc, probability.
    None if the T1 blueprint has no invention activity.
    """
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT product_typeid AS t2_bp_typeid,
                   quantity       AS t2_runs_per_bpc,
                   probability
            FROM blueprint_products
            WHERE blueprint_typeid = ? AND activity = 'invention'
            LIMIT 1
            """,
            (t1_bp_typeid,),
        ).fetchone()
        return dict(row) if row else None


def _price_or_zero(prices: Dict[int, Dict[str, Any]], typeid: int) -> float:
    """Unit price; 0.0 if the item is missing from the snapshot or price is None."""
    p = prices.get(typeid)
    if not p:
        return 0.0
    val = p.get('min_sell_price')
    return float(val) if val is not None else 0.0


def calculate_invention_cost(
        t1_bp_typeid: int,
        skill_bonus: Optional[float] = None,
        decryptor_typeid: Optional[int] = None,
        base_chance_override: Optional[float] = None,
        invention_run_price: float = 0.0,
        region_id: int = DEFAULT_REGION_ID,
) -> Optional[VirtualT2BPC]:
    """
    Expected T2 BPC cost via invention of a T1 BPC.

    Loads from the DB: invention params (SDE), the global Skills & Implants
    invention bonus (app_settings, percent -> fraction; the per-BP
    invention_skills table is a future refinement and is NOT read here —
    it avoids double counting), datacores (SDE invention materials of the
    T1 BP), datacore and decryptor prices. The broker fee (app_settings)
    is applied to the MARKET part of the attempt cost (datacores +
    decryptor); the invention run price stays tax-free. Then delegates to
    compute_virtual_t2_bpc.

    Returns None if the T1 blueprint has no invention activity in SDE.
    Raises ValueError if the chance <= 0.
    """
    # 1. SDE invention params
    inv = get_invention_params_for_t1_bp(t1_bp_typeid)
    if not inv:
        log.debug(
            "no invention activity for t1_bp=%s -> None", t1_bp_typeid
        )
        return None

    t2_bp_typeid = inv['t2_bp_typeid']
    t2_runs_per_bpc = int(inv['t2_runs_per_bpc'] or 1)

    # 2. T2 product (via the T2 blueprint manufacturing row)
    from src.db.db_manager import get_blueprint_row
    t2_bp_row = get_blueprint_row(t2_bp_typeid)
    t2_product_typeid = t2_bp_row['product_typeid'] if t2_bp_row else t2_bp_typeid

    # 3. Chance: base (SDE or override) + skill bonus
    base_chance = base_chance_override
    if base_chance is None:
        base_chance = inv['probability']
    if base_chance is None:
        base_chance = DEFAULT_BASE_CHANCE
        log.warning(
            "SDE probability is NULL for t1_bp=%s -> fallback %s",
            t1_bp_typeid, DEFAULT_BASE_CHANCE,
        )

    if skill_bonus is None:
        # Global "Skills and Implants" bonus (percent in app_settings).
        # Per-BP invention_skills is a future refinement, not read here.
        skill_bonus = float(
            get_app_settings().get('skills_implants_invention_bonus', 0.0) or 0.0
        ) / 100.0

    # 4. Datacores (invention materials of the T1 BP)
    materials = get_materials_for_blueprint(t1_bp_typeid, 'invention')
    datacores = [{'typeid': tid, 'quantity': qty} for tid, qty in materials.items()]
    if len(materials) != 2:
        log.warning(
            "unexpected datacore count for t1_bp=%s: %s (expected 2)",
            t1_bp_typeid, len(materials),
        )

    # 5. Prices (datacores + decryptor, one bulk query)
    price_ids = list(materials.keys())
    if decryptor_typeid:
        price_ids.append(decryptor_typeid)
    prices = get_prices_bulk(price_ids, region_id)

    missing_prices = [tid for tid in price_ids if tid not in prices]
    if missing_prices:
        log.warning(
            "prices missing for invention inputs %s (treated as 0)",
            missing_prices,
        )

    decryptor = _get_decryptor(decryptor_typeid) if decryptor_typeid else None
    decryptor_price = _price_or_zero(prices, decryptor_typeid) if decryptor_typeid else 0.0

    log.debug(
        "invention inputs: t1_bp=%s t2_bp=%s runs_per_bpc=%s base=%s "
        "skill=%s decryptor=%s datacores=%s",
        t1_bp_typeid, t2_bp_typeid, t2_runs_per_bpc, base_chance,
        skill_bonus, decryptor_typeid,
        {dc['typeid']: dc['quantity'] for dc in datacores},
    )

    # 6. Broker fee on market inputs (datacores + decryptor)
    broker_fee = float(
        get_app_settings().get('broker_fee_percent', 0.0) or 0.0
    ) / 100.0

    # 7. Pure calculation
    return compute_virtual_t2_bpc(
        t1_bp_typeid=t1_bp_typeid,
        t2_bp_typeid=t2_bp_typeid,
        t2_product_typeid=t2_product_typeid,
        base_chance=float(base_chance),
        skill_bonus=float(skill_bonus),
        decryptor=decryptor,
        datacores=datacores,
        datacore_prices={tid: _price_or_zero(prices, tid) for tid in materials},
        decryptor_price=decryptor_price,
        invention_run_price=invention_run_price,
        t2_runs_per_bpc=t2_runs_per_bpc,
        market_fee_multiplier=1.0 + broker_fee,
    )