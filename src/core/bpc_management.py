"""
bpc_management.py — transitional layer (to be removed on the GUI step).

Contains two layers:

1. Native plans API: thin wrappers over db_manager for production plans
   (production_plan + blueprint + plan_strategy + plan_invention).

2. Compatibility "scenario" layer: legacy names/signatures mapped onto the
   new schema so the transitional GUI keeps working. Removed once the GUI
   moves to the native API.

Volume and cost model:
- a plan stores ONLY run_count (how many times the BPC is launched fully);
  produced volume is derived: run_count * runs_per_copy * product_quantity;
- BPC copy params (me, te, max_runs, bpc_cost) belong to the 'blueprint'
  entry and are entered once in BpcDialog; create_scenario NEVER
  overwrites an existing copy;
- job cost is the price of ONE FULL JOB, stored in run_costs
  as an item property (set_run_price);
- plan status tracking was removed; compat layer always returns "planned".
"""
import sqlite3
from typing import List, Dict, Any, Optional

from src.db.db_manager import (
    get_blueprint_row,
    get_blueprint_entry,
    get_item_name,
    upsert_blueprint,
    set_run_price,
    get_run_price,
    create_production_plan,
    get_production_plan,
    get_active_plan,
    list_plans,
    set_active_plan,
    delete_production_plan,
    set_plan_strategy,
    get_plan_strategy,
    get_plan_invention,
)

# Status tracking was removed from the schema; kept for imports.
VALID_STATUSES = ("planned",)


# ==========================================
# 1. Native plans API
# ==========================================

def delete_plan(plan_id: int) -> bool:
    """Deletes a plan (strategy and invention cascade)."""
    return delete_production_plan(plan_id)


def set_active_plan_id(plan_id: int) -> None:
    """Makes a plan the single active one (LEGACY; use set_plan_active)."""
    set_active_plan(plan_id)


def get_plan_full(plan_id: int) -> Optional[Dict[str, Any]]:
    """
    Full plan snapshot: {plan, blueprint, strategy, invention}.
    Single read point for the GUI step and calculations.
    """
    plan = get_production_plan(plan_id)
    if not plan:
        return None
    return {
        "plan": plan,
        "blueprint": get_blueprint_entry(plan["blueprint_bp_typeid"], plan["blueprint_kind"]),
        "strategy": get_plan_strategy(plan_id),
        "invention": get_plan_invention(plan_id),
    }


# ==========================================
# 2. Compatibility layer: scenarios -> plans
# ==========================================

def create_scenario(
        bp_typeid: int, label: str, run_count: int,
        user_bpc_id: Optional[int] = None,
        run_price: Optional[float] = None,
) -> int:
    """
    Creates a production plan (compat with legacy create_scenario).
    Returns the plan id.

    Volume model (run-centric):
      - run_count = number of RUNS (the atom of output and money); money is
        linear in executed runs;
      - run_price = work cost of ONE run (stored in run_costs as an item
        property) — OPTIONAL: None means "the plan does not own the price"
        (the canonical editor is the BPC dialog; the T1 plan save passes
        None so run_costs is never overwritten by the plan flow);
      - BPC copy params (me/te/max_runs/bpc_cost) belong to the blueprint
        entry and are never overwritten here (a copy is created only when
        missing).
    """
    bp_row = get_blueprint_row(bp_typeid)
    if not bp_row:
        raise ValueError(f"Blueprint {bp_typeid} not found in SDE (manufacturing).")

    product_typeid = bp_row['product_typeid']

    # BPC copy: create only when missing; never touch existing params.
    bpc_bp_typeid = user_bpc_id if user_bpc_id else bp_typeid
    if get_blueprint_entry(bpc_bp_typeid, "bpc") is None:
        upsert_blueprint(
            bp_typeid=bpc_bp_typeid,
            kind="bpc",
        )

    # Job cost: property of the item's job (one full job = one BPC launch).
    # None = the plan does not own the price (BPC dialog is canonical).
    if run_price is not None:
        set_run_price(product_typeid, run_price)

    try:
        return create_production_plan(
            label=label,
            product_typeid=product_typeid,
            run_count=run_count,
            blueprint_bp_typeid=bpc_bp_typeid,
            blueprint_kind="bpc",
            activity="manufacturing",
        )
    except sqlite3.IntegrityError:
        raise ValueError(f"A scenario named '{label}' already exists for this blueprint.")


def _derive_volume(plan: Dict[str, Any]) -> int:
    """Derived produced volume: run_count * runs_per_copy * product_quantity."""
    bp_entry = get_blueprint_entry(plan['blueprint_bp_typeid'], plan['blueprint_kind']) or {}
    runs_per_copy = bp_entry.get('max_runs', 1) or 1
    sde = get_blueprint_row(plan['blueprint_bp_typeid'], plan['activity'])
    pq = (sde['product_quantity'] or 1) if sde else 1
    return (plan.get('run_count', 1) or 1) * runs_per_copy * pq


def get_scenario_by_id(scenario_id: int) -> Optional[Dict[str, Any]]:
    """Full legacy-format scenario (plan) data. None if not found."""
    plan = get_production_plan(scenario_id)
    if not plan:
        return None

    bp_entry = get_blueprint_entry(plan['blueprint_bp_typeid'], plan['blueprint_kind']) or {}
    invention = get_plan_invention(scenario_id)
    runs_per_copy = bp_entry.get('max_runs', 1) or 1

    return {
        'id': plan['id'],
        'label': plan['label'],
        'bp_typeid': plan['blueprint_bp_typeid'],
        'me': bp_entry.get('me', 0),
        'te': bp_entry.get('te', 0),
        'run_count': plan.get('run_count', 1),
        'total_product_qty': _derive_volume(plan),  # derived, not stored
        'bpc_max_runs': runs_per_copy,
        'user_bpc_id': plan['blueprint_bp_typeid'],
        # run price now lives in run_costs (item property)
        'run_price': get_run_price(plan['product_typeid']),
        'is_invention_scenario': invention is not None,
        'is_active': plan['is_active'],
        'status': 'planned',  # statuses removed from the schema
        'product_typeid': plan['product_typeid'],
        'product_name': get_item_name(plan['product_typeid']),
        'activity': plan['activity'],
        'structure_me_bonus_key': plan.get('structure_me_bonus_key', 'none'),
    }


def list_all_scenarios() -> List[Dict[str, Any]]:
    """All plans in legacy format (for overview)."""
    result = []
    for plan in list_plans():
        scen = get_scenario_by_id(plan['id'])
        if scen:
            result.append(scen)
    return result


def group_scenarios_by_product() -> Dict[int, List[Dict[str, Any]]]:
    """On-the-fly grouping: {product_typeid: [scenarios]}."""
    result: Dict[int, List[Dict[str, Any]]] = {}
    for s in list_all_scenarios():
        pid = s.get('product_typeid')
        if pid is None:
            continue
        result.setdefault(pid, []).append(s)
    return result


def set_active_scenario(scenario_id: int) -> None:
    """Makes a scenario active (LEGACY single-active semantics)."""
    if not get_production_plan(scenario_id):
        raise ValueError(f"Scenario #{scenario_id} not found")
    set_active_plan(scenario_id)


def set_scenario_status(scenario_id: int, status: str) -> None:
    """No-op: status tracking was removed from the schema."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status}. Allowed: {VALID_STATUSES}")


def set_component_strategy(scenario_id: int, typeid: int, produce_self: bool) -> None:
    """Plan strategy: produce the component ourselves or buy it."""
    set_plan_strategy(scenario_id, typeid, produce_self)


def get_strategy_map_for_scenario(scenario_id: int) -> Dict[int, bool]:
    """{typeid: produce_self} for a scenario."""
    return get_plan_strategy(scenario_id)


def collect_all_component_ids(tree: List[Dict[str, Any]]) -> List[int]:
    """Pure function: collects node typeids of the tree (without root)."""
    ids: List[int] = []
    for node in tree:
        if node.get("is_root"):
            continue
        if node.get("has_own_bp"):
            ids.append(node["typeid"])
        if node.get("children"):
            ids.extend(collect_all_component_ids(node["children"]))
    return ids


# ==========================================
# 3. Console input helpers (unchanged - pure functions)
# ==========================================

def _input_int(prompt: str, min_val: int, max_val: Optional[int] = None) -> int:
    while True:
        try:
            value = int(input(prompt).strip())
        except ValueError:
            print("❌ Enter an integer.")
            continue
        if value < min_val:
            print(f"❌ Value must be >= {min_val}.")
            continue
        if max_val is not None and value > max_val:
            print(f"❌ Value must be <= {max_val}.")
            continue
        return value


def _input_float(prompt: str, min_val: float = 0.0) -> float:
    while True:
        try:
            value = float(input(prompt).strip())
        except ValueError:
            print("❌ Enter a number.")
            continue
        if value < min_val:
            print(f"❌ Value must be >= {min_val}.")
            continue
        return value


# ==========================================
# 4. Interactive scenarios (rewritten later)
# ==========================================

def _choose_or_create_bpc(bp_typeid: int, scenario_label: str):
    raise NotImplementedError(
        "_choose_or_create_bpc() will be rewritten on the new blueprint "
        "table during the GUI step (BPCs are created via NewBPCDialog now)."
    )


def _create_invention_scenario(bp_typeid: int, t2_product_typeid: int,
                               label: str, total_qty: int):
    raise NotImplementedError(
        "_create_invention_scenario() will be rewritten on plan_invention "
        "during the GUI step."
    )


def create_new_scenario_interactive(
        bp_typeid: int,
        t2_product_typeid: int,
        is_t2: bool,
        max_production_limit: Optional[int] = None,
):
    raise NotImplementedError(
        "create_new_scenario_interactive() will be rewritten on the "
        "production_plan schema during the GUI step."
    )