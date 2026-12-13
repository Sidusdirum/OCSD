"""
tree_builder.py — Step 4: per-node production tree.

Model (top-down):
  - Each produced node takes its own params (me, max_runs) from the user
    'blueprint' entry (kind='bpc'); defaults: me=0, max_runs=1.
    product_quantity and has_me come from SDE.
  - Child consumption uses the PARENT's me/max_runs (parent ME reduces the
    parent's per-run material usage):
        per_job = ceil(base * (1 - parent.me/100) * parent.max_runs)
    EVE exception: materials with base quantity of 1 per run are NOT reduced
    by ME (verified on Mobile Tractor Unit, ME 10: Wetware Mainframe and
    Small Tractor Beam I stay at full quantity).
  - Jobs of a node use its OWN params:
        jobs = ceil(qty / (max_runs * product_quantity))
  - The root product is NOT a node; root jobs:
        ceil(total_product_qty / (root_max_runs * root_product_quantity))
    Root me/max_runs come from caller (editor form; transitional).
    structure_me_bonus (percent, the plan's structure-bonus choice) is
    applied AFTER the BPC ME to the ROOT product's materials only
    (per-node ME bonuses are a separate future story).
  - Job COSTS are not stored on nodes or blueprints: they are a property of
    the produced item (run_costs table, keyed by product +
    location). profit.py resolves them via get_run_price(node.product_typeid).
  - Reactions: a material without a manufacturing blueprint but with a
    reaction recipe becomes an activity='reaction' node (has_me=0);
    its children are the recipe's raw materials (purchased). Reaction raw
    materials are SCALED to the actual output: one pass yields r_pq units
    but ceil-rounding may require fewer, so raw = ceil(raw_base_per_unit * qty / jobs).
    No deep recursion into reactions (raw materials are leaves).
  - apply_scenario() below is LEGACY (global ME/runs for all nodes),
    kept for backward compatibility; new code uses build_scenario_tree().
"""
import logging
import math
from typing import List, Dict, Any, Optional, Set

from src.db.db_manager import (
    get_item_names_bulk,
    get_materials_for_blueprint,
    get_blueprint_map_for_products,
    get_activity_info,
    get_blueprint_row,
    get_blueprint_entry,
    get_reaction_products_for_materials,
    ACTIVITY_MANUFACTURING,
)
from src.db.market import get_prices_bulk, DEFAULT_REGION_ID

log = logging.getLogger("ocsd.core.tree")


# ==========================================
# LEGACY: old global-semantics scenario application.
# Kept for backward compatibility (old imports/tests).
# New code should use build_scenario_tree (per-node model).
# ==========================================

def apply_scenario(
        tree: List[Dict[str, Any]],
        total_product_qty: int,
        me: int,
        bpc_max_runs: int,
        strategy_map: Optional[Dict[int, bool]] = None,
) -> List[Dict[str, Any]]:
    """Applies GLOBAL scenario parameters to the tree (legacy semantics)."""
    # ValueError instead of assert: assert is disabled under python -O
    if not 0 <= me <= 20:
        raise ValueError(f"ME out of range: {me}")
    if bpc_max_runs < 1:
        raise ValueError("bpc_max_runs must be >= 1")
    if total_product_qty < 1:
        raise ValueError("total_product_qty must be >= 1")

    jobs_needed = math.ceil(total_product_qty / bpc_max_runs)
    actual_runs = jobs_needed * bpc_max_runs
    me_factor = 1.0 - me / 100.0

    def _apply(node: Dict[str, Any]) -> Dict[str, Any]:
        new_node = dict(node)
        base = node.get("quantity_per_run", 1)
        has_me = node.get("has_me", 1)

        if has_me:
            per_job = math.ceil(base * me_factor * bpc_max_runs)
        else:
            per_job = math.ceil(base * bpc_max_runs)  # no ME (reactions, invention)

        new_node["qty_per_job"] = per_job
        new_node["qty"] = per_job * jobs_needed
        new_node["actual_runs"] = actual_runs

        tid = node.get("typeid")
        if tid is not None and strategy_map and tid in strategy_map:
            new_node["produce"] = strategy_map[tid]

        new_node["children"] = [_apply(c) for c in node.get("children", [])]
        return new_node

    return [_apply(root) for root in tree]


# ==========================================
# NEW: per-node model (Step 4)
# ==========================================

def _node_bp_params(child_bp_typeid: int) -> Dict[str, Any]:
    """
    Own parameters of a node's blueprint:
    me / max_runs from the user 'blueprint' entry (bpc);
    product_quantity / has_me from SDE. Defaults when no entry: 0 / 1.
    """
    entry = get_blueprint_entry(child_bp_typeid, "bpc")
    sde = get_blueprint_row(child_bp_typeid, ACTIVITY_MANUFACTURING)

    product_quantity = (sde['product_quantity'] or 1) if sde else 1
    has_me = (sde['has_me'] if sde and sde['has_me'] is not None else 1)

    if entry:
        me = entry['me']
        max_runs = entry['max_runs']
        base_cost = entry.get('base_cost', 0.0) or 0.0
    else:
        me, max_runs, base_cost = 0, 1, 0.0

    return {
        "me": me,
        "max_runs": max_runs,
        "base_cost": base_cost,
        "product_quantity": product_quantity,
        "has_me": has_me,
    }


def _build_nodes(
        bp_typeid: int,
        ctx: Dict[str, Any],
        strategy_map: Optional[Dict[int, bool]],
        depth: int,
        depth_limit: int,
        visited: Set[int],
) -> List[Dict[str, Any]]:
    """
    Builds material nodes of ONE blueprint.

    ctx: {"me", "max_runs", "has_me", "jobs"} — parameters of the blueprint
    that PRODUCES the parent product (its ME/runs define material usage).

    Returns a list of node dicts (materials of this blueprint).
    """
    materials = get_materials_for_blueprint(bp_typeid, ACTIVITY_MANUFACTURING)
    if not materials:
        return []

    me_factor = (1.0 - ctx['me'] / 100.0) if ctx['has_me'] else 1.0
    bonus = ctx.get('structure_bonus', 0.0)
    bonus_factor = (1.0 - bonus / 100.0) if (ctx['has_me'] and bonus > 0) else 1.0
    # Launch size for this blueprint's materials (runs per job).
    runs_per_job = ctx.get('runs_per_job', ctx['max_runs'])

    mat_ids = list(materials.keys())
    name_map = get_item_names_bulk(mat_ids)
    bp_map = get_blueprint_map_for_products(mat_ids)

    log.debug(
        "building materials of bp=%s (depth=%s, parent ctx: me=%s max_runs=%s "
        "has_me=%s jobs=%s)",
        bp_typeid, depth, ctx['me'], ctx['max_runs'], ctx['has_me'], ctx['jobs'],
    )

    nodes: List[Dict[str, Any]] = []
    for mat_id, base in materials.items():
        # EVE exception: ME does not reduce materials whose base usage is
        # exactly 1 per run (e.g. Wetware Mainframe on Mobile Tractor Unit).
        # The structure ME bonus follows the same rule (to be verified on
        # live data; per-node ME is a separate story).
        if ctx['has_me'] and base == 1 and (ctx['me'] > 0 or bonus > 0):
            per_job = runs_per_job
        else:
            per_job = math.ceil(
                base * me_factor * bonus_factor * runs_per_job)
        qty = per_job * ctx['jobs']

        produce_self = True
        if strategy_map is not None and mat_id in strategy_map:
            produce_self = strategy_map[mat_id]

        child_bp = bp_map.get(mat_id)

        node: Dict[str, Any] = {
            "typeid": mat_id,
            "name": name_map.get(mat_id, f"Unknown:{mat_id}"),
            "quantity_per_run": base,
            "produce": produce_self,
            "has_own_bp": child_bp is not None,
            "has_me": ctx['has_me'],
            "activity": ACTIVITY_MANUFACTURING,
            "children": [],
            "qty_per_job": per_job,
            "qty": qty,
            "me": 0,
            "max_runs": 1,
            "product_quantity": 1,
            "jobs_needed": 0,
            "actual_runs": 0,
        }

        if produce_self and child_bp is not None:
            # --- manufacturing node with own blueprint ---
            params = _node_bp_params(child_bp)
            pq = params['product_quantity'] or 1
            # Node launch size: runs_per_job defaults to the copy's max_runs
            # (explicit per-node runs_per_job is a Global-tree concern).
            child_runs_per_job = params['max_runs']
            jobs_node = max(1, math.ceil(qty / (child_runs_per_job * pq)))
            actual_runs = jobs_node * child_runs_per_job

            node.update({
                "me": params['me'],
                "max_runs": params['max_runs'],
                "base_cost": params['base_cost'],
                "product_quantity": pq,
                "jobs_needed": jobs_node,
                "actual_runs": actual_runs,
            })

            log.debug(
                "mfg node %s (%s): base=%s per_job=%s qty=%s | own bp=%s "
                "me=%s max_runs=%s pq=%s -> jobs=%s actual_runs=%s",
                mat_id, node["name"], base, per_job, qty,
                child_bp, params['me'], params['max_runs'], pq,
                jobs_node, actual_runs,
            )

            if depth < depth_limit and child_bp not in visited:
                visited.add(child_bp)
                try:
                    node["children"] = _build_nodes(
                        child_bp,
                        {
                            "me": params['me'],
                            "max_runs": params['max_runs'],
                            "runs_per_job": child_runs_per_job,
                            "has_me": params['has_me'],
                            "jobs": jobs_node,
                        },
                        strategy_map,
                        depth + 1,
                        depth_limit,
                        visited,
                        )
                finally:
                    visited.discard(child_bp)
            else:
                log.debug(
                    "mfg node %s: children NOT built (depth=%s limit=%s "
                    "visited=%s)", mat_id, depth, depth_limit,
                    child_bp in visited,
                    )

        elif produce_self and child_bp is None:
            # --- reaction node (no manufacturing blueprint) ---
            reactions = get_reaction_products_for_materials([mat_id])
            if reactions:
                r = reactions[0]
                r_bp = r['blueprint_typeid']
                r_pq = r['product_quantity'] or 1
                jobs_node = max(1, math.ceil(qty / r_pq))
                output_scale = qty / (jobs_node * r_pq)

                node.update({
                    "activity": "reaction",
                    "me": 0,
                    "max_runs": 1,
                    "product_quantity": r_pq,
                    "jobs_needed": jobs_node,
                    "actual_runs": jobs_node,
                })

                log.debug(
                    "reaction node %s (%s): qty=%s recipe_bp=%s r_pq=%s -> "
                    "jobs=%s output_scale=%s",
                    mat_id, node["name"], qty, r_bp, r_pq,
                    jobs_node, output_scale,
                )

                # reaction raw materials — purchased leaves (no deep recursion)
                if depth < depth_limit and r_bp not in visited:
                    visited.add(r_bp)
                    try:
                        r_materials = get_materials_for_blueprint(r_bp, "reaction")
                        raw_nodes = []
                        for raw_id, raw_base in r_materials.items():
                            # exact per-unit consumption scaled to actual output
                            raw_per_unit = raw_base / r_pq
                            raw_total_exact = raw_per_unit * qty
                            raw_per_job = math.ceil(raw_total_exact / jobs_node)
                            raw_nodes.append({
                                "typeid": raw_id,
                                "name": name_map.get(raw_id, f"Unknown:{raw_id}"),
                                "quantity_per_run": raw_base,
                                "produce": False,
                                "has_own_bp": False,
                                "has_me": 0,
                                "activity": "reaction",
                                "children": [],
                                "qty_per_job": raw_per_job,
                                "qty": raw_per_job * jobs_node,
                                "me": 0,
                                "max_runs": 1,
                                "product_quantity": 1,
                                "jobs_needed": 0,
                                "actual_runs": 0,
                            })
                            log.debug(
                                "reaction raw %s: base=%s per_unit=%s "
                                "exact=%s per_job=%s qty=%s",
                                raw_id, raw_base, raw_per_unit,
                                raw_total_exact, raw_per_job,
                                raw_per_job * jobs_node,
                                )
                        node["children"] = raw_nodes
                        # enrich names for raw materials not in parent map
                        extra_ids = [n["typeid"] for n in raw_nodes]
                        if extra_ids:
                            extra_names = get_item_names_bulk(extra_ids)
                            for n in raw_nodes:
                                n["name"] = extra_names.get(
                                    n["typeid"], f"Unknown:{n['typeid']}"
                                )
                    finally:
                        visited.discard(r_bp)
            else:
                log.debug(
                    "node %s (%s): no mfg bp and no reaction recipe -> "
                    "purchased leaf", mat_id, node["name"],
                )

        nodes.append(node)

    return nodes


def build_scenario_tree(
        bp_typeid: int,
        total_product_qty: int,
        me: int,
        bpc_max_runs: int,
        runs_per_job: Optional[int] = None,
        strategy_map: Optional[Dict[int, bool]] = None,
        depth_limit: int = 6,
        region_id: int = DEFAULT_REGION_ID,
        jobs_root_override: Optional[int] = None,
        structure_me_bonus: float = 0.0,
) -> List[Dict[str, Any]]:
    """
    Builds the full scenario tree with per-node parameters and prices.

    Root (product) is not a node. Jobs of the root:
      - if jobs_root_override is given (plan's run_count): exactly that
        many jobs - the BPC is always run fully, no ceil-splitting;
      - otherwise derived from volume:
        ceil(total_product_qty / (runs_per_job * root_product_quantity)).
    Root me / bpc_max_runs / runs_per_job come from the caller (editor form
    — transitional); runs_per_job defaults to bpc_max_runs (full launch).
    """

    if not 0 <= me <= 20:
        raise ValueError(f"ME out of range: {me}")
    if not 0 <= structure_me_bonus <= 100:
        raise ValueError(
            f"structure_me_bonus out of range: {structure_me_bonus}")
    if bpc_max_runs < 1:
        raise ValueError("bpc_max_runs must be >= 1")
    if total_product_qty < 1:
        raise ValueError("total_product_qty must be >= 1")

    # Launch size (runs per job). Explicit run-model input; defaults to the
    # copy's max_runs (full launch). Stage 6 will allow runs_per_job < max_runs.
    eff_runs_per_job = runs_per_job if runs_per_job is not None else bpc_max_runs
    if not 1 <= eff_runs_per_job <= bpc_max_runs:
        raise ValueError(
            f"runs_per_job out of range: {runs_per_job} "
            f"(must be 1..{bpc_max_runs})")

    root_sde = get_blueprint_row(bp_typeid, ACTIVITY_MANUFACTURING)
    root_pq = (root_sde['product_quantity'] or 1) if root_sde else 1
    root_has_me = (root_sde['has_me'] if root_sde and root_sde['has_me'] is not None else 1)

    if jobs_root_override is not None:
        # Explicit run count from the plan: the BPC is always run fully
        jobs_root = max(1, int(jobs_root_override))
    else:
        jobs_root = math.ceil(total_product_qty / (eff_runs_per_job * root_pq))

    ctx = {
        "me": me,
        "max_runs": bpc_max_runs,
        "runs_per_job": eff_runs_per_job,
        "has_me": root_has_me,
        "jobs": jobs_root,
        "structure_bonus": structure_me_bonus,
    }

    log.debug(
        "tree build start: root_bp=%s total_qty=%s me=%s runs=%s -> "
        "root_pq=%s root_has_me=%s jobs_root=%s",
        bp_typeid, total_product_qty, me, bpc_max_runs,
        root_pq, root_has_me, jobs_root,
    )

    tree = _build_nodes(bp_typeid, ctx, strategy_map, 0, depth_limit, set())

    # Prices in one bulk query for all tree typeids
    typeids = _collect_typeids(tree)
    if typeids:
        prices = get_prices_bulk(typeids, region_id)
        _annotate_prices(tree, prices)

    log.info(
        "tree built: root_bp=%s nodes=%s priced=%s (region=%s)",
        bp_typeid, len(typeids), "yes" if typeids else "no", region_id,
    )

    return tree


# ==========================================
# LEGACY: old recipe tree builder (kept for compatibility).
# New code uses build_scenario_tree with the per-node model.
# ==========================================

def build_production_tree(
        bp_typeid: int,
        depth_limit: int = 6,
        current_depth: int = 0,
        visited_bps: Optional[Set[int]] = None,
        strategy_map: Optional[Dict[int, bool]] = None,
) -> List[Dict[str, Any]]:
    """Recursively builds the production tree for a blueprint (legacy)."""
    if current_depth >= depth_limit:
        return []
    if visited_bps is None:
        visited_bps = set()
    if bp_typeid in visited_bps:
        return []

    materials = get_materials_for_blueprint(bp_typeid, activity="manufacturing")
    if not materials:
        return []

    activity_info = get_activity_info(bp_typeid, "manufacturing")
    has_me = activity_info['has_me'] if activity_info else 1

    visited_bps.add(bp_typeid)
    try:
        mat_ids = list(materials.keys())
        name_map = get_item_names_bulk(mat_ids)
        bp_map = get_blueprint_map_for_products(mat_ids)

        nodes: List[Dict[str, Any]] = []
        for mat_id, qty in materials.items():
            child_bp = bp_map.get(mat_id)
            has_own_bp = child_bp is not None

            produce_self = True
            if strategy_map is not None and mat_id in strategy_map:
                produce_self = strategy_map[mat_id]

            node: Dict[str, Any] = {
                "typeid": mat_id,
                "name": name_map.get(mat_id, f"Unknown:{mat_id}"),
                "quantity_per_run": qty,
                "produce": produce_self,
                "has_own_bp": has_own_bp,
                "has_me": has_me,
                "children": [],
            }
            if produce_self and has_own_bp:
                node["children"] = build_production_tree(
                    child_bp,
                    depth_limit=depth_limit,
                    current_depth=current_depth + 1,
                    visited_bps=visited_bps,
                    strategy_map=strategy_map,
                )
            nodes.append(node)
        return nodes
    finally:
        visited_bps.discard(bp_typeid)


# ==========================================
# Prices in tree nodes (Step 5.1)
# ==========================================
# buy_price     = max_buy_price        (purchase, per unit — display-only)
# sell_price    = min_sell_price       (instant sale revenue, per unit)
# produce_price = raw-material cost per unit
#                 (raw materials bought at max_buy_price; ME not included -
#                  approximate display value, exact cost is in profit summary)
# Missing price -> field absent (model shows an empty cell).

def _collect_typeids(nodes: List[Dict[str, Any]]) -> List[int]:
    """All typeids in the tree (recursive)."""
    ids: List[int] = []
    for node in nodes:
        tid = node.get("typeid")
        if tid is not None:
            ids.append(tid)
        ids.extend(_collect_typeids(node.get("children", [])))
    return ids


def _price(prices: Dict[int, Dict[str, Any]], typeid: int, key: str) -> Optional[float]:
    """Price from snapshot by key; None if item or price is missing."""
    p = prices.get(typeid)
    if not p:
        return None
    val = p.get(key)
    return float(val) if val is not None else None


def _produce_unit_cost(node: Dict[str, Any], prices: Dict[int, Dict[str, Any]]) -> Optional[float]:
    """
    Raw-material cost to produce ONE unit of this node (recursive).
    - Produced node with children:
          (sum(child_unit_cost * quantity_per_run) ) / product_quantity
      (product_quantity normalizes recipe output to one unit)
    - Otherwise (buy / raw material): purchase price max_buy_price.
    None if any price is missing in the chain.
    """
    tid = node.get("typeid")
    children = node.get("children", [])

    if node.get("produce") and children:
        total = 0.0
        for child in children:
            child_unit = _produce_unit_cost(child, prices)
            if child_unit is None:
                return None
            total += child_unit * float(child.get("quantity_per_run", 1))
        pq = float(node.get("product_quantity", 1) or 1)
        return total / pq

    return _price(prices, tid, "max_buy_price") if tid is not None else None


def _annotate_prices(
        nodes: List[Dict[str, Any]],
        prices: Dict[int, Dict[str, Any]],
) -> None:
    """Sets buy_price / sell_price / produce_price fields on nodes."""
    for node in nodes:
        tid = node.get("typeid")
        qty = float(node.get("qty", 0))

        unit_buy = _price(prices, tid, "max_buy_price") if tid is not None else None
        unit_sell = _price(prices, tid, "min_sell_price") if tid is not None else None

        if unit_buy is not None:
            node["buy_price"] = unit_buy
        if unit_sell is not None:
            node["sell_price"] = unit_sell

        if node.get("produce"):
            unit_cost = _produce_unit_cost(node, prices)
            if unit_cost is not None:
                node["produce_price"] = unit_cost
            elif unit_buy is None and unit_sell is None:
                log.debug(
                    "price missing for produced node %s (%s) -> "
                    "produce_price not set", tid, node.get("name"),
                )

        _annotate_prices(node.get("children", []), prices)