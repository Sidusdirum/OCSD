"""
global_netting.py — Global-netting engine (фаза 7, шаг 1).

Глобальный неттинг активного пула производства: потребность по каждому
компоненту пулится между планами, решение закуп/производство — Вариант 1
(уважаем стратегию): компонент производится, если есть запись И ≥1 план его
производит; пулится потребность производящих планов, план, купивший
компонент, остаётся закупом. Каскад сырья — от ёмкости производства
(capacity), не от потребности. Излишек = capacity − потребность (склад,
шаг 2 — stateless-отчёт остатков).

Источник данных — per-plan деревья (build_scenario_tree): они уже несут
стратегию, гард записей, deep-реакции, ME и ёмкость. Деревья строятся на
каждый активный план, потребность накапливается по планам (by_plan), затем
неттинг идёт сверху вниз по уровням (BFS): производимые компоненты получают
общую (пульную) ёмкость, сырьё каскадируется от ёмкости родителя.

Пер-план отчёты (aggregate) не трогаются — это отдельный глобальный вид.
"""
import logging
import math
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple

from src.db.db_manager import (
    get_pool_plans,
    get_plan_strategy,
    get_plan_invention,
    get_run_price,
    get_item_name,
    get_app_settings,
    find_record_for_item,
    resolve_structure_me_bonus,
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
    demand: int              # пульная потребность (прямая + каскад)
    capacity: int            # C = jobs * cap_per_job
    surplus: int             # capacity - demand (склад, шаг 2)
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
class GlobalNettingReport:
    produce_list: List[ProduceItem] = field(default_factory=list)
    buy_list: List[BuyItem] = field(default_factory=list)
    surpluses: Dict[int, int] = field(default_factory=dict)  # tid -> излишек
    levels: Dict[int, int] = field(default_factory=dict)
    plan_ids: List[int] = field(default_factory=list)
    total_surplus_value_isks: float = 0.0  # склад: sold-стоимость излишков


def compute_global_netting(
        region_id: int = DEFAULT_REGION_ID,
) -> GlobalNettingReport:
    """
    Глобальный неттинг всего активного пула (is_active=1).

    Возвращает GlobalNettingReport: список производства (с ёмкостью и
    излишками), список закупок (с ценами), излишки по компонентам, уровни.
    """
    plans = get_pool_plans()

    # --- накопители по планам ---
    by_plan: Dict[int, Dict[int, int]] = {}     # tid -> {plan_id: qty}
    produce_dec: Dict[Tuple[int, int], bool] = {}  # (plan_id, tid) -> produce
    levels: Dict[int, int] = {}                 # tid -> мин. уровень (BFS)
    cap_per_job: Dict[int, int] = {}            # tid -> ёмкость за джоб
    max_runs_map: Dict[int, int] = {}           # tid -> max_runs (mfg)
    is_reaction: Dict[int, bool] = {}
    bom_children: Dict[int, List[Tuple[int, float]]] = {}  # produced: (child, ratio)
    plan_ids: List[int] = []
    invention_inputs: Dict[int, int] = {}       # datacore/decryptor -> qty

    for plan in plans:
        vol = resolve_plan_volume(plan, region_id)
        inv = get_plan_invention(plan['id'])
        if vol is None or vol.total_items < 1:
            log.warning("netting: plan #%s zero/uncomputable volume - skipped",
                        plan['id'])
            continue

        strategy = get_plan_strategy(plan['id']) or None
        bonus = resolve_structure_me_bonus(plan.get('structure_me_bonus_key'))
        tree = build_scenario_tree(
            bp_typeid=plan['blueprint_bp_typeid'],
            total_product_qty=max(1, int(vol.total_items)),
            me=vol.me,
            bpc_max_runs=vol.runs_per_copy,
            strategy_map=strategy,
            region_id=region_id,
            jobs_root_override=vol.jobs_root,
            structure_me_bonus=bonus,
        )
        pid = plan['id']
        plan_ids.append(pid)

        def walk(nodes: List[Dict[str, Any]], depth: int) -> None:
            for n in nodes:
                t = n.get("typeid")
                if t is None:
                    continue
                levels[t] = min(levels.get(t, 10 ** 9), depth)
                # Прямые материалы корня (уровень 1) — per-plan потребность
                # для сплита закуп/производство (Вариант 1). Глубже сырьё не
                # берём из дерева (иначе двойной счёт с каскадом): его
                # потребность приходит каскадом от ёмкости родителя.
                if depth == 1:
                    qty = n.get("qty") or 0
                    by_plan.setdefault(t, {})
                    by_plan[t][pid] = by_plan[t].get(pid, 0) + qty
                    produce_dec[(pid, t)] = bool(n.get("produce"))

                # Производственные параметры (ёмкость за джоб, max_runs,
                # реакция) — только с ПРОИЗВОДИМЫХ узлов: лист (закуп в этом
                # плане) имеет дефолтные pq=1/max_runs=1 и не должен
                # перезаписывать реальные параметры компонента, производимого
                # в другом плане (иначе ёмкость схлопывается в 1).
                if n.get("produce"):
                    pq = n.get("product_quantity") or 1
                    mr = n.get("max_runs") or 1
                    is_rxn = (n.get("activity") == "reaction")
                    is_reaction[t] = is_rxn
                    # ёмкость за джоб: manufacturing = max_runs*pq;
                    # реакция (max_runs=1) = r_pq
                    cap_per_job[t] = mr * pq
                    max_runs_map[t] = mr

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

    # --- агрегация прямой потребности: производящие vs покупающие ---
    direct_produce: Dict[int, int] = {}
    direct_buy: Dict[int, int] = {}
    for t, pmap in by_plan.items():
        for pid, qty in pmap.items():
            if produce_dec.get((pid, t)):
                direct_produce[t] = direct_produce.get(t, 0) + qty
            else:
                direct_buy[t] = direct_buy.get(t, 0) + qty

    def produced(tid: int) -> bool:
        """Вариант 1: производство требует записи И ≥1 плана (или каскад-
        дефолт при наличии записи). Все прямые планы покупают -> закуп."""
        if find_record_for_item(tid) is None:
            return False
        if tid in direct_buy and direct_produce.get(tid, 0) == 0:
            return False
        return True

    # --- неттинг сверху вниз по уровням (каскад от capacity) ---
    cascade: Dict[int, float] = {}     # tid -> каскадная потребность (float)
    produce_items: Dict[int, ProduceItem] = {}
    buy_qty: Dict[int, int] = {}
    surpluses: Dict[int, int] = {}

    max_level = max(levels.values()) if levels else 0
    for level in range(1, max_level + 1):   # уровень 0 = продукт плана (output)
        comps = [t for t, lv in levels.items() if lv == level]
        for t in comps:
            cap = cap_per_job.get(t, 1) or 1
            if produced(t):
                casc = math.ceil(cascade.get(t, 0.0))
                total_demand = direct_produce.get(t, 0) + casc
                if total_demand > 0:
                    jobs = max(1, math.ceil(total_demand / cap))
                    capacity = jobs * cap
                    surplus = capacity - total_demand
                    surpluses[t] = surplus
                    mr = max_runs_map.get(t, 1) or 1
                    runs = jobs if is_reaction.get(t) else jobs * mr
                    # каскад сырья от ёмкости родителя
                    for (child, ratio) in bom_children.get(t, []):
                        cascade[child] = cascade.get(child, 0.0) \
                            + capacity * ratio
                    produce_items[t] = ProduceItem(
                        typeid=t, name=get_item_name(t), level=level,
                        activity=("reaction" if is_reaction.get(t)
                                  else "manufacturing"),
                        demand=total_demand, capacity=capacity,
                        surplus=surplus, jobs=jobs, runs=runs,
                        run_cost_isks=0.0, material_cost_isks=0.0,
                        total_isks=0.0,
                    )
                # Вариант 1: потребность покупающих планов — всё ещё закуп
                if direct_buy.get(t, 0) > 0:
                    buy_qty[t] = buy_qty.get(t, 0) + direct_buy[t]
            else:
                b = direct_buy.get(t, 0) + math.ceil(cascade.get(t, 0.0))
                if b > 0:
                    buy_qty[t] = buy_qty.get(t, 0) + b

    # --- инвент-входы в закуп ---
    for tid, qty in invention_inputs.items():
        if qty > 0:
            buy_qty[tid] = buy_qty.get(tid, 0) + qty

    # --- экономика: цены ---
    all_ids = set(list(produce_items.keys()) + list(buy_qty.keys()))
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
        # стоимость излишка: излишек * sell-цена * (1 - налоги)
        if item.surplus > 0:
            item.surplus_value_isks = (
                item.surplus * sell_price_of(tid) * net_sell_factor)
            total_surplus_value += item.surplus_value_isks

    # --- сортировка: уровень, затем имя ---
    produce_list = sorted(
        produce_items.values(),
        key=lambda p: (p.level, p.name.lower(), p.typeid))
    buy_list = sorted(buy_list, key=lambda b: (b.level, b.name.lower(),
                                               b.typeid))

    report = GlobalNettingReport(
        produce_list=produce_list,
        buy_list=buy_list,
        surpluses=surpluses,
        levels=levels,
        plan_ids=plan_ids,
        total_surplus_value_isks=total_surplus_value,
    )
    log.info(
        "global netting: plans=%s produce=%s buy=%s surpluses=%s "
        "surplus_value=%.2f",
        len(plan_ids), len(produce_list), len(buy_list), len(surpluses),
        total_surplus_value,
    )
    return report