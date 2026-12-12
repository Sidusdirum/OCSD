# OCSD: план и статус рефакторинга

Документ фиксирует переход от старой схемы (production_scenarios, user_bpc,
scenario_*) к новой модели (blueprint, production_plan, plan_strategy,
plan_invention, production_job_costs, app_settings), а также текущий статус
работ, принятые решения и Known Issues.

Обновлён: декабрь 2026, третий проход — закрыты шаги 2–4 roadmap
(update_production_plan, остаток PlanEditor, Overview → PoolReport), введён
ЕДИНЫЙ ИСТОЧНИК ОБЪЁМА derive_plan_volume (PlanVolume) для редактора/profit/
агрегатора; приведены к актуальности устаревшие тесты (per-unit цены дерева,
typeid декриптора в test_profit).

---

## 0. Принципы

- Работаем только с нашими БД. SDE читается только на этапе импорта.
- Без трекинга. Только расчёт: «что получу, если произведу N, и сколько это стоит».
- BPC всегда исполняется ЦЕЛИКОМ: объём задаётся run_count (числом полных
  запусков), partial-объёмы не дробятся.
- Объём/попытки/jobs_root выводятся ТОЛЬКО через invention.derive_plan_volume
  (единый источник; см. §2 и ocsd.md 4.7.2). Самостоятельный пересчёт в
  потребителях запрещён.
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

Справочники: item_categories (category_id, name), item_groups
(group_id, category_id, name), items (typeid, name_en, name_ru, group_id),
regions, solar_systems. Иерархия items → group → category НАПОЛНЕНА и
проверена (48 категорий / 1611 групп / все items привязаны) — может
использоваться для классификации (см. roadmap, большой этап).
SDE: blueprints, blueprint_activities (activity TEXT: manufacturing/copying/
invention/reaction), blueprint_materials, blueprint_products (probability там же).
Служебное: decryptors (8 декрипторов зашиты в setup_sql; см. Known Issues),
price_snapshots.

Пользовательское:
- blueprint (PK: bp_typeid + kind ∈ bpo/bpc/reaction): me, te, max_runs,
  source, base_cost, quantity. БЕЗ job_cost_per_run (вынесено в 7.5 ниже).
- invention_skills (t1_bp_typeid → skill_bonus) — заполняется вручную;
- app_settings (одна строка id=1: sales_tax_percent, broker_fee_percent);
- production_plan (label UNIQUE, product_typeid, RUN_COUNT,
  blueprint_bp_typeid + blueprint_kind, activity ∈ manufacturing/reaction,
  is_active — «в пуле»). ПОЛЯ total_product_qty БОЛЬШЕ НЕТ — объём
  вычисляется: run_count × runs_per_copy × product_quantity (через
  derive_plan_volume).
  ВНИМАНИЕ: для T2-планов run_count означает ПОЛНЫЕ ЗАПУСКИ T1 BPC
  (источника инвента), а не запуски T2 — см. §6.
- plan_strategy (plan_id, typeid, produce_self);
- plan_invention (1:1 с планом: t1_bp_typeid, t1_bpc_runs,
  t1_invention_job_cost_per_run, t2_manufacturing_job_cost_per_run,
  datacore a/b, decryptor_typeid, t2_bp_typeid, t2_product_typeid).
  ПРИМЕЧАНИЕ: id конкретного пользовательского T1 BPC не хранится; при
  загрузке T2-плана T1 BPC подбирается по runs-per-copy. Возможная колонка
  t1_bpc_id — отложено (см. Known Issues).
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
прогоном setup_staticdata/setup_marketdata. Декрипторы перезалиты эталонными
данными (см. Known Issues 11).

### ✅ Шаг 2. db_manager.py
- CRUD blueprint (БЕЗ job_cost_per_run); delete с проверкой ссылок
  (find_blueprint_references; force=True обходит);
- get_reaction_products_for_materials — обратный поиск reactions,
  ПРОИЗВОДЯЩИЕ материал (по product_typeid); по строке на пару
  «сырьё-продукт»;
- пул: set_plan_active / get_pool_plans; legacy set_active_plan помечен;
- create_production_plan(label, product_typeid, run_count, bp_typeid,
  kind, activity) — валидация run_count >= 1;
- секция 7.5: get_job_cost / set_job_cost / list_job_costs
  (location_key='default');
- PRAGMA foreign_keys = ON + commit в get_connection; __getattr__-страховка.

### ✅ Шаг 3. src/core/invention.py
- Чистые функции compute_invention_chance / compute_virtual_t2_bpc;
- шанс аддитивный (предварительный): clamp((base + skill), 0, 1) × dec_mult;
- chance ≤ 0 → ValueError (English message);
- VirtualT2BPC: runs/me(2+)/te(4+), expected_cost + per_run; lru_cache
  декрипторов;
- derive_plan_volume / PlanVolume — ЕДИНЫЙ ИСТОЧНИК ОБЪЁМА (см. §2 «Единый
  источник объёма» ниже).

### ✅ Шаг 4. tree_builder.py (per-node модель)
- Узел: me/max_runs из blueprint(bpc) или дефолты; pq/has_me из SDE;
- per_job ребёнка от параметров родителя; jobs узла — от своих параметров;
- EVE-исключение: компоненты с базовым количеством 1 за ран НЕ сокращаются
  ME (проверено на Mobile Tractor Unit, ME 10);
- корень вне дерева; jobs_root принимает jobs_root_override (run_count плана)
  или fallback ceil(total/(runs×pq));
- реакции: узлы activity='reaction', сырьё масштабируется на фактический
  выход (raw_per_unit × qty, ceil на per_job);
- цены узлов: buy/sell/produce — ЗА ОДНУ ЕДИНИЦУ компонента (display);
- узлы НЕ несут cost — стоимость ищется в profit по typeid предмета;
- apply_scenario (legacy) сохранён; EVE-исключения МЕ в нём НЕТ
  (transitional-слой, удаляется на чистке).

### ✅ Шаг 5/5b/5c. profit.py
- job_cost_per_job — override корня (live-calc); иначе get_job_cost(предмет);
- cost_jobs = job_cost × jobs_root + Σ nodes(job_cost(продукт узла) ×
  jobs_node) — множитель ЧИСЛО ДЖОБОВ (цена job включает все раны джобы);
- root jobs из plan.run_count (приоритет) или fallback;
- bpc_shortage = actual_runs_root − quantity×max_runs (WARNING в лог);
- инвент: calculate_invention_cost; ошибка → invention_error;
  ЯВНЫЕ live-параметры инвента (invention_params, invention_total_attempts)
  имеют приоритет над данными сохранённого плана — редактор считает до Save;
- plan_volume (из derive_plan_volume) — АВТОРИТЕТНЫЙ объём: при наличии
  переопределяет total_product_qty / eff_bpc_runs / eff_is_invention /
  jobs_root / invention attempts; без него работает прежний путь;
- BPC cost инвент-плана = expected_cost × ВСЕ попытки (сгоревшие тоже);
- reaction-узлы не участвуют в закупках (покупается сырьё);
- taxes из app_settings; логирование report #N + DONE-строка.

### ✅ Шаг 6. aggregate.py
- aggregate_active_plans: get_pool_plans; объём плана через derive_plan_volume
  (_plan_context) — invention-aware; _build_plan_tree передаёт
  jobs_root_override; _root_jobs/_node_jobs берут цену через get_job_cost;
  PoolReport: суммы, purchases, inventions (attempts/cost/datacores),
  jobs по активностям, per-plan reports; margin из сумм;
- инвент-планы: объём = полный выпуск инвента (t2_bpcs × runs × pq);
  датакоры и декриптор добавляются в purchases (по max_buy_price);
- невычислимый инвент (virtual=None) / нулевой объём — план пропускается
  с WARNING (без тихого нуля стоимости).

### ✅ Шаг 7. blueprints.py
Сервисный слой GUI: list/create/update/delete чертежей (+ детали), проверка
ссылок при удалении; create_plan/create_t2_plan_with_invention (run_count в
сигнатуре); pool-переключатели; удаление плана.

### ✅ Реакции: решение зафиксировано — см. §5.

### ✅ Отладка и редактор планов (GUI)
- debug_console.py + интеграция в main_window/main (панель внизу, свёрнута,
  уровень DEBUG, report #N);
- единое поле выбора BPC: в T2-режиме это комбо T1 BPC (источник инвента);
  автодетект T2 по продукту (get_invention_info_for_t2_product);
- блок Invent (T2): Decryptor + живое превью (chance / виртуальный BPC
  runs/ME/TE / попытки / ожидаемая стоимость);
- поля формы: Run count → «Invention run count», Job cost → «T2 job cost»,
  новое поле «Invention job cost» (дефолт из production_job_costs T1-
  предмета; пишется в plan_invention.t1_invention_job_cost_per_run);
- производство и дерево T2 считаются от ВИРТУАЛЬНОГО T2 BPC (runs/ME из
  результата инвента); объём = floor(попытки × chance) T2 BPC × runs × pq;
- Save T2-плана через create_t2_plan_with_invention (полный набор ключей
  plan_invention, включая datacores a/b из SDE);
- инвент-инпуты (датакоры + декриптор) показываются в виде display-only
  узлов дерева (qty = на попытку × все попытки); В расчёт profit НЕ входят
  (уже включены в BPC cost через attempt_cost);
- дерево перестраивается при изменении Run count/BPC/decryptor (сигнатура
  параметров); состояние свёрнутости ветвей переживает перестроения;
- правая часть страницы — единая QScrollArea; дерево без собственного
  скроллбара (высота по числу видимых строк);
- колонки цен дерева — ЗА ОДНУ ЕДИНИЦУ (display-only).

### ✅ Шаг 2 (roadmap). update_production_plan (db_manager.py + tests)
- update_production_plan(plan_id, **fields): частичное обновление плана по
  whitelist {label, product_typeid, run_count, blueprint_bp_typeid,
  blueprint_kind, activity, is_active};
- неизвестное поле / пустой вызов / пустое значение → ValueError;
- нет плана с id → KeyError; дубликат label (IntegrityError) → ValueError;
- атомарность: валидация всей пачки до UPDATE;
- тесты: tests/test_db_manager_step3.py (14 тестов).

### ✅ Шаг 3 (roadmap). Остаток PlanEditor
- восстановление инвент-блока T2-плана при загрузке из plan_invention
  (T1 BPC по runs-per-copy, Decryptor, Invention/T2 job cost);
- пул-переключатель: чекбокс «Include in pool» в строке с именем плана →
  set_plan_active при Save;
- сброс состояния при смене продукта (current_scenario_id=None → Save создаёт
  новый план, а не перезатирает открытый);
- фикс стратегии: обход ВСЕХ корней (не только [0]); свёрнутая внешняя ветвь
  переживает перезагрузку;
- Save T1-плана теперь пишет local_strategy (set_component_strategy) —
  симметрично T2-ветке.

### ✅ Шаг 4 (roadmap). Overview → PoolReport
- overview.py рендерит aggregate_active_plans(): карточки сводки пула,
  закупок, инвентов, работ; per-plan profit в строках активных планов;
- агрегация обёрнута в try/except — сбой пула не роняет список планов;
- клик по имени плана по-прежнему открывает редактор.

### ✅ Единый источник объёма: derive_plan_volume (PlanVolume)
- invention.derive_plan_volume(...) → PlanVolume (is_invention, run_count,
  product_quantity, runs_per_copy, me, attempts, t2_bpcs, total_items,
  jobs_root, virtual, success_chance);
- редактор (_plan_volume), profit (plan_volume=) и aggregate (_plan_context)
  используют его — числа «редактор ↔ овервью» больше не могут разойтись;
- закрыл баг «T2-компоненты в овервью считались на 1 изделие»;
- тесты: tests/test_plan_volume.py.

### ✅ Шаг 5 (roadmap). Пулинг реакций в агрегации
- aggregate.py: после слияния планов _walk_reaction_nodes собирает
  потребность reaction-узлов по typeid продукта и их сырьё;
  _apply_reaction_pooling строит ОДИН батч на продукт (jobs = ceil(demand/pq)),
  неттит сырьё (та же физичная формула, что в tree_builder), вычитает per-plan
  вклад сырья из purchases и добавляет батч; дельта сырья + fee reaction-джобы
  (get_job_cost по продукту реакции, по умолчанию 0) корректируют
  cost_total/profit пула;
- PoolReport.reactions (PoolReaction: demand_qty/jobs/raw_materials), джобы
  'reaction' в pool.jobs; per-plan отчёты не трогаются;
- выбор рецепта при нескольких BP на продукт — reactions[0] (гард §5, как в
  tree_builder); тесты: tests/test_aggregate_reactions.py (4 теста);
- статус: реализовано, полный прогон зелёный (114); ожидает приёмку.

### ✅ Настройки и бонусы (краткосрочная задача, вне roadmap)
- app_settings: + structure_me_bonus_t1/upwell/t2/drones и
  skills_implants_invention_bonus (всё в %); редактирование через страницу Settings;
- production_plan: + structure_me_bonus_key ('none'/'t1_ships'/'upwell'/'t2_ships'/
  'drones_ammo') — свойство плана; проценты резолвятся из app_settings при
  расчёте (будущая автоматизация категории подставит тот же ключ — без
  переписывания расчётов);
- tree_builder: параметр structure_me_bonus — применяется ПОСЛЕ ME BPC и только
  к материалам корневого продукта (множительно); EVE-исключение base==1
  покрывает и бонус (ожидает живой верификации); per-node ME — отдельная
  следующая история;
- invention: chance использует глобальный бонус (app_settings, % → доля),
  формула МУЛЬТИПЛИКАТИВНАЯ base × (1 + skills) × dec_mult (живая сверка
  34% × 1.433 × 1.5 = 73.1% — совпало с экраном игры); таблица
  invention_skills пока НЕ читается (будущая детализация, защита от
  двойного счёта); явный параметр skill_bonus (live-calc) имеет приоритет;
- GUI: страница Settings (внизу сайдбара) + комбобокс «Structure ME bonus»
  в редакторе (сохранение/загрузка плана);
- тесты: tests/test_structure_bonus.py (11 тестов); полный прогон зелёный (125);
- ВНИМАНИЕ: схема БД изменилась — нужен повторный прогон setup_sql →
  setup_staticdata → setup_marketdata на живой БД.

### ✅ Модель налогов + Production economy + стандартилизация палитры
- Налоги: broker_fee берётся с рыночных закупок (материалы; датакоры +
  декриптор инвента внутри attempt_cost × (1 + broker_fee)); sales_tax +
  broker_fee — с продажи (как раньше); job costs и BPC base_cost без налога
  (не рыночные сделки); ProfitReport: broker_fee_purchase_isk /
  broker_fee_sales_isk / sales_tax_isk;
- Блок Production economy (редактор): Sell price (gross) + строки налогов
  (8pt italic, зелёный/красный тёмный акцент), Materials (buy price) +
  broker fee закупок, BPC/Job costs, PROFIT (маржа %); строка Invention убрана;
- Палитра: AccentColorBlueLight → AccentColorBlue_light (опечатку поправил
  пользователь), добавлены TextMuted, AccentColorMint/_dark/_light;
  overview: github-цвета заменены палитрой, мёртвая ссылка на старое имя
  убрана (иначе KeyError);
- Типографика: классы QSS (PageTitle/CardTitle/HintText/InfoText/InfoTitle/
  EcoStats/PlaceholderText/ScenarioLink/ScenarioRow/#ProductCard/Separator),
  QScrollArea прозрачный глобально; хардкод-hex убран из scenario_editor,
  overview, settings_page, new_bpc (debug_console осознанно не тронут);
- Тесты приведены к новой эталонной математике налогов (test_profit,
  test_aggregate, test_aggregate_reactions); полный прогон зелёный (125);
- Smoke: offscreen-сборка MainWindow + переключение страниц — OK;
- Финальная верстка economy: правая часть — две колонки «лейблы | числа»
  (обе вправо), tax-строки разбиты на название + сумму в своих колонках;
  цвета строк: Sell — зелёный, Materials — красный, BPC — синий,
  Job costs — оранжевый; конвенция цветов зафиксирована в ocsd.md §6;
- Живая приёмка (пользователь): формула шанса инвента (73.1%) и ME-бонусы
  подтверждены; расхождение налогов с игрой объяснено округлением
  exibition-процентов (истинная ставка sales ≈3.375%, broker ≈1.2462% —
  игра показывает округлённые), формула точна (ставка × цена), расхождение
  признано незначительным; ставки в UI — формат :g (точная);
- Полный прогон тестов на момент закрытия дня: 125 passed.

### 🔄 Остаток фазы I — см. Roadmap §9 (следующий шаг: 6, экран Blueprints).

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
EVE exception: при base == 1 и me > 0 пер-джобное количество = max_runs
(ME не сокращает компоненты с базовым количеством 1 за ран; проверено на
Mobile Tractor Unit, ME 10: Wetware Mainframe и Small Tractor Beam I —
полное количество).
qty ребёнка     = per_job × jobs_parent
реакция: raw_per_unit = recipe_base/r_pq; raw_need = per_unit × qty;
raw_per_job = ceil(raw_need/jobs)

Инвент:
chance = clamp(base × (1 + skills_bonus) × dec_mult, 0, 1)  # multiplicative
attempt_cost = t1_job + Σ(dc×price) + decryptor_price
expected_cost = attempt_cost/chance
cost_bpc = expected_cost × attempts

Деньги:
revenue_net = total_items × unit × (1 − tax − broker)/100
profit = revenue_net − (materials + bpc + jobs)
margin = profit/revenue_net × 100

Себестоимость сырья (display):
unit_cost(leaf) = max_buy_price
unit_cost(produced) = Σ(unit_cost(child)×child.qty_per_run)/pq
produce_price = unit_cost   (за одну единицу; ME не учитывается)

Модель объёма — ЕДИНЫЙ ИСТОЧНИК derive_plan_volume (см. §6 и ocsd.md 4.7.2):
T1:  total_items = run_count × runs_per_copy × pq;  jobs_root = run_count
T2:  attempts    = run_count × t1_bpc_runs
t2_bpcs     = floor(attempts × chance)          # консервативно
total_items = t2_bpcs × virtual_runs × pq
jobs_root   = t2_bpcs
cost_bpc    = expected_cost × attempts          # все попытки, сгоревшие тоже
virtual runs/me/te = t2_runs(SDE) + decryptor-модификаторы
(me = max(0, 2+mod), te = max(0, 4+mod)); именно они управляют
производственным деревом T2.

---

## 4. Известные решения и компромиссы

1. Объём плана — только run_count (вариант B). total_product_qty удалён из
   схемы; consumers вычисляют его. Перебор неполной джобы остаётся «в никуда»
   (без трекинга) — осознанно. Для T2-планов остаток ёмкости T1 BPC после
   floor(t2_bpcs) — тот же принцип (консервативная оценка маржи).
2. Job cost = цена полного запуска (вариант Y, утверждён). Аргумент: SCC/
   installation fee берутся за инсталляцию независимо от числа ранов.
   «Цена рана» — производная, не хранится.
3. production_job_costs keyed by (product, location_key='default') — вариант C:
   цена живёт дольше планов, SCC-ready (location_key под системы/регионы).
4. Инвент — параметр плана, не узел дерева. Детализация для Overview есть
   (chance/attempts/expected_cost + datacores в PoolInvention); разбивка
   attempt_cost на компоненты (в т.ч. строка «Invention job costs») — шаг 9.
5. Реакции не рекурсятся вглубь (сырьё — листья); реакция разворачивается
   per-item внутри каждого плана — transitional, см. решение §5. Реакция-корень:
   расчёт фактически Broken (пустое дерево), требует починки перед GUI-шагом.
6. cost_bpc: только корневой BPC. Сквозной учёт base_cost компонентов отложен;
   флаг included признан костылём — вернуться к обсуждению: политика учёта
   vs типизация затрат.
7. ME корня берётся из формы (ME выбранного BPC) — корректно, т.к. BPC и есть
   чертёж корневого продукта. Для T2 — ME виртуального BPC.
8. Метки BPC формируются из данных (без колонки label); редактируемый label —
   на GUI-шаге.
9. Статусы планов удалены из схемы ('planned' в compat-слое).
10. Совместимый слой bpc_management живёт до финального GUI-шага.
11. Данные справочников сейчас хардкод в setup_sql (декрипторы — инцидент,
    см. Known Issues 11). Цель — импорт из SDE: большой этап ПОСЛЕ
    рефакторинга (roadmap, фаза II).
12. Объём/попытки/jobs_root выводятся ТОЛЬКО через derive_plan_volume
    (вариант A, принят). Единый источник для редактора/profit/агрегатора;
    продублированный пересчёт в потребителях удалён. Это архитектурное
    правило, а не разовая правка.

---

## 5. Реакции: пер-айтем vs пулинг (решение от 2026-12-10)

### Проблема

Сейчас реакция разворачивается внутри дерева каждого производимого
продукта отдельно (tree_builder, ветка activity == 'reaction'). Это даёт
три расхождения с реальностью:

1. Дублирование реакционных цепочек между планами: aggregate_active_plans
   строит независимое дерево на каждый план и суммирует закупки post-hoc
   грубым сложением по typeid, без неттинга. Один и тот же интермедиат,
   нужный двум планам, покупается дважды — систематическая экономическая
   ошибка агрегации.
2. Размер партии реакции не отражает реальность: каждый материал получает
   свой узел реакции с jobs = ceil(qty/pq), тогда как в реальности реакция
   запускается одним оптовым запуском на весь пул (или больше).
3. Нет межслоёвой синергии: топливо, рефайн льда/руды, bye-products и общие
   интермедиаты между планами не учитываются нигде.

### Текущая степень искажения (важно!)

Искажение пока КОЛИЧЕСТВЕННОЕ, а не финансовое: реакция-узлы не получают
job cost (_calc_node_job_costs требует has_own_bp; в aggregate то же
условие), т.е. fee джобы реакций сегодня вообще не начисляется. Ошибка
проявляется в ceil-артефактах партий и в завышенных закупках сырья при
агрегации. Как только появятся fee для реакций (production_job_costs уже
привязан к typeid — таблица достаточна), дробление партий станет прямой
денежной ошибкой. Тем более это коснётся топлива и рефайна.

### Решение

1. Фокус текущего этапа НЕ меняется: живая верификация математики T1/T2
   (выполнена — см. §2). Реакционная ветка заморожена.
2. Архитектурная готовность подтверждена: вся реакционная логика изолирована
   в одном elif-блоке tree_builder (activity == 'reaction') плюс два правила
   сбора закупок; слои лягут на существующее поле activity без изменения
   схемы БД. T1/T2-путь почти не пересекается с реакционным кодом.
3. Целевая модель (отложено): пулинг реакций поверх плана (неттинг
   потребности активных планов против выпуска reaction-планов), затем
   полноценные слои (реакции / рефайн / топливо) и только при оставшейся
   боли — таблица склада. Промежуточный шаг — пункт 5 roadmap (§9).
4. Складская семантика (кто потребляет остаток раньше, распределение
   дефицита, себестоимость потребления запасов) — продуктовый дизайн уровня
   «шаг про BPC-стоимости», а не рефакторинг.

### Гарды на период заморозки

Если во время report #N наткнёмся на — чинить сразу, дёшево:

- реакция-узел наследует has_me родителя вместо жёсткого 0 (расхождение
  docstring и кода);
- рассинхрон множителя джобов между profit (jobs_needed) и aggregate
  (actual_runs);
- build_scenario_tree для reaction-корня возвращает пустое дерево — блокер
  шага «Реакции как корень»;
- выбор варианта реакции: молча берётся reactions[0]; при появлении
  нескольких BP на реакцию нужен явный выбор рецепта.

---

## 6. T2 и инвент в редакторе (модель v0, декабрь 2026)

### Семантика формы (T2-режим)

- Единое поле «T1 BPC» — единственный выбор чертежа; это источник инвента.
- «Invention run count» = полные запуски T1 BPC (каждый запуск =
  t1_bpc.max_runs инвент-попыток).
- «T2 job cost» = цена полного производственного джоба T2-предмета
  (прежнее Job cost).
- «Invention job cost» = цена одного инвент-джоба; дефолт из
  production_job_costs T1-предмета; редактируется; сохраняется в
  plan_invention.t1_invention_job_cost_per_run; входит в attempt_cost.
- Decryptor выбирается в инвент-блоке; его модификаторы меняют виртуальный
  T2 BPC (runs/me/te) и шанс.

### Модель расчёта

attempts = run_count × t1_bpc.max_runs;
t2_bpcs = floor(attempts × chance) — консервативно («лучше увидеть меньшую
маржу»); весь объём производства (дерево, материалы, выручка) считается на
все полученные T2 BPC; BPC cost = expected_cost × attempts (все попытки,
сгоревшие тоже). Виртуальный T2 BPC (runs/me/te) — единственный источник
параметров производственного дерева.

Всё это инкапсулировано в derive_plan_volume (PlanVolume) — единый источник
для редактора, profit.py и aggregate.py (см. §2 и ocsd.md 4.7.2).

### Закрытые пробелы v0 (декабрь 2026)

- ✅ load_scenario восстанавливает T1 BPC/decryptor/invent-блок сохранённого
  T2-плана из plan_invention (T1 BPC подбирается по runs-per-copy);
- ✅ update_production_plan закрыт — Save обновляет, а не только создаёт;
- ✅ Save T2-плана при повторном сохранении обновляет существующий план
  (раньше падал на UNIQUE label).

### Остаётся (осознанно)

- создание нового T1 BPC через комбо не автоселектит копию;
- «Invention job costs» отдельной строкой в саммари не выводится (решение:
  войти в шаг 9 «Инвент-детализация» как часть разбивки attempt_cost);
- id конкретного T1 BPC не хранится (подбор по runs-per-copy).

---

## 7. Known Issues / грабли (важно!)

1. Направление get_reaction_products_for_materials: ищем реакции,
   ПРОИЗВОДЯЩИЕ материал (product_typeid), а не использующие его как сырьё.
2. _collect_purchased_items: reaction-узлы (produce=True, has_own_bp=False)
   НЕ в закупку — иначе двойной учёт (ловился на Gila: +754k ISK).
3. Partial output reactions: ceil(jobs) даёт выход больше нужного; сырьё
   масштабируется через raw_per_unit × qty; дробные расхода округляются
   вверх до целых штук — физично, не баг.
4. assert → ValueError в apply_scenario/build_scenario_tree (assert отключается
   под python -O).
5. Commit в get_connection: пишущие операции коммитятся в контекст-менеджере.
6. upsert_blueprint затирает необязательные поля дефолтами — передавать
   optional параметры явно (баг со стиранием base_cost при Save сценария
   исправлен; create_scenario вообще не трогает существующую копию).
7. Сообщения ошибок core — English (тесты ловят "chance" в invention_error).
8. Semantics of Job cost: множитель cost_jobs — ЧИСЛО ДЖОБОВ, не ранов
   (была двухдневная путаница X/Y; зафиксировано Y).
9. Qt-слоты глотают исключения: все GUI-обработчики логируют ([editor] ...)
   и оборачивают try/except — иначе «молча не работает».
10. setup_sql дропает ВСЕ таблицы (включая справочники/SDE): после
    пересоздания схемы обязательны setup_staticdata + setup_marketdata,
    иначе «пустой» поиск.
11. ИНЦИДЕНТ ДЕКРИПТОРОВ (закрыт): таблица decryptors в setup_sql была
    заполнена с перепутанными name↔typeid (симптомы: при выборе Parity в
    дереве Symmetry и его цена — потому что цены тянутся по typeid из
    market-снапшота, а параметры соответствовали имени строки). Починено
    эталонным набором (Parity=34204, Symmetry=34206 и т.д., пользователь
    подтвердил). Урок: хардкод справочников без первоисточника опасен;
    защита — тест-эталон + SDE-импорт (roadmap, фаза II).
12. Legacy apply_scenario не содержит EVE-исключения ME (база 1) — только
    новая per-node модель; layer удалится на чистке.
13. Синтаксические ошибки при ручных правках файлов ассистентами: присылать
    файлы ЦЕЛИКОМ и прогонять сразу — процессуальное правило.
14. Устаревшие тесты (исправлено декабрь 2026): 4 теста test_tree_builder
    ожидали цены узлов ЗА ВСЁ КОЛИЧЕСТВО, тогда как код/доки — ЗА ЕДИНИЦУ
    (per-unit, «по просьбе юзера»); test_profit::test_profit_invention_with_decryptor
    использовал decryptor_typeid=34201 (Accelerant, mult 1.2) вместо 34203
    (Augmentation, mult 0.6) — числа не сходились. Тесты приведены к
    эталонной семантике. Урок: при расхождении кода и теста сверяться с
    доками/эталоном, а не «подгонять» код.

---

## 8. Тесты

python -m pytest tests/ -v — ожидается всё зелёное (~105 тестов).
Файлы: test_db_manager, test_db_manager_step2, test_db_manager_step3,
test_invention, test_plan_volume, test_tree_builder, test_tree_builder_nodes,
test_profit, test_aggregate, test_blueprints, test_bpc_management,
test_job_costs, test_debug_console.
Ручная проверка: main.py → отладочная панель (DEBUG) → создать план →
цепочка tree build → report #N → DONE. Логи кидаются разработчику для сверки.
Живая верификация декабрь 2026: T1 (Mobile Tractor Unit — ME exception;
капитальные корабли) и T2 (LCFDE II — инвент/декриптор/объёмы) подтверждены.

Предлагаемое дополнение: тесты-эталоны справочников (decryptors: ровно 8 пар
typeid↔name из эталона, typeid существуют в items; иерархия items→groups→
categories непустая) — ловит рассинхрон данных автоматически.

---

## 9. Roadmap

### Фаза I (текущий рефакторинг)

1. ✅ Верификация ядра на живых данных (T1/T2 планы, сверка report #N) —
   ВЫПОЛНЕНО декабрь 2026; продолжается точечно по мере находок.
2. ✅ update_production_plan(plan_id, **fields) в db_manager (+ тесты):
   полное обновление плана (run_count, label, BPC-привязка), чтобы Save
   обновлял, а не только создавал. Тесты: test_db_manager_step3.py.
3. ✅ Остаток полного PlanEditor: восстановление инвент-блока T2-плана из
   plan_invention при загрузке; пул-переключатель (set_plan_active); фиксы
   known bugs (сброс состояния при смене продукта, обход всех корней в
   стратегии, запись стратегии в T1-ветке Save).
4. ✅ Overview → PoolReport: рендер aggregate_active_plans (сводка пула +
   секции purchases/inventions/jobs + per-plan profit в строках планов).
5. ✅ Пулинг реакций в агрегации (без склада): собрать потребность всех
   reaction-узлов активных планов по typeid продукта реакции, построить ОДИН
   общий запуск на пул (qty = сумма, jobs = ceil(total/pq)), сырьё таких
   реакций неттить между планами перед расчётом закупок; учесть в PoolReport.
   Ловит основную часть экономической ошибки агрегации (двойной учёт сырья)
   без изменения структуры деревьев и без таблицы склада. Мотивация — §5.
   Реализовано (aggregate.py + tests/test_aggregate_reactions.py); ждёт приёмки.
6. ← СЛЕДУЮЩИЙ. Экран Blueprints (bpsm.*) + редактируемый label BPC.
7. Чистка: удалить compat-слой bpc_management, legacy set_active_plan,
   console_ui, apply_scenario; проверить отсутствие обращений к старым именам.
8. Реакции как корень плана: сначала починить расчёт (сейчас даёт пустое
   дерево — см. гарды §5), затем UI выбора reaction-чертежа.
9. Инвент-детализация: разбивка attempt_cost (invention job cost / датакоры /
   декриптор) в ProfitReport и PoolInvention; сюда же — строка «Invention
   job costs» в саммари (решение §6).
10. Сквозной учёт BPC-стоимостей (design discussion: политика учёта vs
    типизация затрат).
11. Финальные документы: актуализировать этот файл и ocsd.md после каждого
    пункта.

### Фаза II (большой этап после рефакторинга)

A. Импорт SDE вместо хардкода справочников: decryptors (и др.) грузятся из
SDE-источника (typeid↔name из invTypes/items, эффекты инвента из
dgmTypeAttributes/dgmAttributeTypes: inventionPropabilityMultiplier /
inventionMaxRunModifier / inventionMEModifier / inventionTEModifier);
тесты-эталоны соответствия. Мотивация: инцидент Known Issues 11.
B. Классификация T2-компонентов через иерархию items → item_groups →
item_categories (наполнена, проверена): «Advanced components» и родственные
группы + изобретательские связи blueprint_products(activity='invention')
дают основание для слоя T2-компонентов (общее производство на пул, как
реакции в п.5). Открытые вопросы: metaLevel в items отсутствует (покроется
пунктом A); предметы-одновременно-продукты-и-компоненты.