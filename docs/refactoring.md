# OCSD: план и статус рефакторинга

Документ фиксирует переход от старой схемы (production_scenarios, user_bpc,
scenario_*) к новой модели (blueprint, production_plan, plan_strategy,
plan_invention, production_job_costs, app_settings), а также текущий статус
работ, принятые решения и Known Issues.

Обновлён: декабрь 2026 (после закрытия шагов 1–7 + infra + переработки
модели объёма и стоимости работ).

---

## 0. Принципы

- Работаем только с нашими БД. SDE читается только на этапе импорта.
- Без трекинга. Только расчёт: «что получу, если произведу N, и сколько это стоит».
- BPC всегда исполняется ЦЕЛИКОМ: объём задаётся run_count (числом полных
  запусков), partial-объёмы не дробятся.
- Инвент — параметр плана (plan_invention), НЕ узел дерева. Стоимость T2 BPC
  считается через calculate_invention_cost; для дочерних T2-компонентов
  инвент не строится.
- T2 определяется по наличию инвент-рецепта в blueprint_products (activity='invention').
- Одна версия BPC/BPO/reaction на (bp_typeid, kind).
- Параметры копии чертежа (me, te, max_runs, base_cost) — свойства записи
  blueprint; вводятся один раз в NewBPCDialog; код планов их не перезаписывает.
- Стоимость запуска работы — свойство ПРЕДМЕТА (production_job_costs),
  а не копии чертежа и не плана. Job cost = цена ОДНОГО ПОЛНОГО ЗАПУСКА.
- Учитываем product_quantity в jobs_needed и в объёме.
- facility_tax / scc_surcharge вшиты в стоимость запуска (location_key готов).
- quantity BPC — для будущих параллельных линий; сейчас влияет только на
  bpc_shortage.
- Налоги (sales tax / broker fee) — глобально из app_settings.
- Семантика is_active у плана: «план в пуле» (активных много). Legacy
  set_active_plan (единоличный) удалить на GUI-шаге.
- Логи ядра — на английском; ядро не знает о GUI (logging → DebugConsole).
- Никаких костылей: удалённые из схемы поля не дублируются «на всякий случай».

---

## 1. Текущая схема БД (кратко)

Справочники: item_categories, item_groups, items, regions, solar_systems.
SDE: blueprints, blueprint_activities (activity TEXT: manufacturing/copying/
invention/reaction), blueprint_materials, blueprint_products (probability там же).
Служебное: decryptors (8 декрипторов зашиты в setup_sql), price_snapshots.

Пользовательское:
- blueprint (PK: bp_typeid + kind ∈ bpo/bpc/reaction): me, te, max_runs,
  source, base_cost, quantity. БЕЗ job_cost_per_run (вынесено в 7.5 ниже).
- invention_skills (t1_bp_typeid → skill_bonus) — заполняется вручную;
- app_settings (одна строка id=1: sales_tax_percent, broker_fee_percent);
- production_plan (label UNIQUE, product_typeid, RUN_COUNT,
  blueprint_bp_typeid + blueprint_kind, activity ∈ manufacturing/reaction,
  is_active — «в пуле»). ПОЛЯ total_product_qty БОЛЬШЕ НЕТ - объём
  вычисляется: run_count × runs_per_copy × product_quantity.
- plan_strategy (plan_id, typeid, produce_self);
- plan_invention (1:1 с планом: t1_bp_typeid, t1_bpc_runs, job costs
  инвент-операций, datacores a/b, decryptor_typeid, t2_bp_typeid,
  t2_product_typeid);
- production_job_costs (product_typeid, location_key DEFAULT 'default',
  job_cost_per_run) — цена одного полного запуска работы по рецепту предмета.

Удалены (данные терялись осознанно, миграция не нужна):
user_bpc, bpc_sources, production_scenarios, scenario_components,
scenario_invention, а также total_product_qty из production_plan.

---

## 2. Статус шагов

### ✅ Шаг 1. Схема БД (scripts/setup_sql.py)
Финальная: новые таблицы + индексы; production_plan без total_product_qty,
с run_count; production_job_costs с location_key. Проверено тестами +
прогоном setup_staticdata/setup_marketdata.

### ✅ Шаг 2. db_manager.py
- CRUD blueprint (БЕЗ job_cost_per_run); delete с проверкой ссылок
  (find_blueprint_references; force=True обходит);
- get_reaction_products_for_materials - обратный поиск reactions,
  ПРОИЗВОДЯЩИХ материалы (по product_typeid); по строке на пару
  «сырьё-продукт»;
- пул: set_plan_active / get_pool_plans; legacy set_active_plan помечен;
- create_production_plan(label, product_typeid, run_count, bp_typeid,
  kind, activity) - валидация run_count >= 1;
- секция 7.5: get_job_cost / set_job_cost / list_job_costs
  (location_key='default');
- PRAGMA foreign_keys = ON + commit в get_connection; __getattr__-страховка.

### ✅ Шаг 3. src/core/invention.py
- Чистые функции compute_invention_chance / compute_virtual_t2_bpc;
- шанс аддитивный (предварительный): clamp((base + skill) ,0,1) × dec_mult;
- chance ≤ 0 → ValueError (English message);
- VirtualT2BPC: runs/me(2+)/te(4+), expected_cost + per_run; lru_cache
  декрипторов.

### ✅ Шаг 4. tree_builder.py (per-node модель)
- Узел: me/max_runs из blueprint(bpc) или дефолты; pq/has_me из SDE;
- per_job ребёнка от параметров родителя; jobs узла - от своих параметров;
- корень вне дерева; jobs_root принимает jobs_root_override (run_count плана)
  или fallback ceil(total/(runs×pq));
- реакции: узлы activity='reaction', сырьё масштабируется на фактический
  выход (raw_per_unit × qty, ceil на per_job);
- цены узлов: buy/sell/produce (нормализация produce на pq);
- узлы НЕ несут cost - стоимость ищется в profit по typeid предмета;
- apply_scenario (legacy) сохранён.

### ✅ Шаг 5/5b/5c. profit.py
- job_cost_per_job - override корня (live-calc); иначе get_job_cost(предмет);
- cost_jobs = job_cost × jobs_root + Σ nodes(job_cost(продукт узла) ×
  jobs_node) - МОЖИТЕЛЬ ЧИСЛО ДЖОБОВ (цена já включает все раны джобы);
- root jobs из plan.run_count (приоритет) или fallback;
- bpc_shortage = actual_runs_root − quantity×max_runs (WARNING в лог);
- инвент: calculate_invention_cost; ошибка → invention_error;
  invention_attempts = ceil(total/virtual_bpc.runs);
- reaction-узлы неаются в закупках (покупается сырьё);
- taxes из app_settings; логирование report #N + DONE-строка.

### ✅ Шаг 6. aggregate.py
- aggregate_active_plans: get_pool_plans; объём плана вычисляется
  (_plan_context: run_count × runs_per_copy × pq); _build_plan_tree передаёт
  jobs_root_override; _root_jobs/_node_jobs берут цену через get_job_cost;
  PoolReport: суммы, purchases, inventions (attempts/cost/datacores),
  jobs по активностям, per-plan reports; margin из сумм.

### ✅ Шаг 7. blueprints.py
Сервисный слой GUI: list/create/update/delete чертежей (+ детали), проверка
ссылок при удалении; create_plan/create_t2_plan_with_invention (run_count в
сигнатуре); pool-переключатели; удаление плана.

### ✅ Инфраструктура GUI/отладка
- debug_console.py + интеграция в main_window/main (панель внизу, свёрнута,
  уровень DEBUG, report #N);
- редактор планов: поиск с принудительным complete(), Run count + производная
  строка «items will be produced», Job cost (цена полного запуска), read-only
  Runs/ME из BPC, английские надписи, диагностика всех слотов ([editor] ...).

### 🔄 Шаги 8-11 (GUI-финализация) — см. Roadmap ниже.

---

## 3. Формулы (актуальная редакция)

Термины:
runs_per_copy   = blueprint.max_runs (ранов за полный запуск)
run_count       = production_plan.run_count (полных запусков)
job_cost        = production_job_costs.job_cost_per_run (ЦЕНА ПОЛНОГО ЗАПУСКА)
total_items     = run_count × runs_per_copy × product_quantity (вычисляется)

Джобы:
jobs_root = run_count                       # из плана (приоритет)
| ceil(total/(runs_per_copy×pq))  # fallback live-расчёта
jobs_node = ceil(qty_node / (node_max_runs × node_pq))
actual_runs_root = jobs_root × runs_per_copy
cost_jobs = job_cost(root) × jobs_root + Σ job_cost(продукт узла) × jobs_node
bpc_shortage = max(0, actual_runs_root − quantity × max_runs)

Объём и материалы:
per_job ребёнка = ceil(base × (1 − parent.me/100) × parent.max_runs)
qty ребёнка     = per_job × jobs_parent
реакция: raw_per_unit = recipe_base/r_pq; raw_need = per_unit × qty;
raw_per_job = ceil(raw_need/jobs)

Инвент:
chance = clamp(base + skill_bonus, 0, 1) × dec_mult      # preliminary
attempt_cost = t1_job + Σ(dc×price) + decryptor_price
expected_cost = attempt_cost/chance;  attempts = ceil(total/t2_runs)
cost_bpc = expected_cost × attempts

Деньги:
revenue_net = total_items × unit × (1 − tax − broker)/100
profit = revenue_net − (materials + bpc + jobs)
margin = profit/revenue_net × 100

Себестоимость сырья (display):
unit_cost(leaf) = max_buy_price
unit_cost(produced) = Σ(unit_cost(child)×child.qty_per_run)/pq
produce_price = unit_cost × qty   (ME не учитывается)

---

## 4. Известные решения и компромиссы

1. Объём плана - только run_count (вариант B). total_product_qty удалён из
   схемы; consumers вычисляют его. Перебор неполной джобы остаётся «в никуда»
   (без трекинга) - осознанно.
2. Job cost = цена полного запуска (вариант Y, утверждён). Аргумент: SCC/
   installation fee берутся за инсталляцию независимо от числа ранов.
   «Цена рана» - производная, не хранится.
3. production_job_costs keyed by (product, location_key='default') - вариант C:
   цена живёт дольше планов, SCC-ready (location_key под системы/регионы).
4. Инвент - параметр плана, не узел дерева. Детализация для Overview есть
   (chance/attempts/expected_cost + datacores в PoolInvention); разбивка
   attempt_cost на компоненты - возможное дополнение.
5. Реакции не рекурсятся вглубь (сырьё - листья). Реакция-корень: расчёт есть,
   UI - позже.
6. cost_bpc: только корневой BPC. Сквозной учёт base_cost компонентов отложен;
   флаг included признан костылём - дизайн вернуться к politics-in-settings
   или типизации затрат.
7. ME корня пока берётся из формы (ME выбранного BPC) - корректно, т.к.
   BPC и есть чертёж корневого продукта.
8. Метки BPC формируются из данных (без колонки label); редактируемый label -
   на GUI-шаге.
9. Статусы планов удалены из схемы ('planned' в compat-слое).
10. Совместимый слой bpc_management живёт до финального GUI-шага.

---

## 5. Known Issues / грабли (важно!)

1. Направление get_reaction_products_for_materials: ищем реакции,
   ПРОИЗВОДЯЩИЕ материал (product_typeid), а не использующие его как сырьё.
2. _collect_purchased_items: reaction-узлы (produce=True, has_own_bp=False)
   НЕ в закупку - иначе двойной учёт (ловился на Gila: +754k ISK).
3. Partial output reactions: ceil(jobs) даёт выход больше нужного; сырьё
   масштабируется через raw_per_unit × qty; дробные расхода (Oxy) округляются
   вверх до целых штук - физично, не баг.
4. assert → ValueError в apply_scenario/build_scenario_tree (assert отключается
   под python -O).
5. Commit в get_connection: пишущие операции коммитятся в контекст-менеджере.
6. upsert_blueprint затирает необязательные поля дефолтами - truyền optional
   параметры явно (баг со стиранием base_cost при Save сценария исправлен;
   create_scenario вообще не трогает существующую копию).
7. Сообщения ошибок core - English (тесты ловят "chance" в invention_error).
8. Semantics of Job cost: множитель cost_jobs - ЧИСЛО ДЖОБОВ, не ранов
   (была двухдневная путаница X/Y; зафиксировано Y).
9. Qt-слоты глотают исключения: все GUI-обработчики логируют ([editor] ...)
   и оборачивают try/except - иначе «молча не работает».
10. setup_sql дропает ВСЕ таблицы (включая справочники/SDE): после пересоздания
    схемы обязательны setup_staticdata + setup_marketdata, иначе «пустой» поиск.

---

## 6. Тесты

python -m pytest tests/ -v — expect all green (~90 tests).
Файлы: test_db_manager, test_db_manager_step2, test_invention,
test_tree_builder, test_tree_builder_nodes, test_profit, test_aggregate,
test_blueprints, test_bpc_management, test_job_costs, test_debug_console.
Ручная проверка: main.py → отладочная панель (DEBUG) → создать план →
цепочка tree build → report #N → DONE. Логи кидаются разработчику для сверки.

---

## 7. Roadmap (следующие шаги, по порядку)

1. Верификация ядра на живых данных через отладочную панель (T1/T2 планы,
   сверка report #N). ← ТЕКУЩИЙ ЭТАП
2. update_production_plan(plan_id, **fields) в db_manager (+ тесты):
   полное обновление плана (run_count, BPC-привязка), чтобы Save обновлял,
   а не только создавал.
3. Полный PlanEditor: T2 invent-блок (create_t2_plan_with_invention),
   обновление плана, пул-переключатель (set_plan_active), фиксы known bugs
   (сброс состояния при смене продукта, обход всех корней в стратегии).
4. Overview → PoolReport: рендер aggregate_active_plans (карточки продуктов +
   секции purchases/inventions/jobs).
5. Экран Blueprints (bpsm.*) + редактируемый label BPC (колонка или
   отдельная таблица - решить на этом шаге).
6. Чистка: удалить compat-слой bpc_management, legacy set_active_plan,
   console_ui; проверить отсутствие обращений к старым именам.
7. Реакции как корень плана: UI выбора reaction-чертежа + расчёт
   (сейчас схема и profit это поддерживают).
8. Инвент-детализация: разбивка attempt_cost (амортизация/dc/decryptor)
   в ProfitReport и PoolInvention.
9. Сквозной учёт BPC-стоимостей (design discussion: политика vs типы затрат).
10. Финальные文档ы: актуализировать этот файл и ocsd.md после каждого пункта.