# OCSD_Flow: Архитектура и бизнес-логика

## 1. Цель проекта

Калькулятор производства в EVE Online - потоковая парадигма в обложке MRP/BOM.
Текущий этап: десктопное GUI-приложение с полным SDE, ценами Fuzzwork,
планами производства (T1 manufacturing / T2 через инвент / реакции),
поузловым расчётом себестоимости, пул-агрегацией («завод») и отладочной
панелью логирования.

История (кратко): рефакторинг модели данных, Run-model, Data-reform (три
БД), Global-tree-plus и глобальный неттинг завершены. Объём плана — единый
источник `invention.derive_plan_volume` (PlanVolume), общий для редактора,
profit.py и агрегатора. Текущий статус и следующий шаг — `NOW.md`;
хронология — `CHANGELOG.md`.

## 2. Структура проекта

    OCSD_Flow/
    ├── main.py                      # Точка входа (PySide6; gui_flat)
    ├── assets/fonts/                # Шрифты для UI (OpenMono)
    ├── scripts/
    │   ├── setup_sql.py             # Схема трёх БД (Main/SDE/Market; decryptors захардкожены)
    │   ├── setup_staticdata.py      # Загрузка SDE (JSONL → нормализованные таблицы)
    │   ├── setup_marketdata.py      # Загрузка цен Fuzzwork
    │   └── setup_icons.py           # Скачивание иконок EVE
    ├── tests/                       # pytest: см. список тестов development.md §4
    │   └── db_helpers.py            # ATTACH-хелпер (прямые коннекты тестов)
    ├── docs/
    │   ├── NOW.md                   # Статус и следующий шаг (читать всегда)
    │   ├── AGENTS.md                # Протокол чтения доков
    │   ├── ocsd.md                  # Этот файл (архитектура)
    │   ├── development.md           # Процесс + Ключевые решения + Known Issues
    │   ├── CHANGELOG.md             # Хронология «сделано» по датам
    │   ├── esi.md / skills.md / te.md / run_price.md
    │   ├── phases/                  # Активные / отложенные фазы
    │   │   └── 7_Global_tree.md     # deferred: слои компонентов (следующая работа)
    │   └── archive/                 # Завершённые фазы (НЕ читать без явной
    │                                #   причины): 5, 6, 7_Global-tree-plus,
    │                                #   8_MRP_netting, 9_New_gui (18.12.2026)
    ├── src/
    │   ├── core/
    │   │   ├── tree_builder.py      # Per-node дерево производства (+ цены узлов)
    │   │   ├── invention.py         # Инвент: чистые функции + БД-обёртка;
    │   │   │                        #   derive_plan_volume — единый источник объёма
    │   │   ├── profit.py            # Экономика плана (material/bpc/jobs/revenue)
    │   │   ├── aggregate.py         # Пул активных планов → PoolReport
    │   │   ├── global_netting.py    # Глобальный неттинг (Фазы A/B, deep-chain); compute_global_netting
    │   │   └── blueprints.py        # Менеджер пользовательских чертежей и планов
    │   ├── db/
    │   │   ├── db_manager.py        # Все запросы; commit в get_connection
    │   │   └── market.py            # Цены и регионы
    │   ├── gui_flat/                # GUI (фаза 9): единственный GUI
    │   │                            #   (старый src/gui удалён 18.12.2026)
    │   │   ├── main_window.py       # Окно: сайдбар «OCSD Flow» + stack +
    │   │   │                        #   отладочная панель (скрыта по умолчанию)
    │   │   ├── debug_console.py     # Лог-панель (logging handler для Qt)
    │   │   ├── window_chrome.py     # Тёмный title bar Windows
    │   │   ├── sample.py            # Шаблон UI (только анализ, НЕ менять)
    │   │   ├── style/               # theme.py (палитра + шрифты) + main.qss
    │   │   │                        #   + style_loader (подстановка @Name)
    │   │   ├── models/tree_model.py # QTreeView модель (3 колонки: Item/
    │   │   │                        #   Quantity/Buy price; числовые
    │   │   │                        #   колонки вправо; цены до сотых)
    │   │   ├── dialogs/new_bpc.py   # BpcDialog (создание/правка BPC/reaction)
    │   │   └── pages/
    │   │       ├── overview_page.py     # Сводка пула + строки планов (заглушка
    │   │       │                        #   миграции: минимум функциональности)
    │   │       ├── scenario_editor_page.py # Plan editor (T1+T2+reaction;
    │   │       │                        #   стратегия выведена — сворачивание
    │   │       │                        #   визуальное)
    │   │       ├── blueprints_page.py   # Blueprints (создание/правка/обзор записей)
    │   │       ├── netting_page.py      # Netting «Demand across all plans»
    │   │       │                        #   (Production/Invent/Components/Buy/Output)
    │   │       └── settings_page.py     # Глобальные настройки (налоги, бонусы)
    │   └── esi/                     # ESI-клиент (async, ETag-кеш)
    └── data/
        ├── sql/Main.sqlite          # Пользовательские данные (планы/BPC/настройки)
        ├── sql/SDE.sqlite           # SDE-справочники (read-only)
        ├── sql/Market.sqlite        # Снапшоты цен (read-write)
        ├── static/                  # SDE JSONL
        └── icons/

## 3. Модель данных

Data-reform (фаза 6): данные разнесены по трём БД (data/sql/) — Main.sqlite
(пользовательские: production_plan, blueprint, plan_strategy, plan_invention,
run_costs, app_settings, invention_skills), SDE.sqlite (справочники SDE),
Market.sqlite (price_snapshots). Слой подключения: connect(Main) + ATTACH
(SDE read-only через URI mode=ro, Market read-write). Имена таблиц между БД
не коллидируют — запросы и JOIN'ы работают без квалификации. Отсутствующий
файл БД → FileNotFoundError с подсказкой setup-скрипта.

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
| bpc_cost        | цена покупки/создания копии BPC (BPC cost)          |
| quantity         | число копий (будущие параллельные линии; сейчас     |
|                  | влияет только на bpc_shortage)                     |

ВАЖНО: стоимость работы здесь НЕ хранится — это свойство предмета (работы),
см. run_costs (3.4).

T2-гард (16.12.2026): запись на T2-продукт (есть инвент-источник) НЕ
создаётся — T2 BPC виртуален, производится инвентом внутри плана.
find_producible_items исключает такие предметы (NOT EXISTS в поиске),
BpcDialog._resolve_item_selection блокирует defensively с сообщением.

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
  jobs_root × runs_per_job × product_quantity (T1 — полная ёмкость джобов,
  БПЦ всегда крутится полными ранами; единый источник — derive_plan_volume,
  см. 4.7.2).
- ВНИМАНИЕ (T2-планы): run_count означает инвент-ПОПЫТКИ (раны) T1 BPC —
  источника инвента; attempts = run_count (см. 4.7.1).
- plan_strategy УДАЛЁН из схемы (увод 18.12.2026): per-plan стратегия
  выведена — производство = план; см. 4.4.
- plan_invention (1:1 с планом, только T2) — СТРУКТУРНЫЕ параметры:
  t1_bp_typeid, datacore_a/b (typeid+qty), decryptor_typeid, t2_bp_typeid,
  t2_product_typeid. Цены ранов здесь НЕ хранятся (решение №2, 16.12.2026):
  инвент-цена — run_costs(T1-продукт, activity='invention'), T2-manufacturing
  цена — run_costs(T2-продукт, activity='manufacturing'). Поля
  t1_bpc_runs / t1_invention_run_price / t2_manufacturing_run_price УДАЛЕНЫ
  из схемы. ВНИМАНИЕ: конкретный id пользовательского T1 BPC в схеме НЕ
  хранится — при загрузке T2-плана запись T1 BPC резолвится по предмету (концепция
  «1 БПЦ на предмет»). Полное решение — колонка t1_bpc_id (отложено).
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
| Items produced       | jobs_root × runs_per_job × pq — полная ёмкость джобов | вычисляется (derive_plan_volume) |
| Jobs (запуски)       | ceil(run_count / runs_per_job) — производная| вычисляется                  |

Принцип (run-model): ран = атом денег/выхода; запуски производны
(jobs = ceil(run_count / runs_per_job), runs_per_job дефолтно = max_runs —
UI-поле убрано, backend инертен). Выпуск округляется до полной ёмкости
джобов: БПЦ всегда крутится полными ранами (решение 16.12.2026) —
total_items = jobs × runs_per_job × pq.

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

### 4.3. Реакции

Материал без manufacturing-BP, но с reaction-рецептом → узел
activity='reaction' (has_me=0). Сырьё масштабируется на фактический выход:

    raw_per_unit = recipe_raw_base / reaction_pq
    raw_need     = raw_per_unit × qty
    raw_per_job  = ceil(raw_need / jobs)   # округление вверх — физично

Deep expansion (17.12.2026): сырьё реакции с собственным reaction-
рецептом И производством (запись reaction) — вложенный reaction-узел со
своим сырьём (рекурсия до depth_limit, visited по recipe-BP; правило
«производство требует записи» то же, что у компонентов). Сырьё без
рецепта / без записи — закупочный лист. Имя узла выставляет вызывающий
слой (bulk-имена).

Отображение вложенных узлов — общее для реакций (развёрнутая ветка с
записью → сводка «N runs; P ISK/run», имя AccentColorReaction;
свёрнутая → qty/цены; гард разворачивания без записи).

Реакция как корень плана (activity='reaction'): схема позволяет, но расчёт
фактически BROKEN (build_scenario_tree возвращает пустое дерево) — требует
починки перед GUI-шагом. Стратегия развития реакций (пер-айтем vs пулинг в
агрегации) зафиксирована в 7_Global_tree.md §4.

### 4.4. Стратегия компонентов — УВЕДЕНА (18.12.2026)

plan_strategy: {typeid: produce_self} — пер-план механизм управления
«производим/закупаем» (раскрытие/сворачивание ветки в GUI: раскрыта =
производим, свёрнута = покупаем). Уведён полностью (решение пользователя,
18.12.2026; development.md решение 14):

- Производство управляется созданием планов: produced(X) = есть план на X
  (выпуск > 0) — чистый MRP (фаза 8).
- Сворачивание/разворачивание дерева в редакторе — чисто визуальное: не
  сохраняется, на расчёт не влияет (дерево по умолчанию раскрыто полностью,
  `_expand_all_tree`).
- Удалены: таблица plan_strategy (+ индекс), функции db_manager
  (set/get/clear_plan_strategy), параметр strategy_map (tree_builder /
  aggregate / global_netting), обвязка UI редактора.
- Старый GUI (src/gui) удалён 18.12.2026 (вместе с old_main.py; общие
  модули debug_console/window_chrome/tree_model перенесены в gui_flat).

Действующее правило (без стратегии): производство требует записи —
компонент: запись BPC; реакция: запись reaction (16.12/17.12.2026). Без
записи — закуплен (produce_self=False; UI-гард запрещает разворачивать
такие ветви). Правило едино для всех потребителей — tree_builder.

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

Отображение производственных узлов по состоянию ветки (компоненты +
реакции; 16.12.2026 / 17.12.2026): РАЗВЁРНУТАЯ ветка с записью —
имя в акцентном цвете со сводкой в скобках:
- компонент (запись BPC): «N runs = J jobs × R; ME M, TE T;
  P ISK/run» (N = actual_runs = джобы × ранов за джоб;
  P = run_costs(продукт, 'manufacturing')); имя — AccentColorBlue;
- реакция (запись reaction): «N runs; P ISK/run» (ME/TE у реакций
  нет; P = run_costs(продукт, 'reaction')); имя — AccentColorReaction;
qty/цены у таких узлов скрыты. СВЁРНУТАЯ ветка показывает qty/цены
как обычно. Ветку без записи нельзя развернуть (производство требует
записи — гард в _handle_tree_toggle). Поля узла te / has_bpc_record /
run_price (компонент: manufacturing-цена; реакция: reaction-цена)
добавляет tree_builder.
Текст сводки идёт дальше по строке: FlowingTextDelegate (маркер
UserRole+1) рисует первую колонку до края viewport, не обрезая на
границе колонки.
Дерево — часть страницы (NoFrame + без рамки QSS), один скроллинг на
весь редактор; высота фиксируется по видимому контенту:
_apply_strategy_visual_state синхронизирует живой is_expanded модели с
видом (иначе дочерние строки обрезаются без скроллбара — «блок»);
высота меняется только при реальном изменении (меньше перекладываний).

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

    attempt_cost  = invention_run_price
                    + (Σ(dc_price × dc_qty) + decryptor_price) × (1 + broker_fee)
                    # брокерский сбор — на рыночную часть (датакоры + декриптор);
                    # invention run cost — инсталляция, не рынок, без налога
    expected_cost = attempt_cost / chance                    # за одну T2 BPC —
                                                             # аналитическая метрика,
                                                             # НЕ списываемая сумма
    invention_attempts = run_count                           # invention run = 1 попытка
    cost_bpc      = attempt_cost × invention_attempts        # все попытки, сгоревшие тоже
                                                             # (реальные траты; старая
                                                             # формула expected_cost ×
                                                             # attempts двойным счётом
                                                             # брала риск: траты / chance)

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
- BPC cost = attempt_cost × attempts — платятся ВСЕ попытки, включая
  сгоревшие (реальные траты); expected_cost — аналитическая метрика «за
  один BPC» (attempt_cost / chance), не списываемая сумма;
- поля формы: «T2 run price» и «Invention run price» — свойства предмета в
  run_costs (решение №2): T2-manufacturing → run_costs(T2-продукт,
  'manufacturing'), инвент → run_costs(T1-продукт, 'invention'); редактор
  пишет их при Save, пул читает из того же источника; plan_invention хранит
  только структурные параметры.

Инвент-инпуты (датакоры + decryptor) отображаются в дереве как display-only
узлы («<item> (invention input)», qty = на попытку × все попытки); в расчёт
profit они НЕ входят — уже включены в BPC cost через attempt_cost.
Разбивка attempt_cost (шаг 9) выведена полями в VirtualT2BPC / ProfitReport
(invention run / датакоры / декриптор / broker); полная строка «Invention job
costs» в саммари — опционально / Global-tree.

Загрузка сохранённого T2-плана восстанавливает инвент-блок из plan_invention
(T1 BPC-запись по предмету, Decryptor, Invention/T2 run price) — см. 6.

#### 4.7.2. Единый источник объёма — derive_plan_volume (PlanVolume)

Чтобы редактор, profit.py и агрегатор не расходились в числах, весь объём
плана вычисляется ОДНОЙ чистой функцией invention.derive_plan_volume(...) →
PlanVolume:

    PlanVolume: is_invention, run_count, product_quantity, runs_per_copy, me,
                attempts, t2_bpcs, total_items, jobs_root, virtual, success_chance

    T1 (virtual=None):
        runs_per_job  = runs_per_job or runs_per_copy  # дефолт max_runs
        jobs_root     = ceil(run_count / runs_per_job)
        total_items   = jobs_root × runs_per_job × pq   # полная ёмкость джобов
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
    cost_bpc       = корневой BPC: bpc_cost × jobs_root
                     + Σ компонентных BPC: bpc_cost × jobs_node (шаг 10, аддитивно);
                     для T2: expected_cost × attempts (все попытки инвента)
    cost_runs      = run_price(предмет) × root_runs          # КОРЕНЬ: деньги = за
                   + Σ nodes: run_price(продукт узла) × actual_runs   # фактически
                   # root_runs = jobs_root × runs_per_job (PlanVolume, единый
                   # источник): T1 = полная ёмкость джобов; T2 manufacturing =
                   # t2_bpcs × runs_per_copy.
                   # run_price = цена ОДНОГО рана (per activity) — свойство
                   # предмета в run_costs.
                   # Базис (16.12.2026): БПЦ всегда крутится полными ранами —
                   # деньги за фактически выполненные раны. Старый базис
                   # (run_count) недозачитывал против ёмкости.
    cost_total     = materials + purchase_broker + bpc + runs
                     purchase_broker = cost_materials × broker_fee
                     (брокерский сбор на рыночные закупки)

    revenue_net    = total_items × unit_product × (1 − sales_tax − broker_fee)/100
    profit         = revenue_net − cost_total
    margin         = profit / revenue_net × 100

Модель налогов: sales_tax + broker_fee вычитаются с продажи продукта;
broker_fee ТАКЖЕ берётся с рыночных закупок (материалы; датакоры/декриптор
инвента — внутри attempt_cost). Run costs и BPC bpc_cost — не рыночные
сделки (контракты/инсталляции), налог не применяется. ProfitReport несёт
разбивку налогов в ISK (broker_fee_purchase_isk / broker_fee_sales_isk /
sales_tax_isk) — GUI не пересчитывает налоги сам.
    bpc_shortage   = max(0, actual_runs_root − quantity × max_runs)

total_items = jobs_root × runs_per_job × product_quantity (T1 — полная
ёмкость джобов, БПЦ всегда крутится полными ранами; для T2 —
t2_bpcs × runs_per_copy × pq, см. 4.7.1). Налоги — из app_settings (глобально).
Неполных запусков больше нет: выпуск = ёмкость, продаётся весь выпуск;
«перебор в никуда» остался только у floor T2 BPC (сгоревшие попытки инвента —
консервативно осознанно, см. development.md §4 п.11).

Live-расчёт в редакторе передаёт в calculate_profit авторитетный plan_volume
(из _plan_volume) плюс явные инвент-override (invention_params,
invention_total_attempts); plan_volume имеет приоритет над саморасчётом
profit.py. Загруженный в редактор сохранённый T2-план считается по plan_volume
формы.

### 4.9. Пул (aggregate.py)

aggregate_active_plans() собирает все планы is_active=1 в PoolReport:
суммы profit/revenue/cost (margin выводится из сумм), агрегированные закупки
(qty/total_cost/avg_price), инвенты (invention_attempts / invention_cost /
datacores; invention_cost = attempt_cost × attempts — реальные траты),
реакции (пул-батчи), джобы по активностям (runs = фактически выполненные
раны, PlanVolume.root_runs), per-plan отчёты. Объём каждого плана вычисляется
через derive_plan_volume — публичный резолв resolve_plan_volume(plan)
(invention-aware: для T2 — виртуальный BPC, полный выпуск инвента, а не
1 изделие; инвент-цена из run_costs(T1-продукт, 'invention')). Того же
резолва держится список планов в Overview (Qty/ME/BPC Runs = числа
редактора). Датакоры и декриптор инвент-планов добавляются в purchases (по
max_buy_price), хотя в cost_materials они не входят — уже внутри BPC cost.

Пулинг реакций (шаг 5): после слияния планов reaction-узлы объединяются
в ОДИН пул-батч на продукт реакции (runs = ceil(total_demand / r_pq)). Сырьё
батча неттится и ЗАМЕНЯЕТ per-plan закупки сырья реакций в purchases пула;
cost_total/profit пула корректируются на дельту (экономия сырья поднимает
profit пула выше суммы per-plan отчётов). Неттинг цепочек (17.12.2026):
сырьё батча, которое само является требуемым продуктом реакции (есть свой
батч), НЕ закупается — его производит собственный батч (иначе пул двойным
счётом учитывал бы интермедиат: произведённый из сырья + купленный для
родителя). Реакции в SDE ацикличны. Run cost реакции
(run_costs по продукту реакции, activity='reaction', за ран) начисляется на
гранулярности батча (по умолчанию 0 — поведение не меняется). Per-plan отчёты не
трогаются (standalone-взгляд). PoolReport.reactions: PoolReaction
(typeid, demand_qty, runs, raw_materials). Тесты:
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

> Раздел описывает СТАРЫЙ GUI (src/gui) — УДАЛЁН 18.12.2026 (фаза 9);
> раздел — историческая справка. Новый GUI: `src/gui_flat` (стили —
> style/theme.py + main.qss; сайдбар «OCSD Flow» без Scenarios; шапки
> нет; отладочная панель скрыта по умолчанию; Plan editor без стратегии —
> см. 4.4; неттинг «Netting» с вкладками Production/Invent/Components/
> Buy/Output).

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
    в T2-режиме строка показывает T1 BPC (источник инвента);
  - строка BPC (1 запись на предмет): кликабельная метка записи →
    редактирование (BpcDialog), либо «BPC not found» + кликабельный Create;
    живой пересчёт (QTimer 300 мс);
  - интерактивное дерево (стрелка = стратегия), Save/Delete;
  - T2-блок: Decryptor (combo из таблицы decryptors) + живое превью
    (chance / виртуальный BPC runs/ME/TE / попытки / ожидаемая стоимость);
  - форма: Produce / T1 BPC (или BPC) / Run count («Invention runs» в
    T2) / Run price («T2 run price» в T2; **в T1 скрыто** — цена рана T1
    есть свойство BPC (run_costs, BpcDialog), T1-save run_costs не трогает) /
    **Invention run price** (только T2) /
    производные строки («→ attempts → T2 BPCs → items» в T2;
    «→ items will be produced» в T1).
  - пул-переключатель: чекбокс «Include in pool» в строке с именем плана
    (поле имени сужено, ширина строки сохранена); новые планы по умолчанию
    в пуле; имя плана автоподставляется из имени предмета (редактируемо);
    при Save → set_plan_active;
  - загрузка сохранённого T2-плана восстанавливает инвент-блок из
    plan_invention: T1 BPC-запись (резолвится по предмету), Decryptor;
    цены ранов (Invention/T2) грузятся из run_costs (свойства предметов);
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
  try/except — сбой пула не роняет список планов. Строки планов:
  Qty/ME/BPC Runs из resolve_plan_volume (единый источник — числа
  редактора; T2 показывает параметры виртуального BPC; невычислимый
  инвент → «—»). Карточка инвента: «invention runs / invention cost»
  (invention_cost = attempt_cost × attempts — реальные траты).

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

    1. python scripts/setup_sql.py          # Пересоздаёт три БД (Main/SDE/Market);
                                            #   пользовательские данные Main теряются
    2. python scripts/setup_staticdata.py   # → SDE.sqlite
    3. python scripts/setup_marketdata.py   # → Market.sqlite
    4. python scripts/setup_icons.py        # опционально
    5. python -m pytest tests/ -v           # smoke core-логики (все тесты зелёные)
    6. python main.py                       # GUI + отладочная панель

ВАЖНО: setup_sql пересоздаёт ВСЕ три БД — после него обязательны шаги 2 и 3,
иначе поиск «пустой». Главная ценность разделения: перезапуск
setup_staticdata / setup_marketdata ОТДЕЛЬНО от setup_sql НЕ трогает
Main.sqlite — планы / BPC / run_costs / настройки остаются живы.

## 9. Известные ограничения

Полный список граблей и решений — `development.md` §5 (канонический дом;
читать перед правками).

Архитектурные ограничения верхнего уровня (не грабли, а осознанные рамки):

- Время производства — только по корневому чертежу (`time_seconds` в
  себестоимость не входит).
- Стратегия компонентов выведена (18.12.2026): производство = план;
  сворачивание/разворачивание дерева — визуальное (см. 4.4).
- `cost_bpc` аддитивно включает `bpc_cost` компонентных BPC (без налога);
  разбивка `attempt_cost` инвента — поля в `VirtualT2BPC` / `ProfitReport`.
- Перебор при неполном заполнении джобы (и остаток T1 BPC после floor) —
  «в никуда», консервативно осознанно.
- Декрипторы захардкожены в `setup_sql`; защита — тест-эталон + будущий
  SDE-импорт.

Детали `base_cost→bpc_cost`, «1 БПЦ на предмет», ATTACH read-only,
published-фильтра, ME/TE-гардов реакций и др. — `development.md` §5.

## 10. Дорожная карта (фазы)

Полная карта фаз, решения и Known Issues — docs/development.md (§3, §5).
Кратко: Global-tree → чистка → миграция в новый GUI (`src/gui_flat/`) —
ЗАВЕРШЕНА 18.12.2026 (фаза 9; остаток — отложенные пункты 9_New_gui.md).
