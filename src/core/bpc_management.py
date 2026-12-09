"""
bpc_management.py — Шаг 4 рефакторинга.

Содержит два слоя:

1. Нативный API (новая схема): тонкие обёртки над db_manager для работы
   с планами производства (production_plan + blueprint + plan_strategy +
   plan_invention). Используется будущим GUI напрямую.

2. Совместимый слой «сценарий» (ПЕРЕХОДНЫЙ): старые имена и сигнатуры
   (create_scenario, get_scenario_by_id, list_all_scenarios,
   group_scenarios_by_product, set_component_strategy и т.д.) отображаются
   на новую схему, чтобы существующий GUI (scenario_editor, overview,
   new_bpc) работал без переписывания. Слой будет удалён на GUI-шаге,
   когда экраны перейдут на нативный API.

Семантические отличия старой и новой схем (важно):
- user_bpc заменён таблицей blueprint (PK: bp_typeid + kind);
  «id BPC» в совместимом слое = bp_typeid.
- ME/TE/runs/job_cost живут в записи blueprint, а не в сценарии:
  два плана на одном BPC делят его ME/TE (последний записавший побеждает).
- base_cost (цена покупки BPC) хранится на записи blueprint и НЕ редактируется
  в форме сценария — create_scenario сохраняет его без изменений.
- поле status удалено из схемы; совместимый слой всегда возвращает "planned".
"""
import sqlite3
from typing import List, Dict, Any, Optional

from src.db.db_manager import (
    get_blueprint_row,
    get_blueprint_entry,
    get_item_name,
    upsert_blueprint,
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

# Отслеживание статусов удалено из схемы; константа сохранена для импортов.
VALID_STATUSES = ("planned",)


# ==========================================
# 1. Нативный API планов
# ==========================================

def delete_plan(plan_id: int) -> bool:
    """Удаляет план (стратегию и инвент — каскадно)."""
    return delete_production_plan(plan_id)


def set_active_plan_id(plan_id: int) -> None:
    """Делает план активным."""
    set_active_plan(plan_id)


def get_plan_full(plan_id: int) -> Optional[Dict[str, Any]]:
    """
    Полный снимок плана: {plan, blueprint, strategy, invention}.
    Единая точка чтения для GUI-шага и расчётов.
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
# 2. Совместимый слой: сценарии → планы
# ==========================================

def create_scenario(
        bp_typeid: int, label: str, total_product_qty: int, bpc_max_runs: int,
        me: int, te: int = 0, user_bpc_id: Optional[int] = None,
        job_cost_per_run: float = 0.0, is_invention_scenario: bool = False,
) -> int:
    """
    Создаёт план производства (совместимость со старым create_scenario).
    Возвращает id плана.
    """
    bp_row = get_blueprint_row(bp_typeid)
    if not bp_row:
        raise ValueError(f"Чертеж {bp_typeid} не найден в SDE (manufacturing).")

    product_typeid = bp_row['product_typeid']

    # Запись пользовательского BPC в таблице blueprint.
    # base_cost (цена покупки BPC) хранится на записи blueprint и не
    # редактируется в форме сценария — сохраняем существующее значение,
    # чтобы Save не затирал стоимость, введённую в диалоге NewBPCDialog.
    bpc_bp_typeid = user_bpc_id if user_bpc_id else bp_typeid
    existing = get_blueprint_entry(bpc_bp_typeid, "bpc")
    base_cost = existing['base_cost'] if existing else 0.0

    upsert_blueprint(
        bp_typeid=bpc_bp_typeid,
        kind="bpc",
        me=me,
        te=te,
        max_runs=bpc_max_runs,
        base_cost=base_cost,
        job_cost_per_run=job_cost_per_run,
    )

    try:
        return create_production_plan(
            label=label,
            product_typeid=product_typeid,
            blueprint_bp_typeid=bpc_bp_typeid,
            blueprint_kind="bpc",
            activity="manufacturing",
            total_product_qty=total_product_qty,
        )
    except sqlite3.IntegrityError:
        raise ValueError(f"Сценарий с именем '{label}' для этого чертежа уже существует.")


def get_scenario_by_id(scenario_id: int) -> Optional[Dict[str, Any]]:
    """Полные данные «сценария» (плана) в старом формате. None, если не найден."""
    plan = get_production_plan(scenario_id)
    if not plan:
        return None

    bp_entry = get_blueprint_entry(plan['blueprint_bp_typeid'], plan['blueprint_kind']) or {}
    invention = get_plan_invention(scenario_id)

    return {
        'id': plan['id'],
        'label': plan['label'],
        'bp_typeid': plan['blueprint_bp_typeid'],
        'me': bp_entry.get('me', 0),
        'te': bp_entry.get('te', 0),
        'total_product_qty': plan['total_product_qty'],
        'bpc_max_runs': bp_entry.get('max_runs', 1),
        'user_bpc_id': plan['blueprint_bp_typeid'],
        'job_cost_per_run': bp_entry.get('job_cost_per_run', 0.0),
        'is_invention_scenario': invention is not None,
        'is_active': plan['is_active'],
        'status': 'planned',  # статусы удалены из схемы
        'product_typeid': plan['product_typeid'],
        'product_name': get_item_name(plan['product_typeid']),
        'activity': plan['activity'],
    }


def list_all_scenarios() -> List[Dict[str, Any]]:
    """Все планы в старом формате (для overview)."""
    result = []
    for plan in list_plans():
        scen = get_scenario_by_id(plan['id'])
        if scen:
            result.append(scen)
    return result


def group_scenarios_by_product() -> Dict[int, List[Dict[str, Any]]]:
    """Группировка на лету: {product_typeid: [scenarios]}."""
    result: Dict[int, List[Dict[str, Any]]] = {}
    for s in list_all_scenarios():
        pid = s.get('product_typeid')
        if pid is None:
            continue
        result.setdefault(pid, []).append(s)
    return result


def set_active_scenario(scenario_id: int) -> None:
    """
    Делает сценарий активным. Отличие от старого: в новой схеме активен
    один план глобально (не в пределах bp_typeid).
    """
    if not get_production_plan(scenario_id):
        raise ValueError(f"Сценарий #{scenario_id} не найден")
    set_active_plan(scenario_id)


def set_scenario_status(scenario_id: int, status: str) -> None:
    """
    No-op: отслеживание статусов удалено из новой схемы.
    Если статусы понадобятся — вернём колонку и реализуем на GUI-шаге.
    """
    if status not in VALID_STATUSES:
        raise ValueError(f"Неверный статус: {status}. Допустимо: {VALID_STATUSES}")


def set_component_strategy(scenario_id: int, typeid: int, produce_self: bool) -> None:
    """Стратегия плана: производить компонент самому или покупать."""
    set_plan_strategy(scenario_id, typeid, produce_self)


def get_strategy_map_for_scenario(scenario_id: int) -> Dict[int, bool]:
    """{typeid: produce_self} для сценария."""
    return get_plan_strategy(scenario_id)


def collect_all_component_ids(tree: List[Dict[str, Any]]) -> List[int]:
    """Чистая функция: собирает typeid узлов дерева (без root). Не зависит от БД."""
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
# 3. Консольный ввод (без изменений — чистые функции)
# ==========================================

def _input_int(prompt: str, min_val: int, max_val: Optional[int] = None) -> int:
    while True:
        try:
            value = int(input(prompt).strip())
        except ValueError:
            print("❌ Введите целое число.")
            continue
        if value < min_val:
            print(f"❌ Значение должно быть >= {min_val}.")
            continue
        if max_val is not None and value > max_val:
            print(f"❌ Значение должно быть <= {max_val}.")
            continue
        return value


def _input_float(prompt: str, min_val: float = 0.0) -> float:
    while True:
        try:
            value = float(input(prompt).strip())
        except ValueError:
            print("❌ Введите число.")
            continue
        if value < min_val:
            print(f"❌ Значение должно быть >= {min_val}.")
            continue
        return value


# ==========================================
# 4. Интерактивные сценарии (переписываются позже)
# ==========================================

def _choose_or_create_bpc(bp_typeid: int, scenario_label: str):
    raise NotImplementedError(
        "_choose_or_create_bpc() будет переписан на новой таблице blueprint "
        "на GUI-шаге рефакторинга (сейчас BPC создаётся диалогом NewBPCDialog)."
    )


def _create_invention_scenario(bp_typeid: int, t2_product_typeid: int,
                               label: str, total_qty: int):
    raise NotImplementedError(
        "_create_invention_scenario() будет переписан на plan_invention "
        "на GUI-шаге рефакторинга."
    )


def create_new_scenario_interactive(
        bp_typeid: int,
        t2_product_typeid: int,
        is_t2: bool,
        max_production_limit: Optional[int] = None,
):
    raise NotImplementedError(
        "create_new_scenario_interactive() будет переписан на схеме "
        "production_plan на GUI-шаге рефакторинга."
    )