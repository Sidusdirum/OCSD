# OCSD_Flow: Архитектура и бизнес-логика

## 1. Цель проекта

Калькулятор производства и торговли в EVE Online.
Текущий этап: десктопное GUI-приложение с полным SDE, ценами Fuzzwork,
планами производства (T1 manufacturing / T2 через инвент / реакции),
поузловым расчётом себестоимости, пул-агрегацией («завод») и отладочной
панелью логирования.

История: проект прошёл рефакторинг модели данных (см. refactoring.md) —
старые таблицы (production_scenarios, user_bpc, scenario_*) заменены
на production_plan + blueprint + plan_strategy + plan_invention.

## 2. Структура проекта

    OCSD_Flow_0/
    ├── main.py                      # Точка входа (PySide6)
    ├── assets/fonts/                # Roboto-Regular.ttf, Roboto-Medium.ttf
    ├── scripts/
    │   ├── setup_sql.py             # Схема БД (новая модель)
    │   ├── setup_staticdata.py      # Загрузка SDE (JSONL → нормализованные таблицы)
    │   ├── setup_marketdata.py      # Загрузка цен Fuzzwork
    │   └── setup_icons.py           # Скачивание иконок EVE
    ├── tests/                       # pytest: core-модули (~83 теста)
    │   ├── test_db_manager.py
    │   ├── test_db_manager_step2.py
    │   ├── test_invention.py
    │   ├── test_tree_builder.py
    │   ├── test_tree_builder_nodes.py
    │   ├── test_profit.py
    │   ├── test_aggregate.py
    │   ├── test_blueprints.py
    │   └── test_debug_console.py
    ├── docs/
    │   ├── ocsd.md                  # Этот файл (архитектура)
    │   └── refactoring.md           # План/статус рефакторинга, Known Issues
    ├── src/
    │   ├── core/
    │   │   ├── tree_builder.py      # Per-node дерево производства (+ цены узлов)
    │   │   ├── invention.py         # Расчёт инвеента (чистые функции + БД-обёртка)
    │   │   ├── profit.py            # Экономика плана (material/bpc/jobs/revenue)
    │   │   ├── aggregate.py         # Пул активных планов → PoolReport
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
    │           ├── overview.py      # Показывает планы (transitional)
    │           └── scenario_editor.py # Редактор (transitional; заменяется PlanEditor)
    └── data/
        ├── sql/Blueprints.sqlite    # База данных
        ├── static/                  # SDE JSONL
        └── icons/

## 3. Модель данных

### 3.1. Справочники и SDE (без изменений)

- **item_categories**, **item_groups**, **items** (typeid, name_en, name_ru).
- **regions**, **solar_systems**.
- **blueprints** (blueprint_typeid, max_production_limit).
- **blueprint_activities** — время по активности (activity TEXT:
  manufacturing / copying / invention / reaction), has_me (=1 только для manufacturing).
- **blueprint_materials**, **blueprint_products** (с probability для invention).

Ключевые связи:
- T2 продукт → T2 чертёж: blueprint_products WHERE activity='manufacturing' AND product_typeid=?
- T2 чертёж → T1 чертёж (инвент): blueprint_products WHERE activity='invention' AND product_typeid=?
- Реакция, производящая материал: blueprint_products WHERE activity='reaction'
  AND product_typeid IN (...) + join материалов
  (db_manager.get_reaction_products_for_materials).

### 3.2. Пользовательские чертежи — таблица blueprint

PK (bp_typeid, kind), kind ∈ {bpo, bpc, reaction}:

| Колонка           | Смысл                                              |
|-------------------|-----------------------------------------------------|
| me, te            | эффективность копии                                 |
| max_runs          | ранов в копии                                       |
| source            | источник (copy/market/...)                          |
| base_cost         | цена покупки/создания копии                         |
| job_cost_per_run  | стоимость запуска одной работы                      |
| quantity          | число копий (будущие параллельные линии; сейчас     |
|                   | влияет только на bpc_shortage)                      |

Удаление защищено проверкой ссылок (find_blueprint_references: планы +
инвенты; обход — force=True).

### 3.3. Планы производства

- **production_plan**: label UNIQUE, product_typeid, total_product_qty,
  blueprint_bp_typeid + blueprint_kind, activity ∈ {manufacturing, reaction},
  is_active = «план в пуле» (активных может быть много).
- **plan_strategy**: {plan_id, typeid, produce_self} — стратегия закупок/производства.
- **plan_invention** (1:1 с планом, только T2): t1_bp_typeid, t1_bpc_runs,
  job costs инвент-планов, дейтакоры A/B, decryptor_typeid, t2_bp_typeid,
  t2_product_typeid.
- **invention_skills**: t1_bp_typeid → skill_bonus (заполняется вручную).
- **app_settings**: одна строка — sales_tax_percent (2.5), broker_fee_percent (3.0).
  Налоги глобальны, не per-plan.
- **decryptors**: 8 декрипторов (зашиты в setup_sql.py).

### 3.4. Цены

price_snapshots — одна строка на (typeid, region_id):
max_buy_price, min_sell_price, buy_percentile, sell_percentile,
buy_volume, sell_volume, buy_order_count, sell_order_count.

Семантика цен (важно):
- max_buy_price — максимум ордеров на ЗАКУПКУ: ставишь свой ордер → платишь
  до этой цены (используется как закупочная в default-режиме);
- min_sell_price — минимум ордеров на ПРОДАЖУ: instant buy по аску /
  продажа немедленно (выручка продукта в default-режиме).

## 4. Ключевые формулы и правила (актуальная редакция)

### 4.1. Дерево производства (per-node модель, tree_builder.py)

Дерево — список материалов корневого чертежа; корень-продукт НЕ узел.
Каждый производимый узел берёт свои me/max_runs/job_cost_per_run из записи
blueprint (kind='bpc') или дефолты (0 / 1 / 0); product_quantity и has_me — из SDE.

    root: jobs_root = ceil(total_product_qty / (root_max_runs × root_pq))

    per_job ребёнка = ceil(base × (1 − parent.me/100) × parent.max_runs)   # has_me=1
    per_job ребёнка = ceil(base × parent.max_runs)                          # has_me=0
    qty ребёнка     = per_job × jobs_parent

    jobs узла (если производим сами) = ceil(qty / (node.max_runs × node.pq))
    actual_runs = jobs × max_runs
    cost_jobs узла = job_cost_per_run × actual_runs

ME и runs в per_job — параметры РОДИТЕЛЯ (определяют расход материала);
для джобов самого узла — его собственные параметры.

### 4.2. Реакции

Материал без manufacturing-BP, но с reaction-рецептом → узел
activity='reaction' (has_me=0), дети — сырьё рецепта (leaves, без глубокой
рекурсии). Сырьё масштабируется на фактический выход:

    raw_per_unit = recipe_raw_base / reaction_pq
    raw_need     = raw_per_unit × qty
    raw_per_job  = ceil(raw_need / jobs)          # округление вверх — физично

Реакция как корень плана (activity='reaction') поддерживается схемой и
расчётом; UI на неё появится позже.

### 4.3. Стратегия компонентов

plan_strategy: {typeid: produce_self}. В GUI — раскрытие/сворачивание ветки
(раскрыта = производим, свёрнута = покупаем). До сохранения живёт в памяти
(local_strategy).

### 4.4. Цены в узлах дерева (display-колонки)

    buy_price     = max_buy_price × qty      # закупка ордером
    sell_price    = min_sell_price × qty     # выручка продажи количества
    produce_price = raw-material cost × qty  # себестоимость сырья

    unit_cost(leaf)               = max_buy_price
    unit_cost(produced, children) = Σ(unit_cost(child) × child.qty_per_run) / pq

produce_price считается рекурсивно, нормализуется на pq, ME не учитывается
(display-значение; точная себестоимость — в сводке «Материалы»).
Нет цены в снапшоте → колонка пустая (не ноль).

### 4.5. Режимы цен (profit.py, _price_used)

- default — закупки по max_buy_price (side="sell"), выручка продукта
  по min_sell_price;
- best — оптимум: закупки instant-buy по min_sell_price;
- realistic — перцентили.

### 4.6. Инвент (invention.py) — параметр плана, не узел дерева

Шанс (аддитивная формула, ПРЕДВАРИТЕЛЬНАЯ — правится при отладке):

    chance = clamp(base_chance + skill_bonus, 0, 1) × decryptor_multiplier
    base_chance = blueprint_products.probability (invention-строка T1 BPC)
    skill_bonus = invention_skills.t1_bp_typeid (вручную)

Стоимость:

    attempt_cost  = t1_invention_job_cost + Σ(dc_price × dc_qty) + decryptor_price
    expected_cost = attempt_cost / chance                    # за одну T2 BPC
    attempts      = ceil(total_product_qty / t2_bpc_runs)
    cost_bpc      = expected_cost × attempts                 # в себестоимости плана

Характеристики T2 BPC: runs = base_runs + dec_runs_mod, ME = 2 + me_mod,
TE = 4 + te_mod (базовые 2/4 — уточнить при отладке).
Chance ≤ 0 → ValueError; в отчёте плана это invention_error, расчёт не падает.

### 4.7. Себестоимость, выручка, прибыль

    cost_materials = Σ (purchase qty × unit price) по покупаемым узлам
                     (reaction-узлы НЕ покупаются — покупается их сырьё)
    cost_bpc       = корневой BPC: base_cost × jobs_root
                     (base_cost компонентов пока НЕ суммируется — см. Known Issues)
    cost_jobs      = root(job_cost × actual_runs) + Σ nodes(job_cost × actual_runs)
    cost_total     = materials + bpc + jobs

    revenue_net    = total_qty × unit_product × (1 − sales_tax − broker_fee)/100
    profit         = revenue_net − cost_total
    margin         = profit / revenue_net × 100
    bpc_shortage   = max(0, actual_runs_root − quantity × max_runs)

Налоги — из app_settings (глобально). Полные раны: нужно 7, BPC на 10 ранов
→ 1 полный BPC; лишние раны — на продажу (трекинга нет).

### 4.8. Пул (aggregate.py)

aggregate_active_plans() собирает все планы is_active=1 в PoolReport:
суммы profit/revenue/cost (margin выводится из сумм), агрегированные закупки
(qty/total_cost/avg_price), инвенты (attempts/expected_cost/datacores),
джобы по активностям, per-plan отчёты.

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

## 6. GUI: ключевые особенности

- Тёмная тема (Fusion + Dark scheme), сайдбар, QStackedWidget, тёмная
  шапка Windows (DwmSetWindowAttribute).
- Отладочная панель внизу окна (кнопка «Показать ▲»).
- Овервью: transitional — показывает планы через compat-слой
  (целевое состояние — пул-отчёт, Шаг 9 roadmap).
- Редактор: поиск продукта (QCompleter), выбор/создание BPC, живой пересчёт
  (QTimer 300 мс), интерактивное дерево (стрелка = стратегия), Save/Delete.
  Переход на новую схему — полный PlanEditor в roadmap.
- Дерево: 5 колонок — Item / Quantity / Buy price / Sell price / Produce price.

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
    5. python -m pytest tests/ -v           # smoke core-логики
    6. python main.py                       # GUI + отладочная панель

## 9. Известные ограничения / Known Issues

Полный список грабель и решений — в docs/refactoring.md (§5). Кратко:

- Время производства считается только по корневому чертежу
  (time_seconds не участвует в себестоимости).
- Стратегия глобальна по typeid (не по пути в дереве).
- Реакции работают как УЗЛЫ manufacturing-деревьев; реакция как корень
  плана поддержана расчётом, ждёт UI.
- Реакции не рекурсятся вглубь (сырьё реакций — листья).
- cost_bpc: суммируется только корневой BPC; base_cost компонентов записан,
  но не включён в расчёт (дизайн сквозного учёта отложен — без булевых флагов).
- Инвент — параметр плана, не узел дерева; разбивка attempt_cost на
  компоненты (амортизация/dc/декриптор) не выведена отдельно.
- Метки BPC синтетические (BP <typeid> (ME x, runs y)) — label вернуть
  в GUI-шаге.
- Регион по умолчанию захардкожен (The Forge); выбор региона в UI — в планах.
- Совместимый слой bpc_management («сценарии») — transitional, удаляется
  после перехода GUI на нативный API (blueprints.py / aggregate.py).
- Формула шанса инвеента аддитивная и предварительная.

## 10. Roadmap (следующие шаги)

Полная последовательность и статус шагов 1–11 — в docs/refactoring.md.
Ближайшее:

1. Верификация ядра на живых данных через отладочную панель (T1/T2 планы,
   сверка логов report #N). ← ТЕКУЩИЙ ЭТАП
2. update_production_plan в db_manager (+ тесты).
3. GUI-скелет: список планов + создание T1-плана + экономика.
4. Полный PlanEditor (T2 invent-блок, обновление, total_product_qty, пул).
5. Overview → PoolReport.
6. Экран Blueprints + возврат label BPC.
7. Чистка: compat-слой, legacy set_active_plan, console_ui.
8. Финальная документация.