# OCSD_Flow: Архитектура и бизнес-логика

## 1. Цель проекта

Калькулятор производства и торговли в EVE Online.
Текущий этап: десктопное GUI-приложение с полным SDE, ценами Fuzzwork,
планами производства (T1 manufacturing / T2 через инвент / реакции),
поузловым расчётом себестоимости, пул-агрегацией («завод») и отладочной
панелью логирования.

История: проект прошёл рефакторинг модели данных (см. development.md).
Старые таблицы (production_scenarios, user_bpc, scenario_*) заменены на
production_plan + blueprint + plan_strategy + plan_invention. Модель объёма
производства переведена на run_count (число РАНов — атом денег/выхода);
стоимость работ — таблица run_costs (run_price per-activity, за ран). Живая верификация
математики (T1 и T2) проведена декабрь 2026: базовые цепочки подтверждены на
реальных данных; T2-инвент встроен в редактор планов (v0).

Далее закрыты шаги 2–4 roadmap: update_production_plan (полное обновление
плана, а не только создание), остаток PlanEditor (восстановление инвент-блока
при загрузке, пул-переключатель, фиксы стратегии/сброса состояния) и
Overview → PoolReport (рендер пула активных планов). Введён ЕДИНЫЙ ИСТОЧНИК
ИСТИНЫ объёма плана — invention.derive_plan_volume (PlanVolume), общий для
редактора, profit.py и агрегатора; это устранило расхождение чисел
«редактор ↔ овервью».
Далее закрыта краткосрочная задача вне roadmap: глобальные настройки
(страница Settings) — налоги, ME-бонусы структур (4 категории, выбор per-plan
комбобоксом «Structure ME bonus» в редакторе) и бонус навыков Skills &
Implants к инвенту; бонусы подключены к tree_builder (материалы корня,
после ME BPC) и к формуле шанса инвента.

## 2. Структура проекта

    OCSD_Flow/
    ├── main.py                      # Точка входа (PySide6)
    ├── assets/fonts/                # Roboto-Regular.ttf, Roboto-Medium.ttf
    ├── scripts/
    │   ├── setup_sql.py             # Схема БД (новая модель; decryptors захардкожены)
    │   ├── setup_staticdata.py      # Загрузка SDE (JSONL → нормализованные таблицы)
    │   ├── setup_marketdata.py      # Загрузка цен Fuzzwork
    │   └── setup_icons.py           # Скачивание иконок EVE
    ├── tests/                       # pytest: core-модули (~105 тестов)
    │   ├── test_db_manager.py
    │   ├── test_db_manager_step2.py
    │   ├── test_db_manager_step3.py  # update_production_plan
    │   ├── test_invention.py
    │   ├── test_plan_volume.py       # derive_plan_volume (единый источник)
    │   ├── test_tree_builder.py
    │   ├── test_tree_builder_nodes.py
    │   ├── test_profit.py
    │   ├── test_aggregate.py
    │   ├── test_blueprints.py
    │   ├── test_bpc_management.py
    │   ├── test_job_costs.py
    │   └── test_debug_console.py
    ├── docs/
    │   ├── handoff.md               # Передача контекста между чатами и агентами
    │   ├── skills.md                # Роли, компетенции и правила совместной работы
    │   ├── ocsd.md                  # Этот файл (архитектура)
    │   ├── development.md           # Процесс разработки, фазы, Known Issues
    │   ├── 5_Run_model.md           # Дизайн-док фазы Run-model (завершена)
    │   ├── 6_Data_reform.md         # Док фазы Data-reform (следующая)
    │   └── 7_Global_tree.md         # Док фазы Global-tree
    ├── src/
    │   ├── core/
    │   │   ├── tree_builder.py      # Per-node дерево производства (+ цены узлов)
    │   │   ├── invention.py         # Инвент: чистые функции + БД-обёртка;
    │   │   │                        #   derive_plan_volume — единый источник объёма
    │   │   ├── profit.py            # Экономика плана (material/bpc/jobs/revenue)
    │   │   ├── aggregate.py         # Пул активных планов → PoolReport (invention-aware)
    │   │   ├── blueprints.py        # Менеджер пользовательских чертежей и планов
    │   │   └── bpc_management.py    # TRANSITIONAL: совместимый слой «сценарии»
    │   │                            #   (удаляется после перехода GUI на новый API)
    │   ├── db/
    │   │   ├── db_manager.py        # Все запросы; commit в get_connection
    │   │   └── market.py            # Цены и регионы
    │   └── gui/
    │       ├── main_window.py       # Окно, сайдбар, отладочная панель
    │       ├── debug_console.py     # Лог-панель (logging handler для Qt)
    │       ├── theme.py / style_loader.py / window_chrome.py / styles/
    │       ├── models/tree_model.py # QTreeView модель (5 колонок с ценами)
    │       ├── dialogs/new_bpc.py   # Создание BPC
    │       └── pages/
    │           ├── overview.py      # Пул-отчёт (PoolReport) + список планов
    │           ├── scenario_editor.py # Редактор планов (per-plan UI, T1+T2)
    │           └── settings_page.py # Глобальные настройки (налоги, бонусы)
    └── data/
        ├── sql/Blueprints.sqlite    # База данных
        ├── static/                  # SDE JSONL
        └── icons/

## 3. Модель данных

### 3.1. Справочники и SDE

- item_categories (category_id, name), item_groups (group_id, category_id,
  name), items (typeid, name_en, name_ru, group_id). Иерархия
  items → group → category наполнена из SDE и проверена (48 категорий /
  1611 групп / все items привязаны к группам) — может использоваться для
  классификации предметов (например, группы «Advanced components»).
- regions, solar_systems.
- blueprints (blueprint_typeid, max_production_limit).
- blueprint_activities — время по активности (activity TEXT:
  manufacturing / copying / invention / reaction), has_me (=1 только для
  manufacturing).
- blueprint_materials, blueprint_products (с probability для invention).

Ключевые связи:
- T2 продукт → T2 чертёж: blueprint_products WHERE activity='manufacturing'
  AND product_typeid=?
- T2 продукт → T1 чертёж (инвент): get_invention_info_for_t2_product
  (обратный поиск по activity='invention')
- Реакция, производящая материал: blueprint_products WHERE activity='reaction'
  AND product_typeid IN (...) + join материалов
  (db_manager.get_reaction_products_for_materials).

### 3.2. Пользовательские чертежи — таблица blueprint

PK (bp_typeid, kind), kind ∈ {bpo, bpc, reaction}:

| Колонка          | Смысл                                              |
|------------------|-----------------------------------------------------|
| me, te           | эффективность копии                                |
| max_runs         | ранов, исполняемых за ОДИН полный запуск (job)      |
| source           | источник (copy/market/...)                         |
| base_cost        | цена покупки/создания копии                        |
| quantity         | число копий (будущие параллельные линии; сейчас     |
|                  | влияет только на bpc_shortage)                     |

ВАЖНО: стоимость работы здесь НЕ хранится — это свойство предмета (работы),
см. run_costs (3.4).

Удаление защищено проверкой ссылок (find_blueprint_references: планы +
инвенты; обход — force=True).

Имя BPC не хранится и формируется из данных чертежа:
"BPC <название предмета> (Runs: N, ME: M, TE: T)".

### 3.3. Планы производства

- production_plan: label UNIQUE, product_typeid, **run_count** (первичный
  объём: число РАНов — атом денег/выхода; запуски производны), blueprint_bp_typeid +
  blueprint_kind, activity ∈ {manufacturing, reaction},
  is_active = «план в пуле» (активных может быть много),
  structure_me_bonus_key ∈ {none, t1_ships, upwell, t2_ships, drones_ammo}
  (свойство плана; проценты резолвятся из app_settings при расчёте —
  будущая автоматизация выбора категории подставит тот же ключ).
- total_product_qty из схемы УДАЛЁН: объём вычисляется потребителями как
  run_count × product_quantity (T1; единый источник — derive_plan_volume,
  см. 4.7.2).
- ВНИМАНИЕ (T2-планы): run_count означает инвент-ПОПЫТКИ (раны) T1 BPC —
  источника инвента; attempts = run_count (см. 4.7.1).
- plan_strategy: {plan_id, typeid, produce_self} — стратегия закупок/производства.
- plan_invention (1:1 с планом, только T2): t1_bp_typeid, t1_bpc_runs,
  t1_invention_run_price, t2_manufacturing_run_price,
  datacore_a/b (typeid+qty), decryptor_typeid, t2_bp_typeid, t2_product_typeid.
  ВНИМАНИЕ: конкретный id пользовательского T1 BPC (user_bpcs.id) в схеме НЕ
  хранится — при загрузке T2-плана T1 BPC подбирается по runs-per-copy (иначе
  берётся первый доступный). Полное решение — колонка t1_bpc_id (отложено).
- invention_skills: t1_bp_typeid → skill_bonus (заполняется вручную).
- app_settings: одна строка — sales_tax_percent (2.5), broker_fee_percent (3.0),
  structure_me_bonus_t1/upwell/t2/drones (ME-бонусы структур, %),
  skills_implants_invention_bonus (%). Всё глобально, не per-plan;
  редактируется на странице Settings (UI).
- decryptors: 8 декрипторов (захардкожены в setup_sql.py; эталонные данные
  перепроверены пользователем после инцидента рассинхрона — см. development.md
  Known Issues 11). Будущее: импорт из SDE вместо хардкода.

### 3.4. Стоимость работ — таблица run_costs

    CREATE TABLE run_costs (
        typeid INTEGER NOT NULL,
        activity TEXT NOT NULL DEFAULT 'manufacturing'
                 CHECK (activity IN ('manufacturing','invention','reaction')),
        location_key TEXT NOT NULL DEFAULT 'default',
        run_price REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (typeid, activity, location_key)
    );

Семантика (run-model, вариант C — «SCC-ready»):
- цена привязана к ПРЕДМЕТУ (рецепту) и АКТИВНОСТИ (manufacturing /
  invention / reaction), а не к копии чертежа и не к плану; удаление плана
  не теряет цену; два плана одного продукта не расходятся;
- location_key заложен под будущие SCC/facility tax (разные цены для разных
  систем/регионов); сегодня UI работает только с 'default';
- доступ: db_manager.get_run_price / set_run_price / list_run_prices (параметр
  activity, дефолт 'manufacturing').

Терминология цены рана (важно, run-model):
- **run_price = цена ОДНОГО Рана активности** (линейная денежная ставка).
  Деньги линейны по ранам: cost = run_count × run_price; запуск (job) на
  деньги НЕ влияет;
- раньше (до run-model) хранилась «цена полного запуска (job cost)», а «цена
  рана» была производной — теперь наоборот: run_price хранится, запуск
  производен.

### 3.5. Цены рынка

price_snapshots — одна строка на (typeid, region_id):
max_buy_price, min_sell_price, buy_percentile, sell_percentile,
buy_volume, sell_volume, buy_order_count, sell_order_count.

Семантика цен:
- max_buy_price — максимум ордеров на ЗАКУПКУ: ставишь свой ордер → платишь
  до этой цены (закупочная цена в default-режиме);
- min_sell_price — минимум ордеров на ПРОДАЖУ: instant buy / продажа
  немедленно (выручка продукта в default-режиме).

## 4. Ключевые формулы и правила (актуальная редакция)

### 4.1. Термины модели объёма

| Термин               | Что это                                     | Где живёт                    |
|----------------------|----------------------------------------------|------------------------------|
| Runs per copy        | ранов за один полный запуск BPC (max_runs)  | blueprint.max_runs           |
| Run count            | число РАНов (атом денег/выхода)             | production_plan.run_count    |
| Run price            | цена ОДНОГО рана активности (линейная)      | run_costs (per activity)     |
| Items produced       | run_count × product_quantity                | вычисляется (derive_plan_volume) |
| Jobs (запуски)       | ceil(run_count / runs_per_job) — производная| вычисляется                  |

Принцип (run-model): ран = атом денег/выхода; запуски производны
(jobs = ceil(run_count / runs_per_job), runs_per_job дефолтно = max_runs —
UI-поле убрано, backend инертен).

### 4.2. Дерево производства (per-node модель, tree_builder.py)

Дерево — список материалов корневого чертежа; корень-продукт НЕ узел.
Каждый производимый узел берёт свои me/max_runs из записи blueprint
(kind='bpc') или дефолты (0 / 1); product_quantity и has_me — из SDE.

    root jobs: jobs_root = ceil(run_count / runs_per_job)  (derive_plan_volume;
               runs_per_job дефолтно = runs_per_copy = max_runs)

    per_JOB ребёнка = ceil(base × (1 − parent.me/100) × parent.max_runs)  # has_me=1
    per_JOB ребёнка = ceil(base × parent.max_runs)                         # has_me=0

    Structure ME bonus (выбор плана, %): применяется ПОСЛЕ ME BPC и только
    к материалам КОРНЕВОГО продукта: per_job × (1 − bonus/100);
    EVE-исключение base==1 покрывает и бонус (ожидает живой верификации).
    ME для компонентов/реакций — отдельная следующая история.

    EVE exception: если base == 1 (количество материала за ран равно 1),
    ME НЕ применяется: per_job = parent.max_runs. Проверено на Mobile
    Tractor Unit (ME 10): Wetware Mainframe и Small Tractor Beam I остаются
    в полном количестве, компоненты с base >= 2 сокращаются по формуле.

    qty ребёнка     = per_job × jobs_parent

    jobs узла = ceil(qty / (node.max_runs × node.pq))
    actual_runs = jobs × max_runs

ME и runs в per_job — параметры РОДИТЕЛЯ (определяют расход материала);
для джобов самого узла — его собственные параметры.
Legacy apply_scenario EVE-исключения ME не содержит (transitional-слой).

### 4.3. Реакции

Материал без manufacturing-BP, но с reaction-рецептом → узел
activity='reaction' (has_me=0), дети — сырьё рецепта (leaves, без глубокой
рекурсии). Сырьё масштабируется на фактический выход:

    raw_per_unit = recipe_raw_base / reaction_pq
    raw_need     = raw_per_unit × qty
    raw_per_job  = ceil(raw_need / jobs)   # округление вверх — физично

Реакция как корень плана (activity='reaction'): схема позволяет, но расчёт
фактически BROKEN (build_scenario_tree возвращает пустое дерево) — требует
починки перед GUI-шагом. Стратегия развития реакций (пер-айтем vs пулинг в
агрегации) зафиксирована в 7_Global_tree.md §4.

### 4.4. Стратегия компонентов

plan_strategy: {typeid: produce_self}. В GUI — раскрытие/сворачивание ветки
(раскрыта = производим, свёрнута = покупаем). До сохранения живёт в памяти
(local_strategy). Состояние свёрнутости переживает перестроения дерева и
восстанавливается по стратегии для ВСЕХ корней (в т.ч. top-level).

### 4.5. Цены в узлах дерева (display-колонки)

Колонки показывают цены ЗА ОДНУ ЕДИНИЦУ компонента (не за всё количество):

    buy_price     = max_buy_price                 # закупка ордером, за штуку
    sell_price    = min_sell_price                # выручка продажи, за штуку
    produce_price = unit_cost                     # себестоимость сырья, за штуку

    unit_cost(leaf)               = max_buy_price
    unit_cost(produced, children) = Σ(unit_cost(child) × child.qty_per_run) / pq

produce_price считается рекурсивно, нормализуется на pq, ME не учитывается
(display-значение; точная себестоимость — в сводке «Материалы»).
Нет цены в снапшоте → колонка пустая (не ноль). Это display-only: экономика
(profit.py) считает суммы по своим данным и от этих колонок не зависит.

### 4.6. Режимы цен (profit.py, _price_used)

- default — закупки по max_buy_price (side="sell"), выручка продукта
  по min_sell_price;
- best — оптимум: закупки instant-buy по min_sell_price;
- realistic — перцентили.

### 4.7. Инвент (invention.py) — параметр плана, не узел дерева

Шанс (мультипликативная формула — верифицирована на живых данных):

    chance = clamp(base_chance × (1 + skills_bonus) × decryptor_multiplier, 0, 1)
    base_chance = blueprint_products.probability (invention-строка T1 BPC)
    skills_bonus = app_settings.skills_implants_invention_bonus / 100
      (глобальный бонус Skills & Implants; пер-чертёжная таблица
      invention_skills — будущая детализация, сейчас НЕ читается,
      чтобы не было двойного счёта)
    Живая сверка: 0.34 × (1 + 0.433) × 1.5 (Parity) = 73.1% —
    совпадает с экраном «SUCCESS PROBABILITY PER RUN» в игре.

Стоимость:

    attempt_cost  = t1_invention_run_price
                    + (Σ(dc_price × dc_qty) + decryptor_price) × (1 + broker_fee)
                    # брокерский сбор — на рыночную часть (датакоры + декриптор);
                    # invention run cost — инсталляция, не рынок, без налога
    expected_cost = attempt_cost / chance                    # за одну T2 BPC
    attempts      = run_count                                # invention run = 1 попытка
    cost_bpc      = expected_cost × attempts                 # все попытки, сгоревшие тоже

Характеристики T2 BPC: runs = base_runs + dec_runs_mod, ME = 2 + me_mod,
TE = 4 + te_mod (базовые 2/4 — уточнить при отладке).
Chance ≤ 0 → ValueError; в отчёте плана это invention_error, расчёт не падает.

#### 4.7.1. Модель объёма T2 в редакторе (v0)

Для T2-продуктов редактор работает по другой модели объёма (см. также
development.md):

- единственное поле выбора BPC — это T1 BPC (источник инвента);
- «Invention runs» = число инвент-попыток (ранов); каждый ран = 1 попытка
  (run-модель: ран = атом денег/выхода);
- попытки: attempts = run_count;
- результат инвента: t2_bpcs = floor(attempts × chance) — консервативно
  («лучше увидеть меньшую маржу, чем большую»); остаток ёмкости T1 BPC
  отбрасывается (осознанно);
- весь объём производства (дерево, материалы, выручка) считается на ВСЕ
  полученные T2 BPC: total_items = t2_bpcs × virtual_runs × pq;
  jobs_root = t2_bpcs;
- виртуальный T2 BPC (runs/me/te из результата инвента с
  decryptor-модификаторами) — единственный источник параметров
  производственного дерева;
- BPC cost = expected_cost × attempts — платятся ВСЕ попытки, включая
  сгоревшие;
- поля формы: «T2 run price» (run_price T2-предмета) и «Invention run price»
  (run_price инвент-операции; дефолт из run_costs T1-предмета; хранится в
  plan_invention.t1_invention_run_price и входит в attempt_cost).

Инвент-инпуты (датакоры + decryptor) отображаются в дереве как display-only
узлы («<item> (invention input)», qty = на попытку × все попытки); в расчёт
profit они НЕ входят — уже включены в BPC cost через attempt_cost.
Разбивка attempt_cost (шаг 9) выведена полями в VirtualT2BPC / ProfitReport
(invention run / датакоры / декриптор / broker); полная строка «Invention job
costs» в саммари — опционально / Global-tree.

Загрузка сохранённого T2-плана восстанавливает инвент-блок из plan_invention
(T1 BPC по runs-per-copy, Decryptor, Invention/T2 run price) — см. 6.

#### 4.7.2. Единый источник объёма — derive_plan_volume (PlanVolume)

Чтобы редактор, profit.py и агрегатор не расходились в числах, весь объём
плана вычисляется ОДНОЙ чистой функцией invention.derive_plan_volume(...) →
PlanVolume:

    PlanVolume: is_invention, run_count, product_quantity, runs_per_copy, me,
                attempts, t2_bpcs, total_items, jobs_root, virtual, success_chance

    T1 (virtual=None):
        runs_per_job  = runs_per_job or runs_per_copy  # дефолт max_runs
        total_items   = run_count × pq
        jobs_root     = ceil(run_count / runs_per_job)
        attempts      = 0

    T2 (virtual задан):
        attempts      = run_count                      # invention run = 1 попытка
        t2_bpcs       = int(attempts × chance)         # floor, консервативно
        runs_per_copy = virtual.runs;  me = virtual.me
        total_items   = t2_bpcs × runs_per_copy × pq
        jobs_root     = t2_bpcs

Потребители:
- scenario_editor: _plan_volume() (None, если T2 невычислим) → питает
  _invention_numbers / _runs_per_copy / _effective_me / _total_items /
  _calculate_and_show_economy;
- profit.calculate_profit(..., plan_volume=vol): при наличии plan_volume —
  авторитетный объём, переопределяет total_product_qty / eff_bpc_runs /
  eff_is_invention / jobs_root / invention attempts (иначе — legacy-путь);
- aggregate._plan_context: строит PlanVolume для каждого активного плана.

Правило: НИКТО, кроме derive_plan_volume, не выводит объём/попытки/jobs_root
самостоятельно — это гарантирует совпадение редактора и овервью.

### 4.8. Себестоимость, выручка, прибыль

    cost_materials = Σ (purchase qty × unit price) по покупаемым узлам
                     (reaction-узлы НЕ покупаются — покупается их сырьё)
    cost_bpc       = корневой BPC: base_cost × jobs_root
                     + Σ компонентных BPC: base_cost × jobs_node (шаг 10, аддитивно);
                     для T2: expected_cost × attempts (все попытки инвента)
    cost_runs      = run_price(предмет) × run_count           # КОРЕНЬ: линейно по ранам
                   + Σ nodes: run_price(продукт узла) × actual_runs
                   ВАЖНО: деньги ЛИНЕЙНЫ по РАНам (run_count), а не по ёмкости
                   запусков (jobs × max_runs)! run_price = цена ОДНОГО рана (per activity).
    cost_total     = materials + purchase_broker + bpc + runs
                     purchase_broker = cost_materials × broker_fee
                     (брокерский сбор на рыночные закупки)

    revenue_net    = total_items × unit_product × (1 − sales_tax − broker_fee)/100
    profit         = revenue_net − cost_total
    margin         = profit / revenue_net × 100

Модель налогов: sales_tax + broker_fee вычитаются с продажи продукта;
broker_fee ТАКЖЕ берётся с рыночных закупок (материалы; датакоры/декриптор
инвента — внутри attempt_cost). Run costs и BPC base_cost — не рыночные
сделки (контракты/инсталляции), налог не применяется. ProfitReport несёт
разбивку налогов в ISK (broker_fee_purchase_isk / broker_fee_sales_isk /
sales_tax_isk) — GUI не пересчитывает налоги сам.
    bpc_shortage   = max(0, actual_runs_root − quantity × max_runs)

total_items = run_count × product_quantity (T1; вычисляется; для T2 —
t2_bpcs × runs_per_copy × pq, см. 4.7.1). Налоги — из app_settings (глобально).
Перебор неполного запуска остаётся «в никуда» (без трекинга — см.
development.md §4 п.16).

Live-расчёт в редакторе передаёт в calculate_profit авторитетный plan_volume
(из _plan_volume) плюс явные инвент-override (invention_params,
invention_total_attempts); plan_volume имеет приоритет над саморасчётом
profit.py. Загруженный в редактор сохранённый T2-план считается по plan_volume
формы.

### 4.9. Пул (aggregate.py)

aggregate_active_plans() собирает все планы is_active=1 в PoolReport:
суммы profit/revenue/cost (margin выводится из сумм), агрегированные закупки
(qty/total_cost/avg_price), инвенты (attempts/expected_cost/datacores),
реакции (пул-батчи), джобы по активностям, per-plan отчёты. Объём каждого плана вычисляется через
derive_plan_volume (invention-aware: для T2 — полный выпуск инвента, а не 1
изделие). Датакоры и декриптор инвент-планов добавляются в purchases (по
max_buy_price), хотя в cost_materials они не входят — уже внутри BPC cost.

Пулинг реакций (шаг 5): после слияния планов reaction-узлы объединяются
в ОДИН пул-батч на продукт реакции (jobs = ceil(total_demand / pq)). Сырьё
батча неттится и ЗАМЕНЯЕТ per-plan закупки сырья реакций в purchases пула;
cost_total/profit пула корректируются на дельту (экономия сырья поднимает
profit пула выше суммы per-plan отчётов). Run cost реакции
(run_costs по продукту реакции, activity='reaction', за ран) начисляется на
гранулярности батча (по умолчанию 0 — поведение не меняется). Per-plan отчёты не
трогаются (standalone-взгляд). PoolReport.reactions: PoolReaction
(typeid, demand_qty, jobs, raw_materials). Тесты:
tests/test_aggregate_reactions.py.

## 5. Логирование и отладка

- Ядро пишет через logging.getLogger("ocsd.core.<module>"), сообщения —
  English; ядро не знает о GUI.
- debug_console.py: DebugConsole (виджет внизу главного окна, свёрнут,
  фильтр уровня, очистка/копирование) + install_debug_logging (handler на
  корневой логгер) + setup_core_logging() (вызывается до создания окон).
- Каждый расчёт помечен тегом report #N (растущий счётчик) — по нему логи
  одного расчёта коррелируются. Итоговая строка "report #N DONE: ..."
  содержит все ключевые числа для сверки.
- WORKFLOW верификации: создать план в GUI → раскрыть отладочную панель
  (уровень DEBUG) → скопировать лог → сверить арифметику.
- Диагностика GUI обязательна: слоты оборачиваются в try/except и логируют
  ([editor] ...) — Qt глотает исключения иначе.

## 6. GUI: ключевые особенности

- Тёмная тема (Fusion + Dark scheme), сайдбар, QStackedWidget, тёмная
  шапка Windows (DwmSetWindowAttribute). Шапка приложения фиксирована.
- Отладочная панель внизу окна (кнопка «Показать ▲»).
- Правая часть страницы (редактор планов) — единая QScrollArea: содержимое
  прокручивается как одно целое; дерево показывает все строки без своего
  скроллбара (высота фиксируется по числу видимых строк, свёрнутые ветви
  учитываются).
- Редактор планов (единое окно T1/T2):
  - поиск продукта (QCompleter с принудительным complete());
  - автодетект T2: get_invention_info_for_t2_product по выбранному продукту;
    в T2-режиме единственное поле «T1 BPC» перечисляет копии T1-чертежа;
  - выбор/создание BPC (NewBPCDialog); живой пересчёт (QTimer 300 мс);
  - интерактивное дерево (стрелка = стратегия), Save/Delete;
  - T2-блок: Decryptor (combo из таблицы decryptors) + живое превью
    (chance / виртуальный BPC runs/ME/TE / попытки / ожидаемая стоимость);
  - форма: Produce / T1 BPC (или BPC) / Run count («Invention runs» в
    T2) / Run price («T2 run price» в T2) / **Invention run price** (только T2) /
    производные строки («→ attempts → T2 BPCs → items» в T2;
    «→ items will be produced» в T1).
  - пул-переключатель: чекбокс «Include in pool» в строке с именем плана
    (поле имени сужено, ширина строки сохранена); при Save → set_plan_active;
  - загрузка сохранённого T2-плана восстанавливает инвент-блок из
    plan_invention: T1 BPC (подбор по runs-per-copy), Decryptor,
    Invention/T2 run price;
  - смена продукта сбрасывает загруженный план (имя → «New scenario»,
    Delete неактивна, чекбокс снят): Save создаёт НОВЫЙ план, а не
    перезатирает открытый;
  - стратегия компонентов сохраняется и для T1-планов (set_component_strategy);
  - свёрнутость ветвей (включая top-level) восстанавливается по стратегии;
  - комбобокс «Structure ME bonus» (под BPC): свойство плана (ключ в
  production_plan); опции None + 4 категории; проценты резолвятся из
  app_settings при расчёте; бонус применяется к материалам корня после ME BPC.
- Страница Settings (внизу сайдбара): глобальные настройки — налоги
  (sales tax / broker fee), 4 ME-бонуса структур, Skills & Implants
  invention bonus; всё в app_settings, редактируется через UI.
- Дерево: 5 колонок — Item / Quantity / Buy price / Sell price / Produce price
  (цены — за одну единицу, см. 4.5). UI на английском.
- Блок Production economy: левый блок Product/Jobs — отдельно (как был);
  правая часть — ДВЕ колонки «лейблы | числа», обе выровнены вправо.
  Sell price (gross, зелёный акцент, без налогов) + разбивка Broker's fee /
  Sales tax (название в колонке лейблов, сумма — в колонке чисел; зелёный
  ТЁМНЫЙ акцент, 8pt italic); Materials (buy price, красный акцент, без
  налогов) + Broker's fee на закупки (красный тёмный акцент, label+сумма
  в своих колонках); BPC cost (синий); Run costs (оранжевый); PROFIT
  (net + маржа %, зелёный/красный по знаку). Проценты налогов отображаются
  форматом :g — точная ставка из БД без округления. Строка Invention убрана
  (дублируется превью инвента над формой).
- Цветовая семантика (конвенция): цены ЗАКУПКИ — красные оттенки
  (AccentColorRed/_dark), цены ПРОДАЖИ — зелёные (AccentColorGreen/_dark),
  BPC — синий (AccentColorBlue), производство/джобы — оранжевый
  (AccentColorOrange), инвент — мятный (AccentColorMint). Правило: красить
  только там, где уместно акцентировать и где важная для глаза информация
  (Production economy, инвент-превью в редакторе — оно мятное и остаётся),
  а не всё подряд.
- Типографика и цвета стандартизированы: классы QSS в main.qss
  (PageTitle / CardTitle / HintText / InfoText / InfoTitle / EcoStats /
  PlaceholderText / ScenarioLink / ScenarioRow / #ProductCard / Separator)
  и PALETTE в theme.py (AccentColorMint и др.); на страницах нет
  хардкод-hex (debug_console — исключение, осознанно отложен).
- Overview: сверху карточки пула (сводка, закупки, инвент, работы) из
  aggregate_active_plans(); ниже — все сохранённые планы по продуктам;
  клик по имени плана открывает его в редакторе. Агрегация обёрнута в
  try/except — сбой пула не роняет список планов.

## 7. Внешние источники

- SDE JSONL: types.jsonl, blueprints.jsonl, mapRegions.jsonl,
  mapSolarSystems.jsonl, groups.jsonl, categories.jsonl
  (поддержка нового SDE после Equinox 2024; многоязычные имена).
- Fuzzwork Market Data: https://market.fuzzwork.co.uk/aggregatecsv.csv.gz
  Колонка what = region_id|typeid|is_buy. Регион по умолчанию: The Forge
  (10000002, стоит Jita — system 30000142).
- EVE Image Server: https://images.evetech.net/types/{typeid}/{variation}?size=32
  (icon / bp / bpc).

## 8. Порядок запуска

    1. python scripts/setup_sql.py          # НОВАЯ схема (старые данные теряются)
    2. python scripts/setup_staticdata.py
    3. python scripts/setup_marketdata.py
    4. python scripts/setup_icons.py        # опционально
    5. python -m pytest tests/ -v           # smoke core-логики (~105 тестов)
    6. python main.py                       # GUI + отладочная панель

ВАЖНО: setup_sql дропает ВСЕ таблицы (включая справочники/SDE) — после него
обязательны шаги 2 и 3, иначе поиск «пустой».

## 9. Известные ограничения / Known Issues

Полный список грабель и решений — в docs/development.md (§4 Known Issues).
Кратко:

- Время производства считается только по корневому чертежу
  (time_seconds не участвует в себестоимости).
- Стратегия глобальна по typeid (не по пути в дереве).
- Реакции работают как УЗЛЫ manufacturing-деревьев; реакция как корень
  плана BROKEN (пустое дерево) и ждёт починки расчёта + UI. Пер-айтем
  моделирование реакций не согласовано с реальностью (реальные запуски
  оптовые на пул) — решение и план пулинга: 7_Global_tree.md §4.
- Реакции не рекурсятся вглубь (сырьё реакций — листья).
- cost_bpc: корневой BPC + base_cost компонентных теперь суммируются (шаг 10,
  аддитивно; base_cost — свойство acquisition копии, без налога).
- Инвент — параметр плана, не узел дерева; разбивка attempt_cost (invention run /
  датакоры / декриптор / broker на рыночную часть) выведена полями в
  VirtualT2BPC / ProfitReport (шаг 9, минимально).
- Конкретный id пользовательского T1 BPC не хранится в plan_invention —
  при загрузке T2-плана T1 BPC подбирается по runs-per-copy (полное решение —
  колонка t1_bpc_id, отложено).
- Совместимый слой bpc_management («сценарии») — transitional, удаляется
  после перехода GUI на нативный API (blueprints.py / aggregate.py).
- Формула шанса инвента мультипликативная: base × (1 + skills) × dec_mult
  (живая сверка: 34% × 1.433 × 1.5 = 73.1%).
- Перебор при неполном заполнении джобы (и остаток T1 BPC после floor при
  инвенте) остаётся «в никуда» (без трекинга) — консервативно осознанно.
- Декрипторы захардкожены в setup_sql; инцидент рассинхрона name↔typeid
  закрыт эталонными данными, защита — тест-эталон + будущий SDE-импорт
  (development.md, в будущее).

## 10. Дорожная карта (фазы)

Рефакторинг модели данных завершён. Проект идёт по фазам (привязка к версиям
приложения); полная карта фаз, принципы и Known Issues — в docs/development.md
(§1 План фаз, §4 Known Issues).

- **Фаза 5 — Run-model**: РЕАЛИЗОВАН (код + тесты). Деньги линейны по ранам
  (run_price per-activity); поле runs_per_job в UI убрано (backend инертен).
  Детали — docs/5_Run_model.md.
- **Фаза 6 — Data-reform** (следующая): разделение БД на три (Main/SDE/Market)
  + переименование Blueprints.sqlite → Main.sqlite. Док — docs/6_Data_reform.md.
- **Фаза 7 — Global-tree:** экран Blueprints (UI), классификация T2-компонентов,
  склад/глобальный неттинг (впитывание пулинга реакций), слои компонентов.
  Док — docs/7_Global_tree.md.
- **После Global-tree:** чистка compat-слоя (бывш. шаг 7); слои производства
  (рефайн/топливо) — позже.
- **В будущее:** импорт SDE вместо хардкода (бывш. фаза II-A). Реакции как корень
  (бывш. шаг 8) — устарели.
