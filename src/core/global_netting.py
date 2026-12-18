"""
global_netting.py — Global-netting engine (фаза 8, deep-chain MRP).

Глобальный неттинг активного пула производства — чистый MRP: produced(X) =
есть план на X (выпуск > 0), запись не гард (его гарантирует редактор).
Выпуск планов — scheduled receipts: покрывают потребность компонентов,
непокрытый хвост закупается (вариант а), излишек выпуска — на продажу
(plan_surpluses, склад: sell − налоги).

Deep-chain (18.12.2026): неттинг-цикл покрывает ВСЕ предметы с выпусками
(receipts), а не только by_plan (прямые материалы уровня 1). План-продукт,
которого нет прямым компонентом ни одного плана (глубокая цепь: например,
продукт реакции под закупленным компонентом), имеет потребность 0 — весь
его выпуск конечный продукт на продажу (правило: производимый без
потребителей = конечный продукт; выпадает из расчёта, не хардкод).

Сырьё производимого предмета — из его СОБСТВЕННОГО плана (by_plan его
дерева, уровень 1), без каскада из дерева родителя (иначе двойной счёт).
Рекурсия каскада — только в производимые предметы (Вариант А): закупленная
позиция конечна, её сырьё не нужно. Глубокие уровни покрыты механизмом
собственных планов: каждый производимый компонент — корень собственного
плана, его сырьё накапливается как by_plan своего плана.

Пер-план отчёты (aggregate) не трогаются — это отдельный глобальный вид.
"""
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Any, Tuple

from src.db.db_manager import (
    get_pool_plans,
    get_plan_invention,
    get_run_price,
    get_item_name,
    get_app_settings,
    resolve_structure_me_bonus,
    ACTIVITY_REACTION,
)
from src.db.market import DEFAULT_REGION_ID, get_prices_bulk
from src.core.tree_builder import build_scenario_tree
from src.core.aggregate import resolve_plan_volume

log = logging.getLogger("ocsd.core.global_netting")


@dataclass
class ProduceItem:
    """Компонент, который пул производит (своя ёмкость + излишек)."""
    typeid: int
    name: str
    level: int
    activity: str
    demand: int              # пульная потребность (by_plan)
    capacity: int            # выпуск планов (scheduled receipts)
    surplus: int             # выпуск − покрытая потребность (на продажу)
    jobs: int
    runs: int                # фактически выполненные раны
    run_cost_isks: float     # цена производства (run_price * runs)
    material_cost_isks: float  # цена материалов (сырьё по рыночной цене)
    total_isks: float
    surplus_value_isks: float = 0.0  # стоимость излишка (sell − налоги)


@dataclass
class BuyItem:
    """Предмет, который пул закупает на рынке."""
    typeid: int
    name: str
    level: int
    qty: int
    unit_price: float
    total_isks: float


@dataclass
class PlanSurplus:
    """План-излишек (MRP, Фаза A): выпуск плана (scheduled receipt) сверх
    потребности компонентов — на продажу. Стоимость — sell − налоги."""
    typeid: int
    name: str
    receipt: int              # выпуск плана (scheduled receipt)
    covered: int              # покрытая потребность компонентов (внутр.)
    surplus: int              # излишек на продажу (receipt - covered)
    surplus_value_isks: float


@dataclass
class GlobalNettingReport:
    produce_list: List[ProduceItem] = field(default_factory=list)
    buy_list: List[BuyItem] = field(default_factory=list)
    levels: Dict[int, int] = field(default_factory=dict)
    plan_ids: List[int] = field(default_factory=list)
    total_surplus_value_isks: float = 0.0  # склад: sold-стоимость излишков
    # MRP (Фаза A): план-излишки — выпуск планов сверх потребности
    # компонентов, на продажу (tid -> qty). Стоимость — в total_surplus.
    plan_surpluses: Dict[int, int] = field(default_factory=dict)
    plan_surplus_list: List[PlanSurplus] = field(default_factory=list)
    # Волна 2 (неттинг, фаза 9): потребность компонентов по планам
    # (tid -> {plan_id: qty}) — «используется в планах», shared ● и
    # фильтр по плану нового неттинга.
    by_plan: Dict[int, Dict[int, int]] = field(default_factory=dict)


def compute_global_netting(
        region_id: int = DEFAULT_REGION_ID,
) -> GlobalNettingReport:
    """
    Глобальный неттинг всего активного пула (is_active=1).

    Возвращает GlobalNettingReport: список производства (с ёмкостью и
    излишками), список закупок (с ценами), план-излишки (на продажу),
    уровни, по-предметную потребность по планам (by_plan).

    MRP (Фаза A, 17.12.2026; deep-chain, 18.12.2026): выпуск планов —
    scheduled receipts. Выпуск по предмету X покрывает потребность других
    планов в X; непокрытый хвост — закуп (вариант а); излишек выпуска — на
    продажу (plan_surpluses, склад). Неттинг покрывает все предметы с
    выпусками, а не только by_plan: план-продукт без потребителей внутри
    пула (глубокая цепь) — весь выпуск на продажу. Сырьё производимого
    предмета — из его собственного плана; каскад только в производимые
    (Вариант А: закупленная позиция не раскручивается).
    """
    plans = get_pool_plans()

    # --- накопители по планам ---
    by_plan: Dict[int, Dict[int, int]] = {}     # tid -> {plan_id: qty}
    levels: Dict[int, int] = {}                 # tid -> мин. уровень (BFS)
    is_reaction: Dict[int, bool] = {}
    bom_children: Dict[int, List[Tuple[int, float]]] = {}  # produced: (child, ratio)
    plan_ids: List[int] = []
    invention_inputs: Dict[int, int] = {}       # datacore/decryptor -> qty
    # MRP (Фаза A): план-выпуск как scheduled receipts + план-излишки
    receipts: Dict[int, int] = {}               # tid -> выпуск планов (output)
    plan_surpluses: Dict[int, int] = {}         # tid -> план-излишек (на продажу)

    for plan in plans:
        vol = resolve_plan_volume(plan, region_id)
        inv = get_plan_invention(plan['id'])
        if vol is None or vol.total_items < 1:
            log.warning("netting: plan #%s zero/uncomputable volume - skipped",
                        plan['id'])
            continue

        bonus = resolve_structure_me_bonus(plan.get('structure_me_bonus_key'))
        tree = build_scenario_tree(
            bp_typeid=plan['blueprint_bp_typeid'],
            total_product_qty=max(1, int(vol.total_items)),
            me=vol.me,
            bpc_max_runs=vol.runs_per_copy,
            region_id=region_id,
            jobs_root_override=vol.jobs_root,
            structure_me_bonus=bonus,
        )
        pid = plan['id']
        plan_ids.append(pid)
        # Scheduled receipts (MRP, Фаза A): выпуск плана — «производим X».
        receipts[plan['product_typeid']] = \
            receipts.get(plan['product_typeid'], 0) + vol.total_items
        # Реакция-план: продукт реакции — источник activity для неттинга
        # (deep-chain: план-продукт может не быть узлом ни одного дерева).
        if plan.get('activity') == ACTIVITY_REACTION:
            is_reaction[plan['product_typeid']] = True

        def walk(nodes: List[Dict[str, Any]], depth: int) -> None:
            for n in nodes:
                t = n.get("typeid")
                if t is None:
                    continue
                levels[t] = min(levels.get(t, 10 ** 9), depth)
                # Прямые материалы корня (уровень 1) — per-plan потребность
                # (by_plan). Глубже сырьё не берём из дерева (иначе двойной
                # счёт с сырьём собственного плана производимого компонента:
                # его потребность приходит как by_plan его собственного
                # плана; закупленные позиции не раскручиваются — Вариант А).
                if depth == 1:
                    qty = n.get("qty") or 0
                    by_plan.setdefault(t, {})
                    by_plan[t][pid] = by_plan[t].get(pid, 0) + qty

                # Реактивность и BOM-дети — только с ПРОИЗВОДИМЫХ узлов: лист
                # (закуп в этом плане) имеет дефолтные pq=1/max_runs=1 и не
                # должен перезаписывать реальные параметры компонента,
                # производимого в другом плане.
                if n.get("produce"):
                    pq = n.get("product_quantity") or 1
                    is_reaction[t] = (n.get("activity") == "reaction")

                    # BOM-дети с удельным расходом
                    ch_list: List[Tuple[int, float]] = []
                    for ch in n.get("children", []):
                        ct = ch.get("typeid")
                        if ct is None:
                            continue
                        qpr = ch.get("quantity_per_run") or 0
                        ratio = qpr / pq   # расход сырья на единицу продукта
                        ch_list.append((ct, ratio))
                    if ch_list:
                        bom_children[t] = ch_list

                walk(n.get("children", []), depth + 1)

        walk(tree, 1)

        # инвент-входы (датакоры + декриптор) — закупки пула
        if vol.is_invention and inv:
            attempts = vol.invention_attempts
            for tid_key, qty_key in (
                    ('datacore_a_typeid', 'datacore_a_qty'),
                    ('datacore_b_typeid', 'datacore_b_qty')):
                tid = inv.get(tid_key)
                if tid:
                    invention_inputs[tid] = invention_inputs.get(tid, 0) \
                        + int(inv.get(qty_key) or 0) * attempts
            dec = inv.get('decryptor_typeid')
            if dec:
                invention_inputs[dec] = invention_inputs.get(dec, 0) + attempts

    # --- MRP (Фаза B): производство = план; deep-chain (18.12.2026) ---
    # produced(X) = есть план на X (выпуск > 0). Запись НЕ гард в движке —
    # его гарантирует редактор (план без BPC не считается/не сохраняется).
    # Потребность компонентов — из деревьев планов (by_plan, уровень 1);
    # сырьё производимого предмета приходит из его СОБСТВЕННОГО плана
    # (by_plan), а НЕ каскадом из дерева родителя (иначе двойной счёт).
    # Неттинг-цикл покрывает by_plan ∪ receipts: план-продукт, которого нет
    # прямым компонентом ни одного плана (глубокая цепь, напр. продукт
    # реакции под закупленным компонентом), имеет потребность 0 — весь его
    # выпуск конечный продукт на продажу (производимый без потребителей =
    # конечный продукт; правило выпадает из расчёта, не хардкод).
    # Непокрытая потребность (потребность > выпуск) — закуп (вариант а);
    # излишек выпуска (выпуск > потребность) — на продажу (plan_surpluses).
    # Каскад — только в производимые (Вариант А): закупленная позиция не
    # раскручивается, её сырьё не нужно.
    produce_items: Dict[int, ProduceItem] = {}
    buy_qty: Dict[int, int] = {}

    for t in sorted(set(by_plan.keys()) | set(receipts.keys())):
        demand_t = sum(by_plan.get(t, {}).values())
        receipt_t = receipts.get(t, 0)
        if receipt_t > 0:
            # Производимый предмет (есть план): выпуск покрывает потребность.
            covered = min(demand_t, receipt_t)
            surplus_output = receipt_t - covered
            if surplus_output > 0:
                plan_surpluses[t] = plan_surpluses.get(t, 0) + surplus_output
            excess = demand_t - covered
            if excess > 0:
                # Непокрытая потребность — закуп (вариант а).
                buy_qty[t] = buy_qty.get(t, 0) + excess
            produce_items[t] = ProduceItem(
                typeid=t, name=get_item_name(t),
                level=levels.get(t, 1),
                activity=("reaction" if is_reaction.get(t)
                          else "manufacturing"),
                demand=demand_t, capacity=receipt_t,
                surplus=surplus_output, jobs=0, runs=0,
                run_cost_isks=0.0, material_cost_isks=0.0,
                total_isks=0.0,
            )
        elif demand_t > 0:
            # Нет плана — закуп всей потребности.
            buy_qty[t] = buy_qty.get(t, 0) + demand_t

    # --- инвент-входы в закуп ---
    for tid, qty in invention_inputs.items():
        if qty > 0:
            buy_qty[tid] = buy_qty.get(tid, 0) + qty

    # --- экономика: цены ---
    # план-излишки тоже в выборке (их sell-цена нужна для стоимости склада)
    all_ids = set(list(produce_items.keys()) + list(buy_qty.keys())
                  + list(plan_surpluses.keys()))
    prices = get_prices_bulk(list(all_ids), region_id) if all_ids else {}

    def price_of(tid: int) -> float:
        p = prices.get(tid)
        return float(p.get("max_buy_price") or 0.0) if p else 0.0

    def sell_price_of(tid: int) -> float:
        p = prices.get(tid)
        return float(p.get("min_sell_price") or 0.0) if p else 0.0

    # Стоимость излишков (склад, шаг 2): sell-стратегия (min_sell_price) за
    # вычетом налога с продаж и брокерского сбора (те же ставки, что и в
    # profit.py: net = gross * (1 - sales_tax - broker_fee)).
    settings = get_app_settings()
    net_sell_factor = max(
        0.0,
        1.0 - float(settings.get("sales_tax_percent", 0.0) or 0.0) / 100.0
        - float(settings.get("broker_fee_percent", 0.0) or 0.0) / 100.0,
    )

    buy_list: List[BuyItem] = []
    for tid, qty in buy_qty.items():
        up = price_of(tid)
        buy_list.append(BuyItem(
            typeid=tid, name=get_item_name(tid),
            level=levels.get(tid, 99), qty=qty,
            unit_price=up, total_isks=qty * up,
        ))

    total_surplus_value = 0.0
    for tid, item in produce_items.items():
        # цена материалов = сырьё (ratio * capacity) по рыночной цене
        mat_cost = 0.0
        for (child, ratio) in bom_children.get(tid, []):
            mat_cost += (item.capacity * ratio) * price_of(child)
        run_cost = get_run_price(tid, activity=item.activity) * item.runs
        item.run_cost_isks = run_cost
        item.material_cost_isks = mat_cost
        item.total_isks = run_cost + mat_cost
        # Стоимость излишка — для отображения в производстве. В общий склад
        # НЕ добавляется: в Фазе B излишек производства = план-излишек
        # (выпуск − покрытая потребность), склад уже посчитан из
        # plan_surpluses ниже (иначе двойной счёт).
        if item.surplus > 0:
            item.surplus_value_isks = (
                item.surplus * sell_price_of(tid) * net_sell_factor)

    # Стоимость план-излишков (выпуск планов сверх потребности компонентов,
    # на продажу) — та же sell-формула, в общий склад.
    plan_surplus_list: List[PlanSurplus] = []
    for tid, qty in plan_surpluses.items():
        receipt = receipts.get(tid, 0)
        value = qty * sell_price_of(tid) * net_sell_factor
        total_surplus_value += value
        plan_surplus_list.append(PlanSurplus(
            typeid=tid, name=get_item_name(tid),
            receipt=receipt, covered=receipt - qty, surplus=qty,
            surplus_value_isks=value,
        ))
    plan_surplus_list.sort(key=lambda p: (p.name.lower(), p.typeid))

    # --- сортировка: уровень, затем имя ---
    produce_list = sorted(
        produce_items.values(),
        key=lambda p: (p.level, p.name.lower(), p.typeid))
    buy_list = sorted(buy_list, key=lambda b: (b.level, b.name.lower(),
                                               b.typeid))

    report = GlobalNettingReport(
        produce_list=produce_list,
        buy_list=buy_list,
        levels=levels,
        plan_ids=plan_ids,
        total_surplus_value_isks=total_surplus_value,
        plan_surpluses=plan_surpluses,
        plan_surplus_list=plan_surplus_list,
        by_plan=by_plan,
    )
    log.info(
        "global netting: plans=%s produce=%s buy=%s plan_surpluses=%s "
        "surplus_value=%.2f",
        len(plan_ids), len(produce_list), len(buy_list),
        len(plan_surpluses), total_surplus_value,
    )
    return report