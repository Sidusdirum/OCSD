# OCSD_Flow: Архитектура и бизнес-логика

## 1. Цель проекта

Калькулятор производства и торговли в EVE Online.
Текущий этап: десктопное GUI-приложение с полным SDE, ценами Fuzzwork,
планами производства (T1 manufacturing / T2 через инвент / реакции),
поузловым расчётом себестоимости, пул-агрегацией («завод») и отладочной
панелью логирования.

История: проект прошёл рефакторинг модели данных (см. refactoring.md).
Старые таблицы (production_scenarios, user_bpc, scenario_*) заменены на
production_plan + blueprint + plan_strategy + plan_invention. Модель объёма
производства переведена на run_count (число полных запусков BPC); стоимость
работ вынесена в отдельную таблицу production_job_costs. Живая верификация
матемрики (T1 и T2) проведена декабрь 2026: базовые цепочки подтверждены на
реальных данных; T2-инвент встроен в редактор планов (v0).

## 2. Структура проекта

    OCSD_Flow/
    ├── main.py                      # Точка входа (PySide6)
    ├── assets/fonts/                # Roboto-Regular.ttf, Roboto-Medium.ttf
    ├── scripts/
    │   ├── setup_sql.py             # Схема БД (новая модель;decryptors захардкожены)
    │   ├── setup_staticdata.py      # Загрузка SDE (JSONL → нормализованные таблицы)
    │   ├── setup_marketdata.py      # Загрузка цен Fuzzwork
    │   └── setup_icons.py           # Скачивание иконок EVE
    ├── tests/                       # pytest: core-модули (~90 тестов)
    │   ├── test_db_manager.py
    │   ├── test_db_manager_step2.py
    │   ├── test_invention.py
    │   ├── test_tree_builder.py
    │   ├── test_tree_builder_nodes.py
    │   ├── test_profit.py
    │   ├── test_aggregate.py
    │   ├── test_blueprints.py
    │   ├── test_bpc_management.py
    │   ├── test_job_costs.py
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
    │           └── scenario_editor.py # Редактор планов (per-plan UI, T1+T2)
    └── data/
        ├── sql/Blueprints.sqlite    # База данных
        ├── static/                  # SDE JSONL
        └── icons/

## 3. Модель данных

### 3.1. Справочники и SDE

- item_categories (category_id, name), item_groups (group_id, category_id,
  name), items (typeid, name_en, name_ru, group_id). Иерархия
  items → group → category наполнена из SDE и проверена (48 категорий /
  1611 групп / все items привязаны к группам) - может использоваться для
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

ВАЖНО: стоимость запуска работы здесь НЕ хранится - это свойство предмета
(работы), см. production_job_costs (3.4).

Удаление защищено проверкой ссылок (find_blueprint_references: планы +
инвенты; обход — force=True).

Имя BPC не хранится и формируется из данных чертежа:
"BPC <название предмета> (Runs: N, ME: M, TE: T)".

### 3.3. Планы производства

- production_plan: label UNIQUE, product_typeid, **run_count** (первичный
  объём: сколько раз BPC будет запущен ЦЕЛИКОМ), blueprint_bp_typeid +
  blueprint_kind, activity ∈ {manufacturing, reaction},
  is_active = «план в пуле» (активных может быть много).
- total_product_qty из схемы УДАЛЁН: объём вычисляется потребителями как
  run_count × runs_per_copy × product_quantity.
- ВНИМАНИЕ (T2-планы): run_count означает ПОЛНЫЕ ЗАПУЩИ T1 BPC - источника
  инвента, а не запуски T2 (см. 4.7.1).
- plan_strategy: {plan_id, typeid, produce_self} — стратегия закупок/производства.
- plan_invention (1:1 с планом, только T2): t1_bp_typeid, t1_bpc_runs,
  t1_invention_job_cost_per_run, t2_manufacturing_job_cost_per_run,
  datacore_a/b (typeid+qty), decryptor_typeid, t2_bp_typeid, t2_product_typeid.
- invention_skills: t1_bp_typeid → skill_bonus (заполняется вручную).
- app_settings: одна строка — sales_tax_percent (2.5), broker_fee_percent (3.0).
  Налоги глобальны, не per-plan.
- decryptors: 8 декрипторов (захардкожены в setup_sql.py; эталонные данные
  перепроверены пользователем после инцидента рассинхрона - см. refactoring.md
  Known Issues 11). Будущее: импорт из SDE вместо хардкода.

### 3.4. Стоимость работ — таблица production_job_costs

    CREATE TABLE production_job_costs (
        product_typeid INTEGER NOT NULL,
        location_key TEXT NOT NULL DEFAULT 'default',
        job_cost_per_run REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (product_typeid, location_key)
    );

Семантика (вариант C — «SCC-ready»):
- цена привязана к ПРЕДМЕТУ (рецепту), а не к копии чертежа и не к плану;
  удаление плана не теряет цену; два плана одного продукта не расходятся;
- location_key заложен под будущие SCC/facility tax (разные цены для разных
  систем/регионов); сегодня UI работает только с 'default';
- доступ: db_manager.get_job_cost / set_job_cost / list_job_costs.

Терминология цены запуска (важно, во избежание путаницы):
- **Job cost = цена ОДНОГО ПОЛНОГО ЗАПУСКА (джобы)** — за все раны сразу;
  вводится в редакторе планов, хранится в production_job_costs;
- «цена рана» — производная величина (job_cost / runs_per_copy), не хранится.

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
| Runs per copy        | ранов за один полный запуск BPC              | blueprint.max_runs           |
| Run count            | сколько раз BPC запускается ЦЕЛИКОМ          | production_plan.run_count    |
| Job cost             | цена одного полного запуска (джобы)          | production_job_costs         |
| Items produced       | run_count × runs_per_copy × product_quantity | вычисляется                  |

Принцип: BPC всегда исполняется полностью; partial-объёмы не «дробятся».

### 4.2. Дерево производства (per-node модель, tree_builder.py)

Дерево — список материалов корневого чертежа; корень-продукт НЕ узел.
Каждый производимый узел берёт свои me/max_runs из записи blueprint
(kind='bpc') или дефолты (0 / 1); product_quantity и has_me — из SDE.

    root jobs: jobs_root = run_count (из плана) либо
               ceil(total_product_qty / (runs_per_copy × pq))  [fallback]

    per_JOB ребёнка = ceil(base × (1 − parent.me/100) × parent.max_runs)  # has_me=1
    per_JOB ребёнка = ceil(base × parent.max_runs)                         # has_me=0

    EVE exception: если base == 1 (количество материала за ран равно 1),
    ME НЕ применяется: per_job = parent.max_runs. Проверено на Mobile
    Tractor Unit (ME 10): Wetware Mainframe и Small Tractor Beam I остаются
    в полном количестве, компоненты с base >= 2 сокращаются по формуле.

    qty ребёнка     = per_job × jobs_parent

    jobs узла = ceil(qty / (node.max_runs × node.pq))
    actual_runs = jobs × max_runs

ME и runs в per_job — параметры РОДИТЕЛЯ (определяют расход материала);
для джобов самого узла — его собственные параметры.
Legacy apply_scenario EVE-исключения МЕ не содержит (transitional-слой).

### 4.3. Реакции

Материал без manufacturing-BP, но с reaction-рецептом → узел
activity='reaction' (has_me=0), дети — сырьё рецепта (leaves, без глубокой
рекурсии). Сырьё масштабируется на фактический выход:

    raw_per_unit = recipe_raw_base / reaction_pq
    raw_need     = raw_per_unit × qty
    raw_per_job  = ceil(raw_need / jobs)   # округление вверх - физично

Реакция как корень плана (activity='reaction'): схема позволяет, но расчёт
фактически BROKEN (build_scenario_tree возвращает пустое дерево) - требует
починки перед GUI-шагом. Стратегия развития реакций (пер-айтем vs пулинг в
агрегации) зафиксирована в refactoring.md §5.

### 4.4. Стратегия компонентов

plan_strategy: {typeid: produce_self}. В GUI — раскрытие/сворачивание ветки
(раскрыта = производим, свёрнута = покупаем). До сохранения живёт в памяти
(local_strategy). Состояние свёрнутости переживает перестроения дерева.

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

#### 4.7.1. Модель объёма T2 в редакторе (v0)

Для T2-продуктов редактор работает по другой модели объёма (см. также
refactoring.md §6):

- единственное поле выбора BPC — это T1 BPC (источник инвента);
- «Invention run count» = полные запуски T1 BPC; каждый запуск выполняет
  t1_bpc.max_runs инвент-попыток;
- попытки: attempts = run_count × t1_bpc.max_runs;
- результат inventа: t2_bpcs = floor(attempts × chance) — консервативно
  («лучше увидеть меньшую маржу, чем большую»); остаток ёмкости T1 BPC
  отбрасывается (осознанно);
- весь объём производства (дерево, материалы, выручка) считается на ВСЕ
  полученные T2 BPC: total_items = t2_bpcs × virtual_runs × pq;
  jobs_root = t2_bpcs;
- виртуальный T2 BPC (runs/me/te из результа inventa с
  decryptor-модификаторами) — единственный источник параметров
  производственного дерева;
- BPC cost = expected_cost × attempts — платятся ВСЕ попытки, включая
  сгоревшие;
- поля формы: «T2 job cost» (прежний Job cost — джоб T2-предмета) и
  «Invention job cost» (джоб инвент-операции; дефолт из production_job_costs
  T1-предмета; хранится в plan_invention.t1_invention_job_cost_per_run и
  входит в attempt_cost).

Инвент-инпуты (датакоры + decryptor) отображаются в дереве как display-only
узлы («<item> (invention input)», qty = на попытку × все попытки); в расчёт
profits они НЕ входят — уже включены в BPC cost через attempt_cost.
Отдельная строка «Invention job costs» в саммари сознательно отложена до шага
«Инвент-детализация» (разбивка attempt_cost).

Известные пробелы v0: сохранённый T2-план при загрузке не восстанавливает
T1 BPC/decryptor из plan_invention; создание нового T1 BPC через комбо не
автоселектит копию.

### 4.8. Себестоимость, выручка, прибыль

    cost_materials = Σ (purchase qty × unit price) по покупаемым узлам
                     (reaction-узлы НЕ покупаются — покупается их сырьё)
    cost_bpc       = корневой BPC: base_cost × jobs_root
                     (base_cost компонентов пока НЕ суммируется);
                     для T2: expected_cost × attempts (все попытки inventa)
    cost_jobs      = job_cost(предмет) × jobs_root            # КОРЕНЬ
                   + Σ nodes: job_cost(продукт узла) × jobs_node
                   ВАЖНО: множитель - ЧИСЛО ДЖОБОВ, не ранов!
                   Job cost уже является ценой полного запуска.
    cost_total     = materials + bpc + jobs

    revenue_net    = total_items × unit_product × (1 − sales_tax − broker_fee)/100
    profit         = revenue_net − cost_total
    margin         = profit / revenue_net × 100
    bpc_shortage   = max(0, actual_runs_root − quantity × max_runs)

total_items = run_count × runs_per_copy × product_quantity (вычисляется;
для T2 — см. 4.7.1). Налоги — из app_settings (глобально). Полные раны: если
нужно меньше, чем даёт джоба — перебор остаётся «в никуда» (трекинга нет).

Live-расчёт в редакторе передаёт в calculate_profit явные发明 override
(invention_params, invention_total_attempts) — они имеют приоритет над
данными сохранённого плана; без них (сохранённый T2-план) инвент-ветка молча
пропускается.

### 4.9. Пул (aggregate.py)

aggregate_active_plans() собирает все планы is_active=1 в PoolReport:
суммы profit/revenue/cost (margin выводится из сумм), агрегированные закупки
(qty/total_cost/avg_price), инвенты (attempts/expected_cost/datacores),
джобы по активностям, per-plan отчёты. Объём каждого плана вычисляется
через тот же run_count × runs_per_copy × pq.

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
- Диагностика GUI-обязательна: слоты оборачиваются в try/except и логируют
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
  - форма: Produce / T1 BPC (или BPC) / Run count («Invention run count» в
    T2) / Job cost («T2 job cost» в T2) / **Invention job cost** (только T2) /
    производные строки («→ attempts → T2 BPCs → items» в T2;
    «→ items will be produced» в T1).
- Дерево: 5 колонок — Item / Quantity / Buy price / Sell price / Produce price
  (цены — за одну единицу, см. 4.5). UI на английском.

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
    5. python -m pytest tests/ -v           # smoke core-логики (~90 тестов)
    6. python main.py                       # GUI + отладочная панель

ВАЖНО: setup_sql дропает ВСЕ таблицы (включая справочники/SDE) - после него
обязательны шаги 2 и 3, иначе поиск «пустой».

## 9. Известные ограничения / Known Issues

Полный список грабель и решений — в docs/refactoring.md (§7 Known Issues).
Кратко:

- Время производства считается только по корневому чертежу
  (time_seconds не участвует в себестоимости).
- Стратегия глобальна по typeid (не по пути в дереве).
- Реакции работают как УЗЛЫ manufacturing-деревьев; реакция как корень
  плана BROKEN (пустое дерево) и ждёт починки расчёта + UI. Пер-айтем
  моделирование реакций не согласовано с реальностью (реальные запуски
  оптковые на пул) - решение и план пулинга: refactoring.md §5.
- Реакции не рекурсятся вглубь (сырьё реакций — листья).
- cost_bpc: суммируется только корневой BPC; base_cost компонентов записан,
  но не включён в расчёт (дизайн сквозного учёта отложен — без булевых флагов).
- Инвент — параметр плана, не узел дерева; разбивка attempt_cost на
  компоненты (invention job cost / датакоры / декриптор) не выведена отдельно
  (шаг «Инвент-детализация»).
- Сохранённые T2-планы не перезагружают invent-блок из plan_invention
  (пробел v0, закрытие — вместе с update_production_plan).
- Редактор создаёт план только для manufacturing-корня; обновление
  существующего плана ограничено job cost (нужен update_production_plan).
- Совместимый слой bpc_management («сценарии») — transitional, удаляется
  после перехода GUI на нативный API (blueprints.py / aggregate.py).
- Формула шанса инвеента аддитивная и предварительная.
- Перебор при неполном заполнении джобы (и остаток T1 BPC после floor при
  инвенте) остаётся «в никуда» (без трекинга) - консервативно осознанно.
- Декрипторы захардкожены в setup_sql; инцидент рассинхрона name↔typeid
  закрыт эталонными данными, защита — тест-эталон + будущий SDE-импорт
  (refactoring.md, фаза II roadmap).

## 10. Roadmap (следующие шаги)

Полная последовательность, статус шагов и принятое решение по реакциям —
в docs/refactoring.md (§9 Roadmap, §§4–6). Ближайшее (фаза I):

1. ✅ Верификация ядра на живых данных (T1/T2) — выполнена декабрь 2026,
   продолжается точечно по мере находок.
2. update_production_plan в db_manager (+ тесты) — полноценное обновление
   плана + перезагрузка сохранённых T2-планов (invent-блок). ← СЛЕДУЮЩИЙ
3. Остаток PlanEditor: восстановление invent-блока при загрузке,
   пул-переключатель, known bugs стратегии.
4. Overview → PoolReport (рендер aggregate_active_plans).
5. Пулинг реакций в агрегации (неттинг сырья, без склада) — мотивация §5.
6. Экран Blueprints + редактируемый label BPC.
7. Чистка: compat-слой, legacy set_active_plan, console_ui, apply_scenario.
8. Реакции как корень плана (сначала починить расчёт).
9. Инвент-детализация: разбивка attempt_cost (+ строка «Invention job costs»).
10. Сквозной учёт BPC-стоимостей (design discussion).
11. Финальные документы.

Фаза II (большой этап после рефакторинга): A) импорт SDE вместо хардкода
справочников (декрипторы и др.) + тесты-эталоны; B) классификация
T2-компонентов через иерархию items→groups→categories + invent-связи;
C) слои производства (реакции/рефайн/топливо) и склад — по решению §5.