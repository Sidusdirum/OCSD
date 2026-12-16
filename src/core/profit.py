"""
profit.py — Step 5c: production plan economics (per-node model).

Key changes (job-cost rework):
- job cost is NO LONGER a property of the blueprint copy or the plan. It is
  a property of the JOB that produces an item: run_costs table,
  keyed by (product_typeid, location_key='default'). Resolved via
  db_manager.get_run_price();
- the explicit run_price argument remains as a live-calc override for
  the ROOT operation only (GUI editor edits it before Save); component job
  costs always come from the DB;
- cost_runs = root(run_price × actual_runs) + Σ produced nodes
  (get_run_price(node product) × node.actual_runs);
- carried over from earlier steps: per-node jobs (product_quantity aware),
  bpc_shortage, invention error handling, reaction nodes are not purchased
  (their raw materials are), taxes from app_settings.
Tax model: sales tax + broker fee apply to the product sale (revenue);
the broker fee ALSO applies to market purchases (materials) - job costs
and BPC bpc_cost are not market transactions and stay tax-free. The
report carries the tax breakdown (ISK) so the GUI never recomputes taxes.

Volume model — SINGLE SOURCE OF TRUTH:
- callers may pass plan_volume (from invention.derive_plan_volume). When
  given, it is authoritative and overrides every self-derived volume value:
  total_product_qty, eff_bpc_runs (runs_per_copy), eff_is_invention,
  jobs_root, and invention attempts. The editor and the pool aggregator
  both pass it, so their numbers can never drift apart.

Invention (T2) volume model (editor-driven):
- the editor computes invention attempts itself (run_count of T1 BPC jobs ×
  T1 max_runs) and passes invention_total_attempts; cost_bpc =
  attempt_cost × ALL attempts (failed attempts are spent too — the actual
  spend; expected_cost is the analytical per-BPC metric);
- without the override, attempts are derived from the production volume:
  ceil(total / virtual_bpc.runs) (legacy behavior, only reached when
  plan_volume is not supplied).

Public API (calculate_profit signature, ProfitReport/PurchasedItem fields)
is backward compatible: plan_volume is an optional keyword-only addition.
"""
import itertools
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
import math

from src.db.db_manager import (
    get_item_name,
    get_production_plan,
    get_blueprint_entry,
    get_blueprint_row,
    get_plan_invention,
    get_app_settings,
    get_run_price,
)
from src.db.market import get_prices_bulk, DEFAULT_REGION_ID
from src.core.invention import VirtualT2BPC, calculate_invention_cost, PlanVolume


log = logging.getLogger("ocsd.core.profit")

# Unique tag for each calculation run (correlates log lines of one report)
_REPORT_SEQ = itertools.count(1)


@dataclass
class PurchasedItem:
    typeid: int
    name: str
    qty: int
    buy_max: Optional[float] = None
    buy_percentile: Optional[float] = None
    sell_min: Optional[float] = None
    sell_percentile: Optional[float] = None
    unit_price_used: Optional[float] = None
    total_price_used: Optional[float] = None


@dataclass
class ProfitReport:
    cost_materials: float = 0.0
    cost_bpc: float = 0.0
    cost_runs: float = 0.0
    cost_total: float = 0.0
    # tax breakdown (ISK, derived from app_settings rates)
    broker_fee_purchase_isk: float = 0.0   # broker fee on market purchases
    broker_fee_sales_isk: float = 0.0      # broker fee on the product sale
    sales_tax_isk: float = 0.0             # sales tax on the product sale

    product_typeid: int = 0
    product_name: str = ""
    product_buy_max: Optional[float] = None
    product_buy_percentile: Optional[float] = None
    product_sell_min: Optional[float] = None
    product_sell_percentile: Optional[float] = None

    revenue_gross_default: float = 0.0
    revenue_gross_best: float = 0.0
    revenue_gross_realistic: float = 0.0
    revenue_net_default: float = 0.0

    profit: float = 0.0
    margin_percent: float = 0.0

    is_complete: bool = True
    missing_prices: List[int] = field(default_factory=list)
    purchased_items: List[PurchasedItem] = field(default_factory=list)

    is_invention: bool = False
    invention_cost: float = 0.0
    invention_chance: Optional[float] = None
    invention_error: Optional[str] = None   # e.g. zero chance / calc failure
    bpc_shortage: int = 0                   # root runs beyond BPC capacity
    invention_attempts: int = 0             # invention attempts spent
    # Step 9: cost breakdown of ONE invention attempt (ISK)
    invention_attempt_cost: float = 0.0
    invention_run_cost: float = 0.0
    invention_datacore_cost: float = 0.0
    invention_decryptor_cost: float = 0.0
    invention_market_broker_cost: float = 0.0


# ==========================================
# Helper functions
# ==========================================

def _collect_purchased_items(tree: List[Dict[str, Any]]) -> Dict[int, int]:
    """
    Collects nodes we purchase.

    A node is purchased when:
      - produce=False (user buys it), OR
      - it is produced but has no own blueprint and is not a reaction
        (fallback for malformed trees).
    Reaction nodes (activity='reaction', produce=True, has_own_bp=False)
    are NOT purchased: their raw children are.
    """
    items: Dict[int, int] = {}

    def traverse(node):
        tid = node.get("typeid")
        produce = node.get("produce", False)
        has_bp = node.get("has_own_bp", False)
        is_reaction = node.get("activity") == "reaction"

        purchased = False
        if not produce:
            purchased = True
        elif not has_bp and not is_reaction:
            purchased = True

        if purchased and tid is not None:
            items[tid] = items.get(tid, 0) + node.get("qty", 0)

        for child in node.get("children", []):
            traverse(child)

    for root in tree:
        traverse(root)
    return items


def _price_used(p: Optional[Dict[str, Any]], price_mode: str, side: str) -> Optional[float]:
    """Returns price for calculation."""
    if not p:
        return None

    if price_mode == "default":
        return p.get("max_buy_price") if side == "sell" else p.get("min_sell_price")

    if price_mode == "best":
        return p.get("min_sell_price") if side == "sell" else p.get("max_buy_price")

    # realistic
    return p.get("sell_percentile") if side == "sell" else p.get("buy_percentile")


# ==========================================
# Helpers (Step 5b/5c)
# ==========================================

def _derive_root_product_quantity(
        plan: Optional[Dict[str, Any]],
        override: Optional[int],
) -> int:
    """
    product_quantity of the root blueprint:
    explicit override > plan's SDE row > 1.
    """
    if override is not None:
        return max(1, int(override))
    if plan:
        sde = get_blueprint_row(plan['blueprint_bp_typeid'], plan['activity'])
        if sde and sde.get('product_quantity'):
            return int(sde['product_quantity'])
    return 1


def _calc_node_run_costs(tree: List[Dict[str, Any]]) -> float:
    """
    Sum of job costs over produced nodes with own blueprint.
    Job cost = run_costs for the node's PRODUCT (not the blueprint
    copy): get_run_price(node typeid) × node.actual_runs.
    Legacy trees without usable data contribute 0.
    """
    total = 0.0

    def walk(nodes: List[Dict[str, Any]]) -> None:
        nonlocal total
        for n in nodes:
            if n.get("produce") and n.get("has_own_bp"):
                product_tid = n.get("typeid")  # the item this node produces
                runs = n.get("actual_runs") or 0
                if product_tid is not None and runs:
                    unit = get_run_price(product_tid)
                    cost = unit * runs
                    if cost > 0:
                        log.debug(
                            "node run: product=%s (%s) run_price=%s runs=%s -> %.2f",
                            product_tid, n.get("name"), unit, runs, cost,
                        )
                    total += cost
            walk(n.get("children", []))

    walk(tree)
    return total


def _calc_node_bpc_costs(tree: List[Dict[str, Any]]) -> float:
    """
    Step 10: sum of component BPC bpc_cost over produced nodes with own
    blueprint. bpc_cost is a copy-acquisition property (tax-free), charged
    per launch: bpc_cost * jobs_node. Nodes without the field give 0.
    """
    total = 0.0

    def walk(nodes: List[Dict[str, Any]]) -> None:
        nonlocal total
        for n in nodes:
            if n.get("produce") and n.get("has_own_bp"):
                bpc_cost = n.get("bpc_cost", 0.0) or 0.0
                jobs = n.get("jobs_needed") or 0
                if bpc_cost > 0 and jobs:
                    total += bpc_cost * jobs
            walk(n.get("children", []))

    walk(tree)
    return total


# ==========================================
# Main calculation
# ==========================================

def calculate_profit(
        tree: List[Dict[str, Any]],
        total_product_qty: int,
        product_typeid: int,
        scenario_id: Optional[int] = None,   # plan id (production_plan.id)
        region_id: int = DEFAULT_REGION_ID,
        price_mode: str = "default",
        # --- Live-calc parameters (override the plan) ---
        run_price: Optional[float] = None,  # override for ROOT run price
        user_bpc_id: Optional[int] = None,
        bpc_max_runs: Optional[int] = None,
        is_invention_scenario: Optional[bool] = None,
        root_product_quantity: Optional[int] = None,
        invention_params: Optional[Dict[str, Any]] = None,          # live override (editor, before Save)
        invention_total_attempts: Optional[int] = None,             # editor-computed attempts (run_count x T1 runs)
        plan_volume: Optional[PlanVolume] = None,   # authoritative volume (editor/aggregate)
) -> ProfitReport:
    """
    Calculates plan economics (former scenario economics).
    - scenario_id (plan id): BPC params and invention flag come from the DB,
      overridable by explicit arguments; explicit args > plan.
    - run_price overrides ONLY the root operation cost (live editing
      in the GUI before Save); component costs come from run_costs.
    - invention_params: live invention block (editor, before Save).
    - invention_total_attempts: attempts computed by the caller (editor
      model: run_count of T1 BPC jobs × T1 max_runs); cost_bpc covers ALL
      attempts. Without it, attempts are derived from the volume.
    - scenario_id=None: uses the passed arguments (or defaults).
    """
    report_id = next(_REPORT_SEQ)
    log.debug("=== report #%s start: plan=%s product=%s qty=%s mode=%s",
              report_id, scenario_id, product_typeid, total_product_qty,
              price_mode)

    # 1. Load plan and related records (if id given)
    plan = get_production_plan(scenario_id) if scenario_id is not None else None
    blueprint_entry = None
    if plan:
        blueprint_entry = get_blueprint_entry(
            plan['blueprint_bp_typeid'], plan['blueprint_kind']
        )
    if invention_params is None and plan:
        invention_params = get_plan_invention(scenario_id)

    # Authoritative volume (single source of truth) overrides the derived one.
    if plan_volume is not None:
        total_product_qty = plan_volume.total_items

    # 2. Global taxes from app_settings
    settings = get_app_settings()
    sales_tax = settings['sales_tax_percent'] / 100.0
    broker_fee = settings['broker_fee_percent'] / 100.0

    # 3. Resolve parameters (explicit args > plan > defaults)
    if blueprint_entry:
        eff_bpc_runs = bpc_max_runs if bpc_max_runs is not None \
            else blueprint_entry.get('max_runs', 1)
        eff_bpc_id = user_bpc_id if user_bpc_id is not None \
            else plan['blueprint_bp_typeid']
    else:
        eff_bpc_runs = bpc_max_runs if bpc_max_runs is not None else 1
        eff_bpc_id = user_bpc_id

    # Authoritative volume (single source of truth) overrides the derived
    # runs-per-copy. MUST sit AFTER the whole if/else, at function level.
    if plan_volume is not None:
        eff_bpc_runs = plan_volume.runs_per_copy

    # Invention flag: explicit arg > presence of invention params
    if is_invention_scenario is not None:
        eff_is_invention = is_invention_scenario
    else:
        eff_is_invention = invention_params is not None

    if plan_volume is not None:
        eff_is_invention = plan_volume.is_invention

    # 3.5 Root run price: explicit override (live calc) > DB (property of job)
    if run_price is not None:
        eff_root_run_price = float(run_price)
        log.debug(
            "report #%s root run price OVERRIDDEN: %.2f",
            report_id, eff_root_run_price,
        )
    else:
        eff_root_run_price = get_run_price(product_typeid)

    log.debug(
        "report #%s params: bpc=%s runs=%s root_run_price=%s "
        "taxes=%.2f%%/%.2f%% invention=%s plan=%s",
        report_id, eff_bpc_id, eff_bpc_runs, eff_root_run_price,
        sales_tax * 100, broker_fee * 100, eff_is_invention,
        f"#{scenario_id} '{plan['label']}'" if plan else None,
        )

    # 4. Root jobs. Primary source: run_count from the plan (the BPC is
    # always run fully, no ceil-splitting). For live calculations without
    # a saved plan we fall back to ceil(total / (runs_per_copy * pq)).
    root_pq = _derive_root_product_quantity(plan, root_product_quantity)

    if plan is not None and plan.get('run_count'):
        rpj = plan.get('runs_per_job') or eff_bpc_runs or 1
        jobs_root = math.ceil(int(plan['run_count']) / max(1, int(rpj)))
    elif eff_bpc_runs > 0:
        jobs_root = math.ceil(total_product_qty / (eff_bpc_runs * root_pq))
    else:
        jobs_root = 0

    if plan_volume is not None:
        jobs_root = plan_volume.jobs_root

    actual_runs_root = jobs_root * eff_bpc_runs   # launch CAPACITY
    # Money basis (16.12.2026): money = for the runs ACTUALLY EXECUTED.
    # The BPC is always run in full launches, so executed = job capacity
    # (jobs_root * runs_per_job); for T2 manufacturing that is
    # t2_bpcs * runs_per_copy. Single source: PlanVolume.root_runs when
    # the authoritative volume is passed; otherwise the same product
    # jobs_root * eff_bpc_runs (capacity) for legacy paths.
    if plan_volume is not None:
        money_runs = plan_volume.root_runs
    else:
        money_runs = actual_runs_root
    cost_root = eff_root_run_price * money_runs


    log.debug(
        "report #%s root jobs: pq=%s jobs=%s actual_runs=%s "
        "run_price=%s -> cost_root=%.2f",
        report_id, root_pq, jobs_root, actual_runs_root,
        eff_root_run_price, cost_root,
    )

    # 5. Per-node run costs (produced nodes with own blueprint)
    cost_nodes = _calc_node_run_costs(tree)
    cost_runs = cost_root + cost_nodes

    # 6. BPC shortage: root runs beyond BPC capacity (quantity * max_runs)
    bpc_shortage = 0
    if eff_bpc_id:
        entry = blueprint_entry if (
                blueprint_entry and plan
                and plan['blueprint_bp_typeid'] == eff_bpc_id
        ) else get_blueprint_entry(eff_bpc_id, 'bpc')
        if entry:
            capacity = (entry.get('quantity', 1) or 1) * (entry.get('max_runs', 1) or 1)
            bpc_shortage = max(0, actual_runs_root - capacity)
            if bpc_shortage > 0:
                log.warning(
                    "report #%s BPC shortage: actual_runs=%s capacity=%s "
                    "(quantity=%s max_runs=%s) -> shortage=%s",
                    report_id, actual_runs_root, capacity,
                    entry.get('quantity'), entry.get('max_runs'), bpc_shortage,
                )

    # 7. BPC cost
    cost_bpc = 0.0
    virtual_bpc: Optional[VirtualT2BPC] = None
    invention_error: Optional[str] = None
    invention_attempts = 0

    if eff_is_invention and invention_params:
        try:
            # Invention run price: live override from the editor
            # ('t1_invention_run_price' in the invention_params dict) or
            # the item property run_costs(T1 product, 'invention') —
            # single source (решение №2, 16.12.2026).
            inv_run_price = invention_params.get('t1_invention_run_price')
            if inv_run_price is None:
                t1_sde = get_blueprint_row(invention_params['t1_bp_typeid'])
                t1_product = t1_sde['product_typeid'] if t1_sde else None
                inv_run_price = (
                    get_run_price(t1_product, activity='invention')
                    if t1_product else 0.0
                )
            virtual_bpc = calculate_invention_cost(
                t1_bp_typeid=invention_params['t1_bp_typeid'],
                decryptor_typeid=invention_params['decryptor_typeid'],
                invention_run_price=float(inv_run_price),
                region_id=region_id,
            )
        except ValueError as exc:
            invention_error = str(exc)
            log.warning("report #%s invention failed: %s", report_id, exc)

        if virtual_bpc:
            if plan_volume is not None and plan_volume.is_invention:
                # Authoritative: attempts computed by derive_plan_volume
                invention_attempts = max(0, int(plan_volume.invention_attempts))
            elif invention_total_attempts is not None:
                # Editor model: attempts are spent up front
                # (run_count of T1 BPC jobs × T1 max_runs)
                invention_attempts = max(0, int(invention_total_attempts))
            elif virtual_bpc.runs > 0:
                # Legacy: how many attempts cover the production volume
                invention_attempts = math.ceil(total_product_qty / virtual_bpc.runs)

            # ALL attempts are spent, failed ones too. Money = the ACTUAL
            # spend: attempt_cost * attempts. (expected_cost is the
            # analytical per-BPC metric — attempt_cost / chance — NOT the
            # chargeable amount; charging it per attempt double-counts the
            # risk factor: spend / chance.)
            cost_bpc = virtual_bpc.attempt_cost * invention_attempts
            log.info(
                "report #%s invention: chance=%.4f attempts=%s "
                "attempt_cost=%.2f (expected_per_bpc=%.2f) "
                "total_bpc_cost=%.2f",
                report_id, virtual_bpc.success_chance, invention_attempts,
                virtual_bpc.attempt_cost, virtual_bpc.expected_cost,
                cost_bpc,
            )
    elif eff_bpc_id:
        entry = get_blueprint_entry(eff_bpc_id, 'bpc')
        if entry:
            bpc_cost = entry.get('bpc_cost', 0.0) or 0.0
            if bpc_cost > 0:
                cost_bpc = bpc_cost * jobs_root
                log.debug(
                    "report #%s BPC cost: bpc_cost=%s jobs=%s -> %.2f",
                    report_id, bpc_cost, jobs_root, cost_bpc,
                )

    # Step 10: component BPC bpc_cost (additive, tax-free copy acquisition)
    cost_bpc += _calc_node_bpc_costs(tree)

    # 8. Purchases (materials)
    purchased = _collect_purchased_items(tree)
    prices = get_prices_bulk(list(purchased.keys()) + [product_typeid], region_id)

    cost_materials = 0.0
    missing: List[int] = []
    purchased_report: List[PurchasedItem] = []

    for tid, qty in purchased.items():
        p = prices.get(tid)
        unit = _price_used(p, price_mode, side="sell")
        item = PurchasedItem(
            typeid=tid,
            name=get_item_name(tid),
            qty=qty,
            buy_max=p.get("max_buy_price") if p else None,
            buy_percentile=p.get("buy_percentile") if p else None,
            sell_min=p.get("min_sell_price") if p else None,
            sell_percentile=p.get("sell_percentile") if p else None,
        )
        if unit is None or unit == 0:
            missing.append(tid)
            log.warning(
                "report #%s price missing for purchased item %s (%s) "
                "-> excluded from materials cost", report_id, tid, item.name,
            )
        else:
            item.unit_price_used = unit
            item.total_price_used = qty * unit
            cost_materials += item.total_price_used
            log.debug(
                "report #%s purchase: %s (%s) qty=%s unit=%s -> %.2f",
                report_id, tid, item.name, qty, unit, item.total_price_used,
            )
        purchased_report.append(item)

    log.debug(
        "report #%s materials total=%.2f (items=%s, missing=%s)",
        report_id, cost_materials, len(purchased), missing,
    )

    # 9. Finished product prices
    pp = prices.get(product_typeid)
    product_buy_max = pp.get("max_buy_price") if pp else None
    product_buy_percentile = pp.get("buy_percentile") if pp else None
    product_sell_min = pp.get("min_sell_price") if pp else None
    product_sell_percentile = pp.get("sell_percentile") if pp else None

    unit_default = _price_used(pp, "default", side="buy")
    unit_best = _price_used(pp, "best", side="buy")
    unit_realistic = _price_used(pp, "realistic", side="buy")

    if unit_default is None or unit_default == 0:
        if product_typeid not in missing:
            missing.append(product_typeid)
            log.warning(
                "report #%s price missing for product %s (%s)",
                report_id, product_typeid, get_item_name(product_typeid),
            )

    revenue_gross_default = total_product_qty * (unit_default or 0.0)
    revenue_gross_best = total_product_qty * (unit_best or 0.0)
    revenue_gross_realistic = total_product_qty * (unit_realistic or 0.0)

    log.debug(
        "report #%s revenue: unit_default=%s gross=%.2f",
        report_id, unit_default, revenue_gross_default,
    )

    # 10. Revenue after taxes (breakdown for display; net value unchanged)
    broker_fee_sales_isk = revenue_gross_default * broker_fee
    sales_tax_isk = revenue_gross_default * sales_tax
    revenue_net_default = (
        revenue_gross_default - broker_fee_sales_isk - sales_tax_isk
    )

    # 11. Total (broker fee applies to market purchases: materials)
    broker_fee_purchase_isk = cost_materials * broker_fee
    total_cost = (
        cost_materials + broker_fee_purchase_isk + cost_bpc + cost_runs
    )
    profit = revenue_net_default - total_cost
    margin = (profit / revenue_net_default * 100) if revenue_net_default > 0 else 0.0

    log.info(
        "report #%s DONE: revenue_net=%.2f | materials=%.2f "
        "buy_broker=%.2f bpc=%.2f jobs=%.2f | sales_broker=%.2f "
        "sales_tax=%.2f | total=%.2f | profit=%.2f (%.2f%%) | "
        "complete=%s invention=%s chance=%s attempts=%s shortage=%s",
        report_id, revenue_net_default, cost_materials,
        broker_fee_purchase_isk, cost_bpc, cost_runs,
        broker_fee_sales_isk, sales_tax_isk,
        total_cost, profit, margin, len(missing) == 0,
        eff_is_invention,
        f"{virtual_bpc.success_chance:.4f}" if virtual_bpc else None,
        invention_attempts, bpc_shortage,
                                    )

    return ProfitReport(
        cost_materials=cost_materials,
        cost_bpc=cost_bpc,
        cost_runs=cost_runs,
        cost_total=total_cost,
        broker_fee_purchase_isk=broker_fee_purchase_isk,
        broker_fee_sales_isk=broker_fee_sales_isk,
        sales_tax_isk=sales_tax_isk,
        product_typeid=product_typeid,
        product_name=get_item_name(product_typeid),
        product_buy_max=product_buy_max,
        product_buy_percentile=product_buy_percentile,
        product_sell_min=product_sell_min,
        product_sell_percentile=product_sell_percentile,
        revenue_gross_default=revenue_gross_default,
        revenue_gross_best=revenue_gross_best,
        revenue_gross_realistic=revenue_gross_realistic,
        revenue_net_default=revenue_net_default,
        profit=profit,
        margin_percent=margin,
        is_complete=(len(missing) == 0),
        missing_prices=missing,
        purchased_items=purchased_report,
        is_invention=eff_is_invention,
        invention_cost=cost_bpc if eff_is_invention else 0.0,
        invention_chance=virtual_bpc.success_chance if virtual_bpc else None,
        invention_error=invention_error,
        bpc_shortage=bpc_shortage,
        invention_attempts=invention_attempts,
        invention_attempt_cost=virtual_bpc.attempt_cost if virtual_bpc else 0.0,
        invention_run_cost=virtual_bpc.invention_run_cost if virtual_bpc else 0.0,
        invention_datacore_cost=virtual_bpc.datacore_cost if virtual_bpc else 0.0,
        invention_decryptor_cost=virtual_bpc.decryptor_cost if virtual_bpc else 0.0,
        invention_market_broker_cost=virtual_bpc.market_broker_cost if virtual_bpc else 0.0,
    )