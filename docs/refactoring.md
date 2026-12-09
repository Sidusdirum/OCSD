# OCSD: план и статус рефакторинга

Документ фиксирует переход от старой схемы (`production_scenarios`,
`user_bpc`, `scenario_*`) к новой модели (`blueprint`, `production_plan`,
`plan_strategy`, `plan_invention`, `app_settings`) — а также текущий статус
работ, принятые решения и Known Issues.

Обновлён: декабрь 2026 (после закрытия шагов 1–7 + infra).

---

## 0. Принципы

- Работаем только с нашими БД. SDE читается только на этапе импорта.
- Без трекинга. Только расчёт: «что получу, если произведу N, и сколько это стоит».
- Инвент — параметр плана (`plan_invention`), НЕ узел дерева. Стоимость T2 BPC
  считается через `calculate_invention_cost`; для дочерних T2-компонентов
  инвент не строится (они обычные производимые/покупаемые узлы).
- T2 определяется по наличию инвент-рецепта в `blueprint_products` (activity='invention').
- Одна версия BPC/BPO/reaction на `(bp_typeid, kind)`.
- Учитываем `product_quantity` в `jobs_needed`.
- ME/max_runs/job_cost_per_run дочерних узлов — из записи `blueprint` (kind='bpc')
  или дефолты (me=0, max_runs=1, job_cost=0).
- `quantity` BPC — для будущего расчёта параллельных линий; сейчас влияет только
  на `bpc_shortage` (capacity = quantity × max_runs), не на себестоимость.
- Налоги (sales tax / broker fee) — глобально из `app_settings` (дефолт 2.5 / 3.0).
- Семантика `is_active` у плана: **«план включён в пул»** — активных может быть много
  (пул = «завод»). Legacy-функция `set_active_plan` (единоличная) будет удалена
  на GUI-шаге.
- Логи ядра — на английском (GUI позже переводим на английский тоже).
- Ядро (core/db) не знает о GUI: логирование через стандартный `logging`
  (логгеры `ocsd.core.*`), отладочная панель — лишь один из handler'ов.

---

## 1. Текущая схема БД (кратко)

Справочники: `item_categories`, `item_groups`, `items`, `regions`, `solar_systems`.
SDE: `blueprints`, `blueprint_activities` (activity TEXT: manufacturing/copying/
invention/reaction), `blueprint_materials`, `blueprint_products` (probability там же).
Служебное: `decryptors` (8 декрипторов зашиты в setup_sql), `price_snapshots`.

Пользовательское:
- `blueprint` (PK: bp_typeid + kind ∈ bpo/bpc/reaction): me, te, max_runs, source,
  base_cost, job_cost_per_run, quantity — пользовательские параметры чертежа;
- `invention_skills` (t1_bp_typeid → skill_bonus) — заполняется вручную;
- `app_settings` (одна строка id=1: sales_tax_percent, broker_fee_percent);
- `production_plan` (label UNIQUE, product_typeid, total_product_qty,
  blueprint_bp_typeid + blueprint_kind, activity ∈ manufacturing/reaction,
  is_active — «в пуле»);
- `plan_strategy` (plan_id, typeid, produce_self);
- `plan_invention` (1:1 с планом: t1_bp_typeid, t1_bpc_runs, job costs,
  datacores a/b, decryptor_typeid, t2_bp_typeid, t2_product_typeid).

Удалены (данные терялись осознанно, миграция не нужна):
`user_bpc`, `bpc_sources`, `production_scenarios`, `scenario_components`,
`scenario_invention`.

---

## 2. Статус шагов

### ✅ Шаг 1. Схема БД (`scripts/setup_sql.py`)
Переписан: новые таблицы + индексы; старые — DROP IF EXISTS. `decryptors`
и справочники/SDE-таблицы без изменений. Проверено тестами + прогоном
setup_staticdata/setup_marketdata.

### ✅ Шаг 2. `db_manager.py` (v6)
- CRUD `blueprint` (+ `job_cost_per_run` в upsert/update);
- `delete_blueprint` с проверкой ссылок (`find_blueprint_references`: планы +
  инвенты; `force=True` обходит);
- `get_reaction_products_for_materials(material_typeids)` — обратный поиск
  реакций, ПРОИЗВОДЯЩИХ переданные материалы (важно: направление — по
  `blueprint_products.product_typeid`, а не материалов!);
- пул: `set_plan_active(plan_id, active)`, `get_pool_plans()`;
  legacy `set_active_plan` (единоличный) помечен, удалить на GUI-шаге;
- совместимый слой старых user_bpc-имён поверх `blueprint` (id BPC = bp_typeid);
- `PRAGMA foreign_keys = ON` + commit в контекст-менеджере `get_connection`;
- `__getattr__`-страховка для старых импортов.

### ✅ Шаг 3. `src/core/invention.py`
- Чистые функции: `compute_invention_chance`, `compute_virtual_t2_bpc`;
- Шанс — аддитивная формула (предварительная, правим при отладке):
  `chance = clamp((base + skill_bonus) * dec_mult, 0, 1)`;
- chance ≤ 0 → ValueError (message на английском);
- `calculate_invention_cost` — тонкая обёртка: SDE-параметры, skill_bonus из
  `invention_skills`, дейтакоры из `blueprint_materials(invention)`, цены bulk;
- `VirtualT2BPC`: runs/me/te (базовые 2/4 — уточнить при отладке),
  expected_cost (за BPC) + expected_cost_per_run;
- Кэш декрипторов `lru_cache`.

### ✅ Шаг 4. `src/core/tree_builder.py` (переход на per-node модель)
- Каждый производимый узел берёт свои me/max_runs/job_cost из `blueprint`
  (bpc), pq/has_me из SDE;
- Формулы: per_job ребёнка = ceil(base × (1 − parent.me/100) × parent.max_runs);
  jobs узла = ceil(qty / (max_runs × product_quantity)); корень вне дерева:
  jobs_root = ceil(total / (root_runs × root_pq));
- Реакции: материал без mfg-BP + reaction-рецепт → узел activity='reaction',
  дети — сырьё рецепта (leaves, без глубокой рекурсии); сырьё масштабируется
  на фактический выход (fix partial-output scaling, см. Known Issues #3);
- Цены в узлах: buy_price = max_buy_price×qty (закупка ордером),
  sell_price = min_sell_price×qty, produce_price = сырьевая себестоимость
  (рекурсивно, нормализация на pq, ME не учитывает — display-значение);
- `apply_scenario` (legacy, глобальная семантика) сохранён для совместимости;
- Логирование: tree build start / node / mfg|reaction node / tree built.

### ✅ Шаг 5 + 5b. `src/core/profit.py` (v3+)
- Сигнатура `calculate_profit` и поля `ProfitReport` обратно совместимы
  (GUI на них завязан); scenario_id = id плана;
- Параметры BPC из записи `blueprint`; explicit args переопределяют план;
- Taxes из `app_settings`; cost_jobs = корень (job_cost×actual_runs) +
  поузловые (node.job_cost_per_run × node.actual_runs);
- jobs_root учитывает product_quantity;
- `bpc_shortage` = actual_runs_root − capacity(quantity×max_runs); WARNING в лог;
- Инвент: `calculate_invention_cost`; ошибка (шанс ≤ 0) → `invention_error`,
  расчёт не падает; `invention_attempts` = ceil(total / virtual_bpc.runs);
- `_collect_purchased_items`: reaction-узел НЕ покупается (produce=True,
  has_own_bp=False, activity='reaction'), покупается его сырьё;
- Логирование: report #N (растущий счётчик) со всеми промежуточными числами,
  DONE-строка со сводкой; WARNING на missing prices / shortage / invention fail.

### ✅ Шаг 6. `src/core/aggregate.py` (новый)
- `aggregate_active_plans(region_id) -> PoolReport`: все планы is_active=1;
  суммы profit/revenue_net/cost_total; margin выводится из сумм;
  purchases {typeid: qty/total_cost/avg_price};
  inventions {t2_bp_typeid: attempts/expected_cost/datacores};
  jobs {activity: runs/cost} (корень + производимые узлы); reports per plan.
- По overview-отображению (Шаг 9) ещё не использовался.

### ✅ Шаг 7. `src/core/blueprints.py` (новый)
Тонкий сервисный слой для GUI: list/create/update/delete пользовательских
чертежей (+ детали имени продукта), delete с проверкой ссылок; создание плана;
`create_t2_plan_with_invention` (план + block inventa одним вызовом);
pool-переключатели; удаление плана.

### 🔄 Шаг 8. GUI PlanEditor — ИНФРАСТРУКТУРА готова, экран не начат
Готово:
- Отладочная панель: `src/gui/debug_console.py` (DebugConsole + QtLogHandler +
  setup_core_logging/install_debug_logging), встроенa в `main_window.py`
  (низ окна, свёрнута, уровень DEBUG); core логирует через logging — панель
  показывает. Тесты `tests/test_debug_console.py`;
- Все ядра залогированы (tree/profit/invention), report #N для корреляции.

Не сделано (основное тело Шага 8):
- PlanEditor вместо ScenarioEditorPage: список планов, создание T1/T2 плана
  (T2 через create_t2_plan_with_invention), редактирование, пул-переключатель
  (set_plan_active), блок инвента (T1 BPC combo из list_blueprints('bpc') с
  фильтром по инвент-рецепту на этот T2, job costs, decryptor combo,
  дейтакоры справочно, шанс/expected_cost на лету);
- `update_production_plan(plan_id, **fields)` в db_manager — НЕ реализована,
  нужна для Save=обновление;
- Total_product_qty отдельным полем формы (сейчас в редакторе total=1);
- Фиксы known bugs: сброс current_scenario_id при смене продукта;
  _apply_strategy_visual_state обход всех корневых узлов;
  убрать except Exception: pass → log.exception;
- Удалить совместимый слой «сценарии» (bpc_management transitional) после
  перехода GUI; удалить legacy set_active_plan.

### ⏳ Шаг 9. Overview → PoolReport
Заменить «сценарии по продуктам» на пул: aggregate_active_plans → карточки
продуктов + общая секция (purchases/inventions/jobs). Данные есть — рендер нет.

### ⏳ Шаг 10. Тесты и данные
pytest покрывает core (~83 теста). Осталось: GUI smoke (вручную), прогон
marketdata по всем регионам при необходимости.

### ⏳ Шаг 11. Документация
Этот файл — черновик; финализировать после Шага 8–9 (API-справка модулей,
формулы в актуальной редакции).

---

## 3. Формулы (актуальная редакция)

Шанс инвента (аддитивная, preliminary):
chance = clamp(base_chance + skill_bonus, 0, 1) × decryptor_multiplier
(база: blueprint_products.probability invention-строки T1 BPC)

Ожидаемая стоимость T2 BPC:
attempt_cost = t1_job_cost + Σ(dc_price × dc_qty) + decryptor_price
expected_cost = attempt_cost / chance
attempts = ceil(total_product_qty / t2_bpc_runs)
cost_bpc(plan) = expected_cost × attempts

Джобы:
jobs_root = ceil(total_product_qty / (root_max_runs × root_product_quantity))
jobs_node = ceil(qty_node / (node_max_runs × node_product_quantity))
actual_runs = jobs × max_runs
cost_jobs = Σ node.job_cost_per_run × node.actual_runs (+ корень)

Реакция (per-unit масштабирование сырья):
raw_per_unit = recipe_raw_base / reaction_pq
raw_need_exact = raw_per_unit × qty
raw_per_job = ceil(raw_need_exact / jobs)

Материалы (profit default): закупка по max_buy_price; продажа продукта —
по min_sell_price; revenue_net = gross × (1 − sales_tax − broker_fee)/100.

Себестоимость производства в дереве (display):
unit_cost(leaf) = max_buy_price
unit_cost(produced) = Σ(unit_cost(child) × child.quantity_per_run) / pq
produce_price = unit_cost × qty   (ME не учитывается)

---

## 4. Известные решения и компромиссы

1. Инвент — параметр плана, не узел дерева (детализация для Overview есть:
   chance/attempts/expected_cost + агрегация datacores в PoolInvention).
   Возможное дополнение (не сделано): разбивка attempt_cost на компоненты
   (амортизация/dc/decryptor) в ProfitReport.
2. ME корня пока приходит из формы редактора (глобальное поле), а не из
   записи BPC — перейти на BPC-параметры на Шаге 8.
3. Реакции не рекурсятся вглубь (сырьё реакций — листья). Осознанно.
4. Skipped: `cost_bpc` компонентов с платным base_cost не суммируется
   (по умолчанию считаем только корневой BPC). Сквозная структура заходов
   обсуждалась; флаг included признан костылём — вернуться к дизайну позже
   (идея: политика в app_settings / типизация затрат, без булевых флагов).
5. Совместимый слой «сценарии» (bpc_management) живёт до Шага 8 и потом удаляется.
6. Метки BPC синтетические (`BP <typeid> (ME x, runs y)`) — колонку label
   вернуть на GUI-шаге.
7. Статусы планов удалены из схемы (status всегда 'planned' в compat-слое);
   если понадобятся — вернём колонку на GUI-шаге.

---

## 5. Known Issues / грабли (важно!)

1. **Направление get_reaction_products_for_materials**: ищем реакции,
   ПРОИЗВОДЯЩИЕ материал (по product_typeid), а не использующие его как сырьё.
   Возвращает по строке на каждую пару «сырьё-продукт».
2. **_collect_purchased_items**: reaction-узлы (produce=True, has_own_bp=False)
   НЕ должны попадать в закупку — иначе двойной учёт (был баг: +754k ISK
   ложной себестоимости на Gila).
3. **Partial output reactions**: ceil(jobs) может дать выход больше нужного;
   сырьё масштабируется через raw_per_unit × qty (дробные расхода типа Oxy
   округляются вверх до целых штук — это физично, не баг).
4. **produce_price для реакции**: использовать quantity_per_run детей в
   нормализации через pq (formula в §3); старая版本 давала вдвое большие числа.
5. **assert → ValueError**: в apply_scenario и build_scenario_tree (assert
   отключается под python -O).
6. **Commit в get_connection**: пишущие операции коммитятся в контекст-
   менеджере; не добавлять явные commit без нужды (идемпотентно, но лишнее).
7. **upsert_blueprint затирает поля дефолтами**: при повторном upsert
   необязательные параметры (base_cost!) надо передавать явно — был баг со
   стиранием цены BPC при Save сценария (исправлено в create_scenario).
8. **Логирование**: ошибки/сообщения в core — English (тесты ловят "chance"
   в invention_error.lower()).
9. **Tkinter/Qt в тестах**: test_debug_console требует QApplication fixture.

---

## 6. Тесты

`python -m pytest tests/ -v` — expect all green (~83+).
Файлы: test_db_manager, test_db_manager_step2, test_invention, test_profit,
test_tree_builder, test_tree_builder_nodes, test_aggregate, test_blueprints,
test_debug_console.

Ручная проверка GUI: main.py → отладочная панель («Показать ▲», уровень
DEBUG) → создать план → в логе цепочка tree build → report #N → DONE.
Кидаем логи разработчику для сверки арифметики по тегу report #N.

---

## 7. Roadmap (следующие шаги, по порядку)

1. Верификация ядра на живых данных через отладочную панель (пользователь
   создаёт планы T1/T2, присылает логи — сверка арифметики). ← ТЕКУЩИЙ ЭТАП
2. db_manager: update_production_plan (+ тесты).
3. План-скелет GUI: список планов + создание T1-плана + экономика
   (минимальный рабочий цикл на новой схеме).
4. Полный PlanEditor: T2-блокinventа, обновление плана, total_product_qty,
   фиксы known bugs, пул-переключатель.
5. Overview → PoolReport (рендер aggregate_active_plans).
6. Экран Blueprints (bpsm.*) + возврат label для BPC.
7. Чистка: compat-слой bpc_management, legacy set_active_plan, console_ui.
8. Документация финальная (§3 формулы + API-справка).