"""
blueprints.py — Step 7: user blueprints & plans manager.

A thin service layer over db_manager for the GUI:

- User blueprints (table `blueprint`, kind bpo/bpc/reaction):
  list / get / create / update / delete (delete checks references in
  production plans and inventions);
- Plans (production_plan): create (manufacturing/reaction), with an
  optional invention block (plan_invention) for T2 products;
- Pool membership: set_plan_active / get_pool_plans (is_active = "plan
  is in the production pool", many plans may be active).

Cost model:
- BPC copy params (me, te, max_runs, base_cost) belong to the blueprint
  entry;
- job cost is NOT part of the blueprint copy: it is a property of the
  job producing an item (production_job_costs table, db_manager
  get_job_cost/set_job_cost).

All business rules (validation, reference checks) live in db_manager;
this module adds convenient composition for the UI layer.
"""
from typing import List, Dict, Any, Optional

from src.db.db_manager import (
    get_blueprint_entry,
    list_blueprints,
    upsert_blueprint,
    update_blueprint_fields,
    delete_blueprint,
    find_blueprint_references,
    get_blueprint_row,
    get_item_name,
    create_production_plan,
    get_production_plan,
    list_plans,
    set_plan_active,
    get_pool_plans,
    delete_production_plan,
    save_plan_invention,
    get_plan_invention,
    VALID_BLUEPRINT_KINDS,
)


# ==========================================
# User blueprints
# ==========================================

def list_user_blueprints(
        kind: Optional[str] = None,
        with_details: bool = True,
) -> List[Dict[str, Any]]:
    """
    User blueprints with resolved item names.
    kind: None (all) / 'bpo' / 'bpc' / 'reaction'.
    with_details: add product info (name, typeid) via SDE.
    """
    if kind is not None and kind not in VALID_BLUEPRINT_KINDS:
        raise ValueError(f"Invalid kind: {kind}. Expected one of {VALID_BLUEPRINT_KINDS}")

    rows = list_blueprints(kind)
    if not with_details:
        return rows

    for row in rows:
        sde = get_blueprint_row(row['bp_typeid'])
        row['product_typeid'] = sde['product_typeid'] if sde else None
        row['product_name'] = get_item_name(sde['product_typeid']) if sde else f"Unknown ({row['bp_typeid']})"
    return rows


def get_user_blueprint(bp_typeid: int, kind: str) -> Optional[Dict[str, Any]]:
    """One user blueprint entry or None."""
    return get_blueprint_entry(bp_typeid, kind)


def create_user_blueprint(
        bp_typeid: int,
        kind: str,
        me: int = 0,
        te: int = 0,
        max_runs: int = 1,
        source: Optional[str] = None,
        base_cost: float = 0.0,
        quantity: int = 1,
) -> None:
    """Creates (or updates) a user blueprint entry. Raises ValueError on bad input.

    Note: job cost is not a parameter here - it is an item job property
    (see production_job_costs / db_manager.set_job_cost).
    """
    upsert_blueprint(
        bp_typeid=bp_typeid,
        kind=kind,
        me=me,
        te=te,
        max_runs=max_runs,
        source=source,
        base_cost=base_cost,
        quantity=quantity,
    )


def update_user_blueprint(bp_typeid: int, kind: str, **fields: Any) -> bool:
    """Partial update of a user blueprint entry (allowed fields validated in db_manager)."""
    return update_blueprint_fields(bp_typeid, kind, **fields)


def delete_user_blueprint(bp_typeid: int, kind: str, force: bool = False) -> bool:
    """Deletes a user blueprint. Raises ValueError if referenced by plans/inventions
    (unless force=True)."""
    return delete_blueprint(bp_typeid, kind, force=force)


def blueprint_references(bp_typeid: int, kind: str) -> Dict[str, List[int]]:
    """References of a blueprint: {'plans': [...], 'inventions': [...]}."""
    return find_blueprint_references(bp_typeid, kind)


# ==========================================
# Plans
# ==========================================

def create_plan(
        label: str,
        product_typeid: int,
        run_count: int,
        blueprint_bp_typeid: int,
        blueprint_kind: str,
        activity: str,
) -> int:
    """Creates a production plan; returns its id."""
    return create_production_plan(
        label=label,
        product_typeid=product_typeid,
        run_count=run_count,
        blueprint_bp_typeid=blueprint_bp_typeid,
        blueprint_kind=blueprint_kind,
        activity=activity,
    )


def create_t2_plan_with_invention(
        label: str,
        t2_product_typeid: int,
        t2_bp_typeid: int,
        run_count: int,
        invention_params: Dict[str, Any],
        activate: bool = True,
) -> int:
    """Convenience: creates a T2 manufacturing plan together with its
    invention block (plan_invention) in one call. Returns the plan id."""
    plan_id = create_production_plan(
        label=label,
        product_typeid=t2_product_typeid,
        run_count=run_count,
        blueprint_bp_typeid=t2_bp_typeid,
        blueprint_kind="bpc",
        activity="manufacturing",
    )
    save_plan_invention(plan_id, invention_params)
    if activate:
        set_plan_active(plan_id, True)
    return plan_id


def get_plan(plan_id: int) -> Optional[Dict[str, Any]]:
    return get_production_plan(plan_id)


def get_plan_with_invention(plan_id: int) -> Optional[Dict[str, Any]]:
    """Plan row + invention block (if any) in one dict."""
    plan = get_production_plan(plan_id)
    if not plan:
        return None
    plan['invention'] = get_plan_invention(plan_id)
    return plan


def list_all_plans() -> List[Dict[str, Any]]:
    return list_plans()


def list_pool_plans() -> List[Dict[str, Any]]:
    """Plans included in the production pool (is_active=1)."""
    return get_pool_plans()


def set_plan_in_pool(plan_id: int, active: bool) -> None:
    """Toggles pool membership (is_active)."""
    set_plan_active(plan_id, active)


def delete_plan(plan_id: int) -> bool:
    """Deletes a plan (strategy and invention cascade)."""
    return delete_production_plan(plan_id)