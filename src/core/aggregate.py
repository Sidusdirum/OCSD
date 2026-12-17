"""
aggregate.py — Step 6: pool aggregation ("factory view").

Collects ALL plans with is_active=1 (the production pool) into one
PoolReport: summed profit/costs, aggregated purchases, inventions and
job groups by activity.

Volume model is NOT re-derived here: it comes from the single source of
truth src.core.invention.derive_plan_volume (same as the editor), so the
Overview can never disagree with the PlanEditor.

Datacores and the decryptor are invention inputs (they are part of the BPC
cost, not the materials tree); they are ALSO listed in the purchases view
so the factory knows it must buy them.

Margin is DERIVED from summed totals (profit / revenue_net), not summed
per-plan margins (summing margins is meaningless).

Reaction pooling (roadmap step 5): per-plan trees expand every reaction
node separately, each with its own ceil-rounding waste. After all plans
are merged, reactions are POOLED: one batch per reaction product is built
for the whole pool (runs = ceil(total_demand / product_quantity)), its
raw materials are netted and REPLACE the per-plan reaction raw-material
purchases in the pool view. Pool cost/profit are adjusted by the resulting
material-cost delta (pooling saves raw materials -> pool profit rises
above the per-plan sum). Per-plan reports stay untouched: they remain the
standalone per-plan view. The reaction RUN COST (run_costs, keyed by the
produced item, per RUN) is charged on the POOL batch granularity; it is an
installation/launch cost, NOT a tax. The default is 0, so behavior is
unchanged until run costs are configured.
"""
import logging
import math
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

from src.db.db_manager import (
    get_pool_plans,
    get_blueprint_entry,
    get_blueprint_row,
    get_plan_strategy,
    get_plan_invention,
    get_run_price,
    get_item_name,
    get_reaction_products_for_materials,
    resolve_structure_me_bonus,
)
from src.db.market import DEFAULT_REGION_ID, get_prices_bulk
from src.core.tree_builder import build_scenario_tree
from src.core.profit import calculate_profit, ProfitReport
from src.core.invention import (
    calculate_invention_cost,
    derive_plan_volume,
    PlanVolume,
)

log = logging.getLogger("ocsd.core.aggregate")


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
    invention_attempts: int = 0
    # Charged invention money (attempt_cost * attempts per plan, summed).
    invention_cost: float = 0.0
    # {datacore_typeid: total_qty} across all invention attempts in the pool
    datacores: Dict[int, int] = field(default_factory=dict)


@dataclass
class PoolJobGroup:
    runs: int = 0
    cost: float = 0.0


@dataclass
class PoolReaction:
    """One pooled reaction batch for the whole production pool."""
    typeid: int
    name: str = ""
    demand_qty: int = 0        # summed demand of all plans for this product
    runs: int = 0              # pool batch runs = ceil(demand / product_quantity)
    # {raw_typeid: netted qty} — raw materials this batch must buy
    raw_materials: Dict[int, int] = field(default_factory=dict)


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
    reactions: Dict[int, PoolReaction] = field(default_factory=dict)
    jobs: Dict[str, PoolJobGroup] = field(default_factory=dict)
    reports: Dict[int, ProfitReport] = field(default_factory=dict)


# ==========================================
# Internal helpers
# ==========================================

def resolve_plan_volume(
        plan: Dict[str, Any],
        region_id: int = DEFAULT_REGION_ID,
) -> Optional[PlanVolume]:
    """
    PlanVolume of one plan row (single source: derive_plan_volume).

    T1: copy parameters come from the blueprint entry (max_runs / me).
    T2: a virtual T2 BPC via calculate_invention_cost — the invention run
    price is an item property (run_costs(T1 product, 'invention')).
    Returns None when the plan's invention cannot be computed (no T1
    record / chance <= 0) — callers skip such plans.
    """
    entry = get_blueprint_entry(
        plan['blueprint_bp_typeid'], plan['blueprint_kind'])
    sde = get_blueprint_row(plan['blueprint_bp_typeid'], plan['activity'])
    pq = (sde['product_quantity'] or 1) if sde else 1
    run_count = plan.get('run_count', 1) or 1

    inv = get_plan_invention(plan['id'])
    if inv is not None:
        try:
            # Invention run price = item property (run_costs, activity
            # 'invention') of the T1 product — single source, the same way
            # manufacturing prices live in run_costs (16.12.2026).
            t1_sde = get_blueprint_row(inv['t1_bp_typeid'])
            t1_product = t1_sde['product_typeid'] if t1_sde else None
            inv_run_price = (
                get_run_price(t1_product, activity='invention')
                if t1_product else 0.0
            )
            virtual = calculate_invention_cost(
                t1_bp_typeid=inv['t1_bp_typeid'],
                decryptor_typeid=inv.get('decryptor_typeid'),
                invention_run_price=inv_run_price,
                region_id=region_id,
            )
        except ValueError as exc:
            log.warning("plan #%s: invention not computable: %s",
                        plan['id'], exc)
            virtual = None
        if virtual is None:
            return None
        return derive_plan_volume(
            run_count=run_count, product_quantity=pq, virtual=virtual,
        )

    return derive_plan_volume(
        run_count=run_count, product_quantity=pq,
        bpc_max_runs=(entry['max_runs'] if entry else 1),
        bpc_me=(entry['me'] if entry else 0),
    )


def _plan_context(plan: Dict[str, Any], region_id: int) -> Dict[str, Any]:
    """
    Resolved context of one plan for the aggregation loop.

    Returns keys: volume (PlanVolume or None — the single source,
    resolve_plan_volume) and invention (plan_invention row or None).
    """
    return {
        "volume": resolve_plan_volume(plan, region_id),
        "invention": get_plan_invention(plan['id']),
    }


def _build_plan_tree(plan: Dict[str, Any], ctx: Dict[str, Any], region_id: int):
    """Builds the production tree for one plan (invention-aware)."""
    strategy = get_plan_strategy(plan['id']) or None
    vol = ctx['volume']
    bonus = resolve_structure_me_bonus(plan.get('structure_me_bonus_key'))
    return build_scenario_tree(
        bp_typeid=plan['blueprint_bp_typeid'],
        total_product_qty=max(1, int(vol.total_items)),
        me=vol.me,
        bpc_max_runs=vol.runs_per_copy,
        strategy_map=strategy,
        region_id=region_id,
        jobs_root_override=vol.jobs_root,
        structure_me_bonus=bonus,
    )


def _root_jobs(plan: Dict[str, Any], ctx: Dict[str, Any]) -> tuple:
    """
    Root runs and cost for the plan's activity.
    Money basis (16.12.2026): runs = ACTUALLY EXECUTED = PlanVolume.root_runs
    (T1: full job capacity; T2 manufacturing: t2_bpcs * runs_per_copy).
    Run price is a property of the produced item (run_costs).
    Returns (activity, runs, cost).
    """
    vol = ctx['volume']
    run_price = get_run_price(plan['product_typeid'])
    runs = vol.root_runs
    # Run-model money: cost = runs * run_price (linear per executed run).
    return plan['activity'], runs, run_price * runs


def _node_jobs(tree: List[Dict[str, Any]]) -> Dict[str, tuple]:
    """
    Job runs/cost per activity for produced nodes with own blueprint.
    Node run cost = run_costs for the node's PRODUCT.
    Returns {activity: (runs, cost)}.
    """
    result: Dict[str, tuple] = {}

    def walk(nodes: List[Dict[str, Any]]) -> None:
        for n in nodes:
            if n.get("produce") and n.get("has_own_bp"):
                activity = n.get("activity") or "manufacturing"
                runs = n.get("actual_runs") or 0
                product_tid = n.get("typeid")
                cost = get_run_price(product_tid) * runs if product_tid else 0.0
                prev_runs, prev_cost = result.get(activity, (0, 0.0))
                result[activity] = (prev_runs + runs, prev_cost + cost)
            walk(n.get("children", []))

    walk(tree)
    return result


def _merge_jobs(pool: PoolReport, activity: str, runs: int, cost: float) -> None:
    group = pool.jobs.setdefault(activity, PoolJobGroup())
    group.runs += runs
    group.cost += cost


def _add_purchase(pool: PoolReport, typeid: int, qty: int, unit_price: float) -> None:
    """Adds qty of an item to the pool purchases (name resolved from SDE)."""
    if not typeid or qty <= 0:
        return
    agg = pool.purchases.setdefault(typeid, PoolPurchase(typeid, get_item_name(typeid)))
    agg.qty += qty
    agg.total_cost += unit_price * qty


def _add_invention_purchases(
        pool: PoolReport, inv: Dict[str, Any], attempts: int, region_id: int
) -> None:
    """
    Datacores and the decryptor are invention inputs: list them in the
    purchases view (qty per whole pool volume). Prices = max_buy_price
    (the "default" purchase side used by profit.py).
    """
    if attempts <= 0:
        return
    ids = [inv['datacore_a_typeid'], inv['datacore_b_typeid']]
    dec = inv.get('decryptor_typeid')
    if dec:
        ids.append(dec)
    prices = get_prices_bulk(ids, region_id)

    def unit_of(tid: int) -> float:
        p = prices.get(tid)
        return float(p.get('max_buy_price') or 0.0) if p else 0.0

    _add_purchase(pool, inv['datacore_a_typeid'],
                  int(inv['datacore_a_qty']) * attempts, unit_of(inv['datacore_a_typeid']))
    _add_purchase(pool, inv['datacore_b_typeid'],
                  int(inv['datacore_b_qty']) * attempts, unit_of(inv['datacore_b_typeid']))
    if dec:
        _add_purchase(pool, dec, attempts, unit_of(dec))


# ==========================================
# Reaction pooling (roadmap step 5)
# ==========================================

def _walk_reaction_nodes(
        tree: List[Dict[str, Any]],
        demand: Dict[int, int],
        raw_qty: Dict[int, int],
) -> None:
    """
    Collects, over one plan tree:
      demand:  {reaction_product_typeid: qty} — demand of reaction nodes;
      raw_qty: {raw_typeid: qty} — raw-material consumption under them.

    A reaction node is activity='reaction' with produce=True and no own
    blueprint (tree_builder expands it only in that case); its children
    are purchased raw leaves (produce=False, no deep recursion).
    """
    def walk(nodes: List[Dict[str, Any]]) -> None:
        for n in nodes:
            if (n.get("activity") == "reaction" and n.get("produce")
                    and not n.get("has_own_bp")):
                tid = n.get("typeid")
                if tid is not None:
                    demand[tid] = demand.get(tid, 0) + (n.get("qty") or 0)
                for ch in n.get("children", []):
                    ct = ch.get("typeid")
                    if ct is not None and not ch.get("produce"):
                        raw_qty[ct] = raw_qty.get(ct, 0) + (ch.get("qty") or 0)
            walk(n.get("children", []))

    walk(tree)


def _reaction_recipe(product_tid: int):
    """
    Recipe that PRODUCES product_tid (same lookup as tree_builder:
    get_reaction_products_for_materials). Rows are deterministic (ORDER BY
    blueprint_typeid); if several reaction blueprints produce the item, the
    first by blueprint_typeid is picked and db_manager logs a warning (data
    guard, Global-tree guard 3).

    Returns (recipe_bp, product_quantity, {raw_typeid: qty_per_bp}) or None.
    """
    rows = get_reaction_products_for_materials([product_tid])
    if not rows:
        return None
    raws = {r["material_typeid"]: r["material_quantity_per_bp"] for r in rows}
    return rows[0]["blueprint_typeid"], (rows[0]["product_quantity"] or 1), raws


def _apply_reaction_pooling(
        pool: PoolReport,
        demand: Dict[int, int],
        per_plan_raw: Dict[int, int],
        region_id: int,
) -> None:
    """
    Pools reaction batches across all active plans.

    Instead of the sum of per-plan reaction expansions (each with its own
    ceil-rounding waste), ONE batch per reaction product is built:
        runs = ceil(total_demand / product_quantity)
    and its raw materials are netted before purchases:
      - per-plan reaction raw-material qty is removed from purchases;
      - netted batch raw qty is added (same physical formula as
        tree_builder: per_run = ceil(per_unit * demand / runs),
        qty = per_run * runs);
      - pool cost_total/profit are adjusted by the material-cost delta;
      - reaction RUN COST (run_costs, keyed by product, per RUN) is
        charged on the pool batch. It is an installation/launch cost,
        NOT a tax (0 by default = unchanged behavior).

    Per-plan reports are intentionally NOT touched.
    """
    if not demand:
        return

    # unit prices for all reaction raw materials (max_buy side, default mode)
    raw_ids = list(per_plan_raw.keys())
    prices = get_prices_bulk(raw_ids, region_id) if raw_ids else {}

    def unit_of(tid: int) -> float:
        p = prices.get(tid)
        return float(p.get("max_buy_price") or 0.0) if p else 0.0

    # --- 1. remove per-plan reaction raw-material purchases from the pool
    per_plan_raw_cost = 0.0
    for tid, qty in per_plan_raw.items():
        unit = unit_of(tid)
        per_plan_raw_cost += qty * unit
        p = pool.purchases.get(tid)
        if p is not None:
            p.qty -= qty
            p.total_cost -= qty * unit
            if p.qty <= 0:
                del pool.purchases[tid]

    # --- 2. build one pool batch per reaction product
    # Неттинг цепочек (17.12.2026): сырьё, которое само является
    # требуемым продуктом реакции (есть свой батч), НЕ закупается — его
    # производит собственный батч. Иначе пул двойным счётом учитывает
    # интермедиат (произведённый из сырья + купленный для родителя).
    # Реакции в SDE ацикличны; при цикле сырьё просто не закупается.
    produced_ids = set(demand.keys())

    pool_raw_cost = 0.0
    run_cost_total = 0.0
    for tid, need in sorted(demand.items()):
        recipe = _reaction_recipe(tid)
        if recipe is None:
            log.warning(
                "reaction pooling: no recipe produces %s - skipped", tid)
            continue
        _r_bp, r_pq, raws = recipe
        # r_pq = items per one reaction RUN, so this count is RUNS (the
        # pre-run-model name was "jobs" — it conflated runs and launches).
        runs = max(1, math.ceil(need / r_pq))

        batch_raw: Dict[int, int] = {}
        for raw_id, raw_base in raws.items():
            per_unit = raw_base / r_pq
            exact = per_unit * need
            per_run = math.ceil(exact / runs)
            qty = per_run * runs
            if raw_id in produced_ids:
                # интермедиат: производится собственным батчем — не закуп
                log.debug(
                    "reaction pooling: raw %s of batch %s is a produced "
                    "intermediate - not purchased (chain netting)",
                    raw_id, tid,
                )
                continue
            batch_raw[raw_id] = qty
            pool_raw_cost += qty * unit_of(raw_id)
            _add_purchase(pool, raw_id, qty, unit_of(raw_id))

        # Reaction RUN COST (installation/launch cost, NOT a tax):
        # run_costs keeps the per-RUN rate under activity='reaction'
        # (get_run_price defaults to 'manufacturing'!).
        run_cost = get_run_price(tid, activity="reaction") * runs
        run_cost_total += run_cost
        _merge_jobs(pool, "reaction", runs, run_cost)

        pool.reactions[tid] = PoolReaction(
            typeid=tid,
            name=get_item_name(tid),
            demand_qty=need,
            runs=runs,
            raw_materials=batch_raw,
        )
        log.info(
            "reaction pooled: product=%s demand=%s pq=%s -> runs=%s raw=%s",
            tid, need, r_pq, runs, batch_raw,
        )

    # --- 3. pool totals: raw-material delta + reaction run costs
    delta = (pool_raw_cost + run_cost_total) - per_plan_raw_cost
    pool.cost_total += delta
    pool.profit -= delta
    log.info(
        "reaction pooling done: per-plan raw+run_cost=%.2f -> pooled=%.2f "
        "(delta %+.2f)", per_plan_raw_cost,
        pool_raw_cost + run_cost_total, delta,
    )


# ==========================================
# Public API
# ==========================================

def aggregate_active_plans(
        region_id: int = DEFAULT_REGION_ID,
) -> PoolReport:
    """
    Builds the pool report: all plans with is_active=1, summed into a
    factory-wide view (purchases, inventions, reactions, jobs by activity).
    """
    pool = PoolReport()

    plans = get_pool_plans()

    # reaction pooling inputs (roadmap step 5)
    reaction_demand: Dict[int, int] = {}
    reaction_raw: Dict[int, int] = {}

    for plan in plans:
        ctx = _plan_context(plan, region_id)
        vol = ctx['volume']

        if vol is None or vol.total_items < 1:
            # Invention not computable, or 0 produced items -> nothing to make.
            log.warning("plan #%s: zero/uncomputable production volume - skipped", plan['id'])
            pool.plan_ids.append(plan['id'])
            continue

        tree = _build_plan_tree(plan, ctx, region_id)

        report = calculate_profit(
            tree=tree,
            total_product_qty=vol.total_items,
            product_typeid=plan['product_typeid'],
            scenario_id=plan['id'],
            region_id=region_id,
            price_mode="default",
            plan_volume=vol,
        )

        # --- sums ---
        pool.plan_ids.append(plan['id'])
        pool.reports[plan['id']] = report
        pool.profit += report.profit
        pool.revenue_net += report.revenue_net_default
        pool.cost_total += report.cost_total

        # --- purchases (materials from the tree) ---
        for item in report.purchased_items:
            agg = pool.purchases.setdefault(
                item.typeid, PoolPurchase(item.typeid, item.name)
            )
            agg.qty += item.qty
            agg.total_cost += (item.total_price_used or 0.0)

        # --- inventions (+ their inputs as purchases) ---
        if vol.is_invention and ctx['invention']:
            inv = ctx['invention']
            invention_attempts = vol.invention_attempts
            t2bp = inv.get('t2_bp_typeid') or 0
            agg = pool.inventions.setdefault(t2bp, PoolInvention(t2_bp_typeid=t2bp))
            agg.invention_attempts += invention_attempts
            agg.invention_cost += report.invention_cost
            agg.datacores[inv['datacore_a_typeid']] = (
                    agg.datacores.get(inv['datacore_a_typeid'], 0)
                    + int(inv['datacore_a_qty']) * invention_attempts)
            agg.datacores[inv['datacore_b_typeid']] = (
                    agg.datacores.get(inv['datacore_b_typeid'], 0)
                    + int(inv['datacore_b_qty']) * invention_attempts)
            _add_invention_purchases(pool, inv, invention_attempts, region_id)

        # --- jobs (root + produced nodes) ---
        activity, root_runs, root_cost = _root_jobs(plan, ctx)
        _merge_jobs(pool, activity, root_runs, root_cost)
        for act, (runs, cost) in _node_jobs(tree).items():
            _merge_jobs(pool, act, runs, cost)

        # --- reaction pooling inputs ---
        _walk_reaction_nodes(tree, reaction_demand, reaction_raw)

    # --- reaction pooling: one batch per reaction product for the pool ---
    _apply_reaction_pooling(pool, reaction_demand, reaction_raw, region_id)

    pool.plans_count = len(pool.plan_ids)

    # avg purchase prices (after all plans merged)
    for p in pool.purchases.values():
        p.avg_price = (p.total_cost / p.qty) if p.qty else 0.0

    # margin derived from totals
    if pool.revenue_net > 0:
        pool.margin_percent = pool.profit / pool.revenue_net * 100.0

    return pool