# OCSD: план разработки

> Единый хаб статуса и плана. Архитектура, модель данных и формулы —
> `ocsd.md`. Детали активных фаз — `6_Data_reform.md`, `7_Global_tree.md`,
> `7_Global-tree-plus.md` (читать только при работе над соответствующей
> фазой). Завершённые фазы — `docs/archive/`. Протокол чтения доков —
> `AGENTS.md`.

---

## 1. Статус

- published-фильтр при импорте SDE — РЕШЕНО (17.12.2026, первый пункт
  дня). Баг (найден 16.12.2026): в БД попали **2 рецепта на 1 реакцию**
  (корень гарда «несколько BP на реакцию», 7_Global_tree.md §4) —
  nepublished-записи SDE-дампа не фильтровались. Фикс —
  `scripts/setup_staticdata.py`: load_types грузит только предметы с
  published=true (счётчик + печать; предупреждение, если по published
  пропущено ≥90% — аномалия формата поля); load_blueprints грузит
  только чертежи published-предметов (источник множества — таблица
  items; при пустой таблице — RuntimeError, порядок импорта защищён).
  Тесты: test_setup_staticdata.py (4 шт., synthetic-мир). Осталась
  живая проверка: пересоздать SDE и запрос мультипличности reaction-BP
  по продукту должен стать пустым + реакция, на которой ловился баг.
- HEAD репо: Build 20261211.0.4 (обновляет пользователь; ассистент не
  пушит и не коммитит).
- Рефакторинг модели данных завершён: production_plan / blueprint /
  plan_strategy / plan_invention / run_costs / app_settings.
- **Фаза 5 Run-model — завершена** (код + тесты + живая верификация):
  деньги линейны по ранам (cost = run_count × run_price per-activity);
  шаг 9 (разбивка attempt_cost) и шаг 10 (bpc_cost компонентов) сделаны;
  поле runs_per_job в UI убрано (backend инертен, дефолт max_runs);
  reaction run cost — activity='reaction', за ран.
- Принято на живых данных: настройки (налоги, ME-бонусы структур,
  Skills & Implants invention bonus); формула шанса инвента
  мультипликативная (живая сверка 34% × 1.433 × 1.5 = 73.1% = экран игры);
  налоговая модель (broker fee на рыночные закупки, разбивка в ISK);
  палитра/типографика стандартизированы (QSS-классы + PALETTE).
  Живая БД пересоздана пользователем под run-model, верификация пройдена.
- Пулинг реакций реализован (aggregate.py); обобщение в глобальный
  неттинг — фаза Global-tree.
- **Фаза 6 Data-reform — ЗАВЕРШЕНА** (код + тесты + живая верификация):
  три БД (Main/SDE/Market), get_connection через ATTACH (SDE read-only по
  URI mode=ro), setup-скрипты разделены, fail-fast при отсутствии файлов
  БД, тест-инфраструктура на общей фикстуре (conftest) + ATTACH-хелпер.
- **Global-tree-plus — ЗАВЕРШЕНА (16.12.2026)**: слой запросов браузера,
  страница Blueprints, BpcDialog (create/edit/поиск, нативный API,
  «BPC cost» + source-вывод), переименование base_cost → bpc_cost, комбо
  BPC в редакторе → строка записи, legacy-BPC read API удалён; финальные
  правки: имя плана автоподставляется из имени предмета (редактируемо),
  «Include in pool» по умолчанию включён. Живая верификация пройдена.
- Гарды Global-tree (16.12.2026): ① ME/TE только у manufacturing — сырьё
  реакций ME не уменьшается, закрыт (домен-решение); ③ несколько reaction-BP
  на один продукт — починен на уровне проверки данных (ORDER BY + warning в
  get_reaction_products_for_materials); ② рассинхрон множителя джобов
  profit↔aggregate — закрыт архитектурным фиксом (см. ниже).
- Починен баг объёма (16.12.2026): выпуск/выручка считаются от полной
  ёмкости джобов (БПЦ всегда крутится полными ранами) — PlanVolume T1:
  total_items = jobs_root × runs_per_job × pq; материалы уже были на
  ёмкости (верно).
- Архитектурный фикс (16.12.2026, Scenario editor T1/T2) — закрывает хвост
  KI #15, #19 и гард ②: ① деньги invention = attempt_cost × attempts
  (реальные траты; expected_cost — аналитическая метрика «за один BPC»,
  старая формула expected_cost × attempts двойным счётом брала риск:
  траты / chance); ② базис денег = фактически выполненные раны:
  PlanVolume.root_runs = jobs_root × runs_per_job (T1 = ёмкость джобов;
  T2 = t2_bpcs × runs_per_copy); profit и jobs-группа пула берут money_runs
  оттуда; ③ цены ранов = свойства предмета в run_costs (решение №2):
  T2-save пишет run_costs(T2-продукт, 'manufacturing') + run_costs(T1-продукт,
  'invention') (активность оживает), пул читает оттуда же; из plan_invention
  удалены t1_invention_run_price / t2_manufacturing_run_price / t1_bpc_runs —
  нужен пересоздание Main.sqlite; ④ PlanVolume.attempts → invention_attempts
  (и в PoolInvention).
- Поле «Run price» в T1 — атавизм, убрано (16.12.2026): цена рана T1 есть
  свойство BPC (run_costs, задаётся в BpcDialog); поле в редакторе скрыто в
  T1-режиме, экономика читает run_costs (без override), T1-save не трогает
  run_costs (create_scenario: run_price=None → пропуск записи). Поле
  «T2 run price» оставлено (редактор свойства run_costs(T2-продукт),
  синхронизируется на Save); «Invention run price» — единственный редактор
  run_costs(T1-продукт, 'invention').
- T2-гард в браузере BPC (16.12.2026): запись на T2-продукт (есть
  инвент-источник) не создаётся — T2 BPC виртуален (производится инвентом в
  плане). find_producible_items исключает их (NOT EXISTS в поиске);
  BpcDialog._resolve_item_selection — защитный блок с сообщением. Тесты:
  test_find_producible_items_excludes_t2, test_resolve_t2_product_blocked.
- Overview согласован с новой моделью (16.12.2026): публичный
  resolve_plan_volume(plan) — единый резолв объёма плана (_plan_context
  ужат до него); PoolInvention.expected_cost → invention_cost (реальные
  траты инвента, не «expected»); карточка инвеента: «invention runs /
  invention cost»; строки планов: Qty/ME/BPC Runs из PlanVolume (T2 —
  параметры виртуального BPC; невычислимый инвент → «—»).
  Тесты: test_resolve_plan_volume_t1 / _t2 / _t2_uncomputable.
- Чистка (16.12.2026): удалены мёртвые слои — src/console_ui/ (импортов
  нет, запрашивал несуществующие таблицы), bpc_management.py (compat
  «сценарии» — GUI переведён на нативный API: create_plan /
  get_production_plan / get_plan_strategy / set_plan_strategy /
  delete_plan / list_plans), tree_builder.apply_scenario +
  build_production_tree (KI #12), db_manager.set_active_plan /
  get_active_plan (заменены пулом is_active), колонка
  production_plan.runs_per_job (инертна; jobs = ceil(run_count /
  runs_per_job), runs_per_job дефолтно = max_runs). Старые имена
  проверены — не осталось. Живой Main.sqlite сохранит старую колонку до
  следующего пересоздания (SELECT * безвреден).
- Косметика редактора (16.12.2026, доработка): дерево материалов — часть
  страницы (NoFrame + без рамки QSS), один скроллинг; причина «блока»
  найдена: высота считалась по is_expanded модели, который не
  синхронизировался с видом → дочерние строки обрезались без скроллбара
  (_apply_strategy_visual_state теперь синхронизирует; высота меняется
  только при реальном изменении). Дёрганье «вверх-обратно» при toggling:
  тяжёлый пересчёт (resize + econ) вынесен из сигнала раскрытия
  QTreeView в отложенный проход QTimer.singleShot(0) со склейкой быстрых
  toggles (_toggle_recalc_pending) — второй layout-проход внутри
  обновления вида больше не происходит.
  Отображение по состоянию ветки: РАЗВЁРНУТАЯ с записью BPC → имя
  AccentColorBlue + сводка («60 runs = 3 jobs × 20; ME 5, TE 20;
  50,000 ISK/run»), qty/цены скрыты; СВЁРНУТАЯ → qty/цены как обычно.
  Текст сводки идёт дальше по строке (FlowingTextDelegate, маркер
  UserRole+1 — рисует до края viewport). Гард: ветку без записи BPC
  развернуть нельзя. ДЕФОЛТ (16.12.2026): компонент со своим BP без
  записи BPC — закуплен (производство требует BPC; правило едино для
  редактора и пула — tree_builder). Поля узла te / has_bpc_record /
  run_price. Тесты: test_tree_model.py, test_tree_builder_nodes.py.
- Реакции в дереве — тот же режим, что у компонентов (17.12.2026):
  запись reaction есть → ветка разворачивается, сводка «N runs;
  P ISK/run» (ME/TE у реакций нет), имя AccentColorReaction (#b388ff —
  новый ключ палитры); нет записи → ветка не разворачивается, дефолт
  «закуплен» (как у компонентов; гард в _handle_tree_toggle
  расширен). Поля узла has_bpc_record + run_price (run_costs,
  activity='reaction'). Тесты: test_tree_builder_nodes (+2),
  test_tree_model (+1); сиды reaction-тестов дополнены записями.
- Deep-реакции + неттинг цепочек в пуле (17.12.2026): сырьё реакции с
  рецептом И производством (запись reaction / явная стратегия) — вложенный
  reaction-узел (рекурсия до depth_limit, visited по recipe-BP); сырьё без
  рецепта / без записи — лист. Пул: сырьё батча, у которого есть свой
  батч, НЕ закупается (интермедиат не двойным счётом). Отображение/гарды
  общие для реакций (фиолетовая сводка, гард без записи). Тесты:
  test_deep_reaction_expansion, test_nested_reaction_no_record_stays_leaf,
  test_nested_reaction_strategy_override,
  test_chain_netting_intermediate_not_purchased.
- Движок глобального неттинга (17.12.2026, шаг 1): `src/core/global_netting.py`
  — `compute_global_netting(region_id) -> GlobalNettingReport`. Пересчёт из
  per-plan деревьев (build_scenario_tree): потребность пулится по планам,
  сплит закуп/производство — Вариант 1 (запись + ≥1 план производит; купивший
  план — закуп), каскад сырья от ёмкости родителя (capacity), излишек =
  capacity − потребность. Выход: produce_list (demand/capacity/surplus/jobs/
  runs + ISK: run_cost/material_cost), buy_list (qty/price/ISK), surpluses,
  levels. Invention-входы (датакоры/декриптор) — в buy_list. Баг-фиксы при
  тестах: сырьё не берётся из by_plan глубже уровня 1 (двойной счёт с
  каскадом); производственные параметры (cap_per_job/max_runs) — только с
  производимых узлов (лист-закуп не схлопывает ёмкость в 1). Тесты:
  test_global_netting (3: базовый неттинг+излишек, Вариант 1, реакция).
  UI-вкладка «Netting» готова (17.12.2026): `src/gui/pages/netting_page.py`
  — две таблицы (Производство: потребность/ёмкость/излишек/раны + ISK
  произв./мат./итого; Закупка: кол-во/цена/ISK), колонка Категория +
  сортировка категория→имя, фильтров нет (переезд в новый UI); вкладка в
  сайдбаре (Industry), refresh при переключении. Offscreen smoke поймал и
  починил баги UI (setEditable у QTableWidgetItem, setTextAlignment двумя
  аргументами).
- Склад (шаг 2, ядро — стоимость излишков, 17.12.2026): стоимость излишка =
  `излишек × min_sell_price × (1 − sales_tax − broker_fee)` (sell-стратегия,
  те же ставки app_settings, что в profit.py). В движке: `ProduceItem.
  surplus_value_isks` + `GlobalNettingReport.total_surplus_value_isks`; в UI:
  колонка «ISK излишка» (мятная при >0) + итог склада в заголовке секции
  «Производство». Тест: test_surplus_value_sell_with_taxes. Осталось (по
  целям пользователя): метрика эффективности пула + sold-учёт в глобальной
  маржинальности — уточнить у пользователя.
- Тесты: 187 passed + 1 skip (ESI-интеграционный, скипается без secrets).
- Следующая фаза: **Global-tree** (детали — `7_Global_tree.md`).

## 2. Как работаем (процесс)

- Репозиторий — только ориентир: ассистент читает, но НЕ пушит и НЕ
  коммитит. Репо обновляет пользователь.
- Каждая правка сопровождается: что изменилось, куда вставить, что
  проверять. Для больших файлов — файл ЦЕЛИКОМ или точный патч с явными
  якорями (был инцидент с синтаксическими ошибками при блочных вставках).
- `python -m pytest tests/ -v` прогоняется до/после каждой правки.
- Домен-вопросы (механики EVE) — пользователю, не догадываться.
- Синхрон доков: изменение архитектуры/поведения отражается в ocsd.md /
  development.md в том же цикле.
- Работаем только с нашими БД; SDE читается только на этапе импорта.
- Ядро стейтлес: только расчёт «что получу, если произведу N, и сколько
  это стоит», без трекинга. Ядро не знает о GUI; логи ядра — English.
- Никаких костылей: удалённые из схемы поля не дублируются «на всякий
  случай».

## 3. План фаз

### Фаза 5 — Run-model (ЗАВЕРШЕНА)
Ран-центричное ядро: ран = атом денег/выхода; запуск = группировка ранов
с ceil сырья на запуск; run_price per-activity; раны + МЕ компонентов;
явный runs_per_job (backend инертен). Дизайн-док —
`docs/archive/5_Run_model.md`.

### Фаза 6 — Data-reform (ЗАВЕРШЕНА) → `6_Data_reform.md`
Разделение единой БД на три: Main.sqlite (пользовательские данные,
переименование Blueprints.sqlite) / SDE.sqlite (справочники, read-only) /
Market.sqlite (снапшоты цен, read-write). Слой подключения — ATTACH;
JOIN'ы работают без переписывания (имена таблиц уникальны между БД).
Миграция не нужна — Main пересоздаётся начисто. Решения — §8 дока.

### Фаза 7 — Global-tree → `7_Global_tree.md`
Экран Blueprints (UI) + редактируемый label BPC; классификация
T2-компонентов через иерархию items→groups→categories; склад /
глобальный неттинг (вариант A) с впитыванием пулинга реакций; слои
компонентов (реакции / рефайн / топливо).

### Global-tree-plus — ЗАВЕРШЕНА (16.12.2026) → `7_Global-tree-plus.md`
UI цен ранов и МЕ компонентов/реакций: страница Blueprints (браузер
записей bpc/reaction по категориям/группам), BpcDialog (create/edit,
нативный API), «BPC cost» + source-вывод; переименование base_cost →
bpc_cost; строка BPC в редакторе вместо комбо, legacy-BPC read API
удалён. Plan-CRUD compat (bpc_management) — на чистке 16.12.2026
удалён (GUI переведён на нативный API).

### Global-netting + Склад (часть scope фазы 7) — В РАБОТЕ (17.12.2026)
Движок глобального неттинга пула + склад-отчёт производственных излишков.
Решения (подтверждены пользователем 17.12.2026):
- **Склад = stateless-отчёт fizических излишков** пула после глобального
  неттинга: по каждому компоненту/реакции `произведено (ёмкость) −
  потреблено = остаток`. Ручного ввода НЕТ. Сгоревшие попытки T2 (floor)
  НЕ включаются — это стоимость, она уже в марже. Цели: (а) sold-остатки
  → в глобальную маржинальность; (б) метрика эффективности пула.
- **Очередь**: сначала движок глобального неттинга (излишек корректен
  только на уровне пула), склад — надстройка над ним.
- **Движок**: пересчёт из SDE-BOM (не per-plan деревья); уровни (BFS);
  потребность пулится по планам; решение закуп/производство — **Вариант 1**
  (уважаем стратегию: компонент производится, если есть запись И ≥1 план
  его производит; пулится потребность производящих планов; план, купивший
  компонент, остаётся закупом). Per-plan стратегия/гард записей сохранены.
- **Каскад сырья — от ёмкости производства** (capacity), не от потребности.
- **Выход**: таблица закуп/производство — кол-во + ISK с разбивкой
  (цена производства / цена материалов); излишки по компонентам.
- **UI**: отдельная вкладка «Netting» в сайдбаре; группировка по категориям
  SDE.
- **Шаг 1** — движок + базовое отображение (qty + ISK) — ГОТОВ (17.12.2026);
  **шаг 2** — склад: стоимость излишков (sell − налоги) — ГОТОВ; sold в
  маржу + метрика эффективности — ОТЛОЖЕНО до переезда в новый GUI
  (решение пользователя 17.12.2026).

### После Global-tree
- Чистка — ВЫПОЛНЕНА (16.12.2026): console_ui, bpc_management,
  apply_scenario/build_production_tree, set_active_plan/get_active_plan,
  колонка runs_per_job удалены (см. статус §1); старые имена проверены.
- Слои производства (рефайн / топливо) — позже.

### В будущее / устарело
- Импорт SDE вместо хардкода справочников (декрипторы).
- Реакции как корень плана — устарело, не делаем (расчёт BROKEN).
- Отложено: колонка t1_bpc_id в plan_invention; per-node ME;
  автоматический маппинг категорий для ME-бонусов структур.

## 4. Ключевые решения и компромиссы

1. Объём плана — run_count (раны); запуски производны
   (jobs = ceil(run_count / runs_per_job)). total_product_qty удалён из
   схемы; потребители вычисляют объём ТОЛЬКО через единый источник
   invention.derive_plan_volume → PlanVolume. Самостоятельный пересчёт
   в потребителях запрещён — это гарантирует совпадение «редактор ↔
   овервью». Выпуск (total_items) — полная ёмкость джобов:
   jobs × runs_per_job × pq (БПЦ всегда крутится полными ранами,
   16.12.2026).
2. run_price = цена ОДНОГО рана активности (run_costs keyed by
   (typeid, activity, location_key)); деньги линейны по ранам, запуск на
   деньги не влияет. Цена привязана к предмету (рецепту), а не к копии
   и не к плану — удаление плана не теряет цену (SCC-ready). T2-цены
   унифицированы здесь 16.12.2026: активность 'invention' оживает,
   plan_invention цены больше не хранит.
3. Инвент — параметр плана (plan_invention), НЕ узел дерева. T2 объём =
   полный выпуск: t2_bpcs = floor(attempts × chance) — консервативно;
   attempts = run_count (ран invent = 1 попытка); платятся ВСЕ попытки,
   включая сгоревшие (16.12.2026: cost_bpc = attempt_cost × attempts —
   реальные траты; expected_cost — аналитическая метрика «за один BPC»).
4. Формула шанса инвента — мультипликативная: base × (1 + skills_bonus)
   × dec_multiplier (живая сверка 73.1%). Таблица invention_skills НЕ
   читается (защита от двойного счёта) — будущая детализация; явный
   параметр skill_bonus (live-calc) имеет приоритет.
5. Налоги глобальны (app_settings): broker fee — на всё рыночное
   (материалы; датакоры/декриптор инвента внутри attempt_cost) и с
   продажи; джобы и BPC bpc_cost — не рыночные сделки, налог не
   применяется. Разбивка налогов в ISK — в ProfitReport; GUI не
   пересчитывает. Расхождение с игрой — округление отображаемых
   процентов, принято как незначительное.
6. ME-бонус структур — свойство ПЛАНА (ключ structure_me_bonus_key в
   production_plan), применяется после ME BPC только к материалам корня.
   Per-node ME — отдельная будущая история.
7. Реакции: deep expansion (17.12.2026) — сырьё реакции с reaction-
   рецептом и производством (запись reaction или явная стратегия True) —
   вложенный reaction-узел (рекурсия до depth_limit); сырьё без рецепта /
   без записи — закупочный лист. Пулинг на уровне пула (aggregate), с
   неттингом цепочек: сырьё, у которого есть свой батч, не закупается.
   Реакция-корень — BROKEN, устарел, не чиним.
8. BPO/BPC — метаданные/концепт; расчёты по kind НЕ ветвятся. Учёт
   остатков (расход) BPC — вне scope ядра.
9. Копирование — вне scope (цена мала, не влияет на маржу).
10. Справочники захардкожены в setup_sql (декрипторы) — защита:
    тест-эталон + SDE-импорт (в будущее).
11. Перебор при неполном запуске (и остаток T1 BPC после floor при
    инвенте) остаётся «в никуда» — консервативно осознанно; сквозной
    неттинг/surplus-склад — Global-tree.
12. Одна версия BPC/BPO/reaction на (bp_typeid, kind); параметры копии
    (me, te, max_runs, bpc_cost) — свойства записи blueprint, код планов
    их не перезаписывает.
13. T2-гард (16.12.2026): запись BPC на T2-продукт (есть инвент-источник)
    не создаётся — T2 BPC виртуален, производится инвентом внутри плана.
    find_producible_items исключает их (NOT EXISTS); BpcDialog — защитный
    блок при резолве.

## 5. Known Issues / грабли (важно!)

1. Направление get_reaction_products_for_materials: ищем реакции,
   ПРОИЗВОДЯЩИЕ материал (product_typeid), а не использующие его сырьём.
2. _collect_purchased_items: reaction-узлы НЕ в закупку — иначе двойной
   учёт (ловился на Gila: +754k ISK).
3. Partial output reactions: ceil(jobs) даёт выход больше нужного; сырьё
   масштабируется через raw_per_unit × qty; дробный расход округляется
   вверх — физично, не баг.
4. assert → ValueError в build_scenario_tree (assert отключается под
   python -O); legacy apply_scenario удалён на чистке 16.12.2026.
5. Commit в get_connection: пишущие операции коммитятся в
   контекст-менеджере.
6. upsert_blueprint затирает необязательные поля дефолтами — передавать
   optional параметры явно (баг со стиранием bpc_cost исправлен).
7. Сообщения ошибок core — English (тесты ловят "chance" в invention_error).
8. Деньги — за фактически выполненные раны (root_runs = jobs ×
   runs_per_job, базис 16.12.2026); МЕ-округление — per-launch (ceil на
   запуск), не per-run.
9. Qt-слоты глотают исключения: все GUI-обработчики логируют
   ([editor] ...) и обёрнуты в try/except — иначе «молча не работает».
10. setup_sql дропает ВСЕ таблицы: после пересоздания обязательны
    setup_staticdata + setup_marketdata, иначе «пустой» поиск.
11. ИНЦИДЕНТ ДЕКРИПТОРОВ (закрыт): были перепутаны name↔typeid;
    починено эталонным набором (Parity=34204, Symmetry=34206). Урок:
    хардкод справочников без первоисточника опасен.
12. Legacy apply_scenario не содержит EVE-исключения ME (база 1) — только
    новая per-node модель; слой УДАЛЁН на чистке 16.12.2026 — закрыт.
13. При расхождении кода и теста сверяться с доками/эталоном, а не
    «подгонять» код под устаревший тест.
14. Гарды реакций (статус 16.12.2026): ① ME/TE только у manufacturing —
    сырьё реакций ME не уменьшается, код верен, гард закрыт; ② рассинхрон
    множителя джобов между profit и aggregate — закрыт архитектурным фиксом
    (16.12.2026): базис денег = выполненные раны (PlanVolume.root_runs),
    цены ранов — свойства предмета в run_costs, profit и jobs-группа из
    одного источника; ③ несколько reaction-BP на продукт — починен на уровне
    проверки данных: ORDER BY blueprint_typeid + warning при мультипличности
    в get_reaction_products_for_materials; явный выбор рецепта не нужен —
    «1 БПЦ на предмет» принудительно в BpcDialog.
15. Материалы на полные запуски vs выручка на фактические раны — РЕШЕНО
    (16.12.2026, домен-решение пользователя): БПЦ всегда крутится полными
    ранами, базис один — полная ёмкость джобов. Материалы уже считались от
    ёмкости (верно); выпуск/выручка починены в PlanVolume (T1: total_items
    = jobs_root × runs_per_job × pq вместо run_count × pq; тест
    test_t1_full_launch_capacity_output). Родственный хвост (базис корневых
    денег и jobs-группа пула) — закрыт архитектурным фиксом 16.12.2026 (п.19).
16. ATTACH read-only (SDE) через URI `file:...?mode=ro` работает только если
    главное соединение открыто с `uri=True`; иначе SQLite трактует URI как
    литеральный путь (и создаёт мусорный файл). Отсутствующий файл БД →
    FileNotFoundError с подсказкой setup-скрипта (fail fast в get_connection).
17. ПЕРЕИМЕНОВАНИЕ base_cost → bpc_cost (15.12.2026): столбец blueprint —
    цена acquisition копии BPC («BPC cost»), а не «base cost»; старое имя
    давало путаницу и привело к потере поля в диалоге BPC. Переименовано
    везде: схема, код, legacy compat-ключ, тесты, доки. Поле выставляется
    в диалоге («BPC cost», дефолт 0, у реакций скрыто); source-вывод:
    > 0 → 'market', иначе 'copy'.
18. ПРАВКА №2 (16.12.2026): комбо BPC в редакторе УБРАНО — концепция
    «1 БПЦ на предмет»: строка записи (кликабельная метка → редактирование
    BpcDialog, либо «BPC not found» + кликабельный Create); T1 BPC инвента
    резолвится по предмету (подбор по runs-per-copy и _select_t1_bpc
    удалены). Legacy-BPC read API удалён (create_user_bpc /
    list_user_bpcs_for_bp_with_source / get_user_bpcs_for_bp / list_user_bpcs /
    get_user_bpc_by_label / find_identical_bpc / _bpc_entry_to_legacy);
    _blueprint_label → публичный blueprint_label. Plan-CRUD compat
    (bpc_management: create_scenario / get_scenario_by_id / strategy /
    delete_plan) остаётся до чистки после Global-tree.
19. Базис корневых денег (cost_runs) — РЕШЕНО (архитектурный фикс
    16.12.2026): деньги = за ФАКТИЧЕСКИ ВЫПОЛНЕННЫЕ раны. Единый источник —
    PlanVolume.root_runs = jobs_root × runs_per_job (T1 = ёмкость джобов;
    T2 manufacturing = t2_bpcs × runs_per_copy); profit (money_runs) и
    jobs-группа пула (aggregate._root_jobs) берут money_runs оттуда.
    Старый базис run_count недозачитывал против ёмкости; тест
    test_profit_money_linear_in_runs_not_capacity заменён на
    test_profit_money_in_executed_runs_capacity.

## 6. Тесты

`python -m pytest tests/ -v` — ожидается всё зелёное (сейчас 187 passed +
1 skip). Общая фикстура `db` (три временные БД Main/SDE/Market) — в
`conftest.py`; прямой коннект к тестовой БД — `tests/db_helpers.py::
connect_test_db` (Main + ATTACH SDE/Market, unqualified-запросы работают
как до разделения).
Файлы: test_db_manager (+step2/step3), test_invention, test_plan_volume,
test_tree_builder (+_nodes), test_tree_model, test_setup_staticdata,
test_profit, test_aggregate (+_reactions), test_blueprints,
test_blueprint_browser, test_bpc_dialog, test_job_costs,
test_structure_bonus, test_run_model_ceil, test_esi_client,
test_debug_console.
Ручная проверка: main.py → отладочная панель (DEBUG) → план → tree build →
report #N → DONE; логи кидаются разработчику для сверки.
Живая верификация: T1 (Mobile Tractor Unit — ME exception) и T2 (LCFDE II —
инвент/декриптор/объёмы; шанс 73.1%) подтверждены.
Предложение: тесты-эталоны справочников (декрипторы: 8 пар typeid↔name;
иерархия items→groups→categories непустая) — ловит рассинхрон данных.
