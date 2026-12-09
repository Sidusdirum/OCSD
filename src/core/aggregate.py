"""
aggregate.py — Step 6: pool aggregation ("factory view").

Collects ALL plans with is_active=1 (the production pool) into one
PoolReport: summed profit/costs, aggregated purchases, inventions and
job groups by activity.

Note on is_active semantics: in the current schema set_active_plan keeps
a single globally active plan; the pool semantics ("many active plans")
will be wired into the GUI on Step 8 (set_plan_active toggle). This
module simply reads every plan with is_active=1.

Margin is DERIVED from summed totals (profit / revenue_net), not summed
per-plan margins (summing margins is meaningless).
"""
import math
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

from src.db.db_manager import (
    get_pool_plans,
    get_blueprint_entry,
    get_blueprint_row,
    get_plan_strategy,
    get_plan_invention,
)

from src.db.market import DEFAULT_REGION_ID
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit, ProfitReport


@dataclass
class PoolPurchase:
    typeid: int
    name: str
    qty: int = 0
    total_cost: float = 0.0
    avg_price: float = 0.0


@dataclass
class PoolInvention:
    t2_bp_typeid: int
    attempts: int = 0
    expected_cost: float = 0.0
    # {datacore_typeid: total_qty} across all invention attempts in the pool
    datacores: Dict[int, int] = field(default_factory=dict)


@dataclass
class PoolJobGroup:
    runs: int = 0
    cost: float = 0.0


@dataclass
class PoolReport:
    plan_ids: List[int] = field(default_factory=list)
    plans_count: int = 0
    profit: float = 0.0
    revenue_net: float = 0.0
    cost_total: float = 0.0
    margin_percent: float = 0.0
    purchases: Dict[int, PoolPurchase] = field(default_factory=dict)
    inventions: Dict[int, PoolInvention] = field(default_factory=dict)
    jobs: Dict[str, PoolJobGroup] = field(default_factory=dict)
    # Per-plan reports (details for the Overview UI on Step 9)
    reports: Dict[int, ProfitReport] = field(default_factory=dict)


# ==========================================
# Internal helpers
# ==========================================

def _build_plan_tree(plan: Dict[str, Any], region_id: int):
    """Builds the tree for one plan using its blueprint entry and strategy."""
    entry = get_blueprint_entry(plan['blueprint_bp_typeid'], plan['blueprint_kind'])
    strategy = get_plan_strategy(plan['id']) or None

    return build_scenario_tree(
        bp_typeid=plan['blueprint_bp_typeid'],
        total_product_qty=plan['total_product_qty'],
        me=entry['me'] if entry else 0,
        bpc_max_runs=entry['max_runs'] if entry else 1,
        strategy_map=strategy,
        region_id=region_id,
    )


def _root_jobs(plan: Dict[str, Any]) -> tuple:
    """
    Root job runs and cost for the plan's activity.
    Returns (activity, runs, cost).
    """
    entry = get_blueprint_entry(plan['blueprint_bp_typeid'], plan['blueprint_kind'])
    max_runs = entry['max_runs'] if entry else 1
    job_cost = entry['job_cost_per_run'] if entry else 0.0

    sde = get_blueprint_row(plan['blueprint_bp_typeid'], plan['activity'])
    pq = (sde['product_quantity'] or 1) if sde else 1

    runs = max_runs
    if max_runs > 0:
        jobs = math.ceil(plan['total_product_qty'] / (max_runs * pq))
        runs = jobs * max_runs

    return plan['activity'], runs, job_cost * runs


def _node_jobs(tree: List[Dict[str, Any]]) -> Dict[str, tuple]:
    """
    Job runs/cost per activity for produced nodes with own blueprint.
    Returns {activity: (runs, cost)}.
    """
    result: Dict[str, tuple] = {}

    def walk(nodes: List[Dict[str, Any]]) -> None:
        for n in nodes:
            if n.get("produce") and n.get("has_own_bp"):
                activity = n.get("activity") or "manufacturing"
                runs = n.get("actual_runs") or 0
                cost = (n.get("job_cost_per_run") or 0.0) * runs
                prev_runs, prev_cost = result.get(activity, (0, 0.0))
                result[activity] = (prev_runs + runs, prev_cost + cost)
            walk(n.get("children", []))

    walk(tree)
    return result


def _merge_jobs(pool: PoolReport, activity: str, runs: int, cost: float) -> None:
    group = pool.jobs.setdefault(activity, PoolJobGroup())
    group.runs += runs
    group.cost += cost


# ==========================================
# Public API
# ==========================================

def aggregate_active_plans(
        region_id: int = DEFAULT_REGION_ID,
) -> PoolReport:
    """
    Builds the pool report: all plans with is_active=1, summed into a
    factory-wide view (purchases, inventions, jobs by activity).
    """
    pool = PoolReport()

    plans = get_pool_plans()

    for plan in plans:
        tree = _build_plan_tree(plan, region_id)
        report = calculate_profit(
            tree=tree,
            total_product_qty=plan['total_product_qty'],
            product_typeid=plan['product_typeid'],
            scenario_id=plan['id'],
            region_id=region_id,
            price_mode="default",
        )

        # --- sums ---
        pool.plan_ids.append(plan['id'])
        pool.reports[plan['id']] = report
        pool.profit += report.profit
        pool.revenue_net += report.revenue_net_default
        pool.cost_total += report.cost_total

        # --- purchases ---
        for item in report.purchased_items:
            agg = pool.purchases.setdefault(
                item.typeid, PoolPurchase(item.typeid, item.name)
            )
            agg.qty += item.qty
            agg.total_cost += (item.total_price_used or 0.0)

        # --- inventions ---
        if report.is_invention and report.invention_attempts > 0:
            inv = get_plan_invention(plan['id'])
            t2bp = inv['t2_bp_typeid'] if inv else 0
            agg = pool.inventions.setdefault(
                t2bp, PoolInvention(t2_bp_typeid=t2bp)
            )
            agg.attempts += report.invention_attempts
            agg.expected_cost += report.invention_cost
            if inv:
                attempts = report.invention_attempts
                agg.datacores[inv['datacore_a_typeid']] = \
                    agg.datacores.get(inv['datacore_a_typeid'], 0) \
                    + inv['datacore_a_qty'] * attempts
                agg.datacores[inv['datacore_b_typeid']] = \
                    agg.datacores.get(inv['datacore_b_typeid'], 0) \
                    + inv['datacore_b_qty'] * attempts

        # --- jobs (root + produced nodes) ---
        activity, root_runs, root_cost = _root_jobs(plan)
        _merge_jobs(pool, activity, root_runs, root_cost)
        for act, (runs, cost) in _node_jobs(tree).items():
            _merge_jobs(pool, act, runs, cost)

    pool.plans_count = len(pool.plan_ids)

    # avg purchase prices (after all plans merged)
    for p in pool.purchases.values():
        p.avg_price = (p.total_cost / p.qty) if p.qty else 0.0

    # margin derived from totals
    if pool.revenue_net > 0:
        pool.margin_percent = pool.profit / pool.revenue_net * 100.0

    return pool