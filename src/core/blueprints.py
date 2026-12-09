"""
blueprints.py — Step 7: user blueprints & plans manager.

A thin service layer over db_manager for the GUI (Step 8+) and the
Blueprints screen:

- User blueprints (table `blueprint`, kind bpo/bpc/reaction):
  list / get / create / update / delete (delete checks references in
  production plans and inventions);
- Plans (production_plan): create (manufacturing/reaction), with an
  optional invention block (plan_invention) for T2 products;
- Pool membership: set_plan_active / get_pool_plans (is_active = "plan
  is in the production pool", many plans may be active).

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
        raise ValueError(f"Недопустимый kind: {kind}. Ожидается одно из {VALID_BLUEPRINT_KINDS}")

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
        job_cost_per_run: float = 0.0,
        quantity: int = 1,
) -> None:
    """Creates (or updates) a user blueprint entry. Raises ValueError on bad input."""
    upsert_blueprint(
        bp_typeid=bp_typeid,
        kind=kind,
        me=me,
        te=te,
        max_runs=max_runs,
        source=source,
        base_cost=base_cost,
        job_cost_per_run=job_cost_per_run,
        quantity=quantity,
    )


def update_user_blueprint(bp_typeid: int, kind: str, **fields: Any) -> bool:
    """
    Partial update of a user blueprint entry.
    Allowed fields are validated in db_manager.update_blueprint_fields.
    """
    return update_blueprint_fields(bp_typeid, kind, **fields)


def delete_user_blueprint(bp_typeid: int, kind: str, force: bool = False) -> bool:
    """
    Deletes a user blueprint. Raises ValueError if the blueprint is
    referenced by plans/inventions (unless force=True).
    """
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
        blueprint_bp_typeid: int,
        blueprint_kind: str,
        activity: str,
        total_product_qty: int,
) -> int:
    """Creates a production plan; returns its id."""
    return create_production_plan(
        label=label,
        product_typeid=product_typeid,
        blueprint_bp_typeid=blueprint_bp_typeid,
        blueprint_kind=blueprint_kind,
        activity=activity,
        total_product_qty=total_product_qty,
    )


def create_t2_plan_with_invention(
        label: str,
        t2_product_typeid: int,
        t2_bp_typeid: int,
        total_product_qty: int,
        invention_params: Dict[str, Any],
        activate: bool = True,
) -> int:
    """
    Convenience: creates a T2 manufacturing plan together with its
    invention block (plan_invention) in one call.
    invention_params keys: t1_bp_typeid, t1_bpc_runs,
        t1_invention_job_cost_per_run, t2_manufacturing_job_cost_per_run,
        datacore_a_typeid, datacore_a_qty, datacore_b_typeid, datacore_b_qty,
        decryptor_typeid (optional), t2_bp_typeid, t2_product_typeid.
    Returns the new plan id.
    """
    plan_id = create_production_plan(
        label=label,
        product_typeid=t2_product_typeid,
        blueprint_bp_typeid=t2_bp_typeid,
        blueprint_kind="bpc",
        activity="manufacturing",
        total_product_qty=total_product_qty,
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