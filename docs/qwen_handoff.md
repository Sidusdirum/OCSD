=== OCSD FLOW: ХЕНДОФФ ПРОЕКТА (для нового чата) ===

ПРОЕКТ
Десктопный калькулятор производства EVE Online (Python 3.15 + PySide6,
SQLite). Репозиторий: https://github.com/Sidusdirum/OCSD (владелец Sidusdirum).
Документация в репо: docs/ocsd.md (архитектура) и docs/refactoring.md
(план/статус/Known Issues) - ОБА только что финализированы под текущую
модель; читай их как источник истины. Локальный путь у юзера: C:\Projects\OCSD_Flow.

ТЕКУЩАЯ МОДЕЛЬ ДАННЫХ (финальная)
- production_plan: label UNIQUE, product_typeid, RUN_COUNT (первичный объём:
  сколько раз BPC запускается ЦЕЛИКОМ), blueprint_bp_typeid+kind, activity
  (manufacturing/reaction), is_active = «план в пуле» (активных много).
  ПОЛЯ total_product_qty В СХЕМЕ НЕТ - объём вычисляется:
  total_items = run_count × runs_per_copy × product_quantity.
- blueprint (PK bp_typeid+kind ∈ bpo/bpc/reaction): me, te, max_runs, source,
  base_cost, quantity. БЕЗ job_cost_per_run (вынесено!).
- production_job_costs(product_typeid, location_key='default',
  job_cost_per_run) - цена ОДНОГО ПОЛНОГО ЗАПУСКА (джобы) работы по рецепту
  предмета; SCC-ready через location_key; живёт дольше планов.
- plan_strategy, plan_invention (инвент = параметр плана, не узел дерева),
  invention_skills, app_settings (налоги глобально 2.5/3.0), price_snapshots,
  decryptors (8 шт), SDE-таблицы (blueprint_activities/materials/products с
  activity TEXT: manufacturing/copying/invention/reaction).

ТЕРМИНОЛОГИЯ (зафиксирована, не путать!)
- Runs per copy = max_runs копии BPC (ранов за полный запуск);
- Run count =production_plan.run_count (полных запусков, ввод пользователя);
- Job cost = ЦЕНА ОДНОГО ПОЛНОГО ЗАПУСКА (джобы) - формула cost_jobs множит
  на ЧИСЛО ДЖОБОВ, не ранов! («цена рана» - производная, не хранится).
  Мы долго мучились с X/Y-вариантами, итог: Y.
- BPC cost (base_cost) = цена копии чертежа, свойство blueprint, вводится
  в NewBPCDialog, код планов НИКОГДА не перезаписывает существующую копию.

КЛЮЧЕВЫЕ ФОРМУЛЫ
- jobs_root = plan.run_count (fallback ceil(total/(runs×pq)) для live-calc);
- per_job ребёнка = ceil(base × (1−parent.me/100) × parent.max_runs);
- jobs узла = ceil(qty/(max_runs×pq)); ME/runs в per_job = параметры РОДИТЕЛЯ;
- chance инвеента = clamp(base+skill_bonus,0,1) × dec_mult (аддитивная,
  ПРЕДВАРИТЕЛЬНАЯ, правим при отладке); chance≤0 → ValueError (English msg);
- attempt_cost = t1_job + Σ(dc×price)+decryptor; expected = /chance;
  attempts = ceil(total/t2_runs); cost_bpc = expected×attempts;
- цены узлов: buy=max_buy_price×qty, sell=min_sell_price×qty, produce=
  сырьевая себестоимость (рекурсивно, /pq, без ME);
- default prices: закупка max_buy_price (ордер), выручка min_sell_price.

СТРУКТУРА КОДА
src/core/: tree_builder (per-node дерево, узлы НЕсят cost - profit ищет по
typeid через get_job_cost; jobs_root_override в build_scenario_tree),
invention (чистые функции + БД-обёртка), profit (report #N логирование,
job_cost_per_job override, bpc_shortage, invention_error/attempts),
aggregate (aggregate_active_plans → PoolReport), blueprints (bpsm.* сервисный
слой), bpc_management (TRANSITIONAL compat-слой «сценарии», удалить позже).
src/db/: db_manager (все запросы; commit в get_connection; get_job_cost/
set_job_cost/list_job_costs; get_reaction_products_for_materials ищет реакции,
ПРОИЗВОДЯЩИЕ материал!), market.
src/gui/: main_window + debug_console (лог-панель внизу, свёрнута, DEBUG),
pages/scenario_editor (Run count + строка «items will be produced», Job cost
редактируется, Runs/ME read-only из BPC, UI на английском), pages/overview
(transitional), dialogs/new_bpc.
tests/: ~90 pytest тестов, все зелёные на момент хендоффа.

ПРАВИЛА РАБОТЫ С ЮЗОМ (важно!)
- Присылать файлы ЦЕЛИКОМ (не фрагменты) - юзер тестирует локально.
- После каждого шага: юзер прогоняет, присылает падения/логи - точечные фиксы.
- Я не имею постоянного доступа к гиту; прошлые «прочитал из репо» были
  через присланные юзером файлы или researcher-worker. Не утверждать, что
  читал код, если не читал.
- Логи core и сообщения ошибок - ENGLISH. GUI постепенно переводим на English.
- Без костылей: удалять мёртвое сразу (total_product_qty убрали из схемы без
  следов), никаких флагов вроде included.
- Логирование через logging (ocsd.core.*), отладочная панель - handler;
  диагностика GUI-слотов обязательна (Qt глотает исключения; префикс [editor]).
- Верификация арифметики: юзер создаёт планы в GUI, кидает логи report #N.
- Форматирование md-файлов: БЕЗ вложенных ``` блоков внутри (формулы отступами).

ПРОЦЕСС РЕФАКТОРИНГА: шаги 1-7 + infra закрыты. Roadmap (в refactoring.md §7):
1. (ТЕКУЩИЙ) Верификация ядра на живых данных через отладочную панель
   (T1/T2 планы, сверка логов).
2. update_production_plan в db_manager (+тесты).
3. Полный PlanEditor: T2 invent-блок, обновление плана, пул-переключатель.
4. Overview → PoolReport.
5. Экран Blueprints + редактируемый label BPC.
6. Чистка: compat-слой, legacy set_active_plan, console_ui.
7. Реакции как корень плана (расчёт есть, UI нет).
8. Инвент-детализация (разбивка attempt_cost).
9. Сквозной учёт BPC-стоимостей (design discussion).

ПОСЛЕДНЕЕ СОСТОЯНИЕ GUI
Редактор работает: поиск продуктов (QCompleter + принудительный complete()),
выбор/создание BPC (имя вида "BPC Leshak (Runs: 10, ME: 0, TE: 0)"), Run count
→ производная строка предметов, Job cost (цена джобы), read-only Runs/ME из
BPC, живой пересчёт экономики, дерево с колонками цен. Save создаёт план с
run_count; для существующего сценария обновляется только job cost (ждёт
update_production_plan - шаг 2 roadmap).

ИЗВЕСТНЫЕ ГРАБЛИ (детали в refactoring.md §5)
- reaction-узлы не должны попадать в закупки (двойной учёт был);
- частичный выход реакций масштабируется (raw_per_unit×qty, ceil до целых);
- setup_sql дропает ВСЕ таблицы → после него обязательны setup_staticdata +
  setup_marketdata (иначе пустой поиск - был инцидент);
- upsert_blueprint затирает дефолтами - передавать опциональные явно;
- Qt-слоты глотают исключения - всё логировать.