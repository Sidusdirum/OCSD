# CHANGELOG


## 18.12.2026

- **MRP Фаза B (чистый MRP):** `produced(X) = есть план на X` (выпуск > 0);
  запись НЕ гард (гарантирует редактор) — предмет с записью без плана ЗАКУПЕН.
  Каскад + расчёт ёмкости для производимых убраны (сырьё из `by_plan`, без
  двойного счёта). Непокрытая потребность → ЗАКУП; излишек → склад
  (`plan_surpluses`, один раз, sell − налоги).
  Тесты: `test_global_netting` (+4), `test_tree_builder_nodes` (+2).
- **Фикс реакция-корня:** `build_scenario_tree` / `_build_nodes` обрабатывают
  реакция-корень (материалы/pq/has_me из рецепта реакции; fallback
  manufacturing→reaction). Тест: `test_reaction_plan_produces_reaction_product`.
- **Редактор: реакция-продукты разблокированы.** `find_plan_products`
  (manufacturing incl. T2 + reaction, с activity); сквозной `current_activity`;
  `BpcDialog` kind=reaction для реакция-продуктов без записи.
- **Зафиксировано ограничение неттинга** (фикс НЕ начат): глубокие цепочки
  (уровень 2+) не попадают в неттинг. Подробности — `phases/8_MRP_netting.md`.
- Перевод движка на MRP/BOM концепцию
- Переезд на новый GUI
- «Фаза 9, косметика (6 раундов): Plan editor — шапка одной строкой
- (Scenario name 364 + Include in pool + Save/Delete с отступом), сетка-выравнивание
- полей, заметки под полями (dedup инвент-заметки), экономика на ширину редактора
- (single-line HTML — фикс PROFIT), дерево: 3 колонки + цены до сотых + правило «числовые
- вправо» + свёрнутые производимые синий со сводкой, Decryptor +50%, стрелка «←» → Netting;
- Netting — английский + Add plan слева; 198 tests».

## 17.12.2026

- **published-фильтр при импорте SDE:** `setup_staticdata.py` — load_types
  (только `published=true`), load_blueprints (только чертежи published-предметов).
  Тесты: `test_setup_staticdata.py` (4). Осталась живая проверка пересоздания SDE.
- **Реакции в дереве** — тот же режим, что у компонентов: запись reaction есть
  → ветка разворачивается, сводка «N runs; P ISK/run»; AccentColorReaction
  (#b388ff). Тесты: `test_tree_builder_nodes` (+2), `test_tree_model` (+1).
- **Deep-реакции + неттинг цепочек в пуле:** сырьё реакции с рецептом И
  производством → вложенный reaction-узел (рекурсия до depth_limit, visited
  по recipe-BP). Пул: интермедиат не двойным счётом. Тесты:
  `test_deep_reaction_expansion`, `test_nested_reaction_no_record_stays_leaf`,
  `test_nested_reaction_strategy_override`,
  `test_chain_netting_intermediate_not_purchased`.
- **Движок глобального неттинга, шаг 1:** `src/core/global_netting.py::
  compute_global_netting(region_id) -> GlobalNettingReport`. Тесты:
  `test_global_netting` (3).
- **UI-вкладка «Netting»:** `src/gui/pages/netting_page.py` (две таблицы:
  Производство / Закупка; колонка Категория + сортировка). Offscreen smoke
  поймал и починил баги UI (`setEditable` у QTableWidgetItem,
  `setTextAlignment` двумя аргументами).
- **Склад (шаг 2):** стоимость излишка = `излишек × min_sell_price ×
  (1 − sales_tax − broker_fee)`. `ProduceItem.surplus_value_isks` +
  `GlobalNettingReport.total_surplus_value_isks` + колонка «ISK излишка»
  в UI. Тест: `test_surplus_value_sell_with_taxes`.
- **MRP Фаза A:** `compute_global_netting` — план-выпуск как scheduled receipts
  неттингится против потребности компонентов; план-излишек → на продажу.
  Тесты: `test_global_netting` (5).

## 16.12.2026

- **Global-tree-plus — ЗАВЕРШЕНА.** Страница Blueprints, BpcDialog
  (create/edit/поиск, нативный API, «BPC cost» + source-вывод), переименование
  base_cost → bpc_cost, комбо BPC в редакторе → строка записи, legacy-BPC
  read API удалён. Финальные правки: имя плана автоподставляется из имени
  предмета (редактируемо), «Include in pool» по умолчанию включён.
- **Гарды Global-tree:** ① ME/TE только у manufacturing (сырьё реакций ME не
  уменьшается); ② рассинхрон множителя джобов profit↔aggregate — закрыт
  архитектурным фиксом; ③ несколько reaction-BP на один продукт — ORDER BY +
  warning в `get_reaction_products_for_materials`.
- **Починен баг объёма:** выпуск/выручка от полной ёмкости джобов
  (БПЦ всегда крутится полными ранами) — PlanVolume T1:
  `total_items = jobs_root × runs_per_job × pq`.
- **Архитектурный фикс Scenario editor T1/T2:** ① деньги invention =
  `attempt_cost × attempts`; ② базис денег = `root_runs = jobs × runs_per_job`;
  ③ цены ранов = свойства предмета в `run_costs` (invention-активность оживает);
  ④ `attempts` → `invention_attempts`.
- **Поле «Run price» в T1 убрано** (атавизм; цена рана T1 — свойство BPC).
- **T2-гард в браузере BPC:** запись на T2-продукт не создаётся (T2 BPC
  виртуален, производится инвентом). `find_producible_items` исключает,
  `BpcDialog._resolve_item_selection` защитный блок. Тесты:
  `test_find_producible_items_excludes_t2`, `test_resolve_t2_product_blocked`.
- **Overview согласован с новой моделью:** публичный `resolve_plan_volume(plan)`;
  `PoolInvention.expected_cost` → `invention_cost` (реальные траты); карточка
  инвента: «invention runs / invention cost». Тесты:
  `test_resolve_plan_volume_t1 / _t2 / _t2_uncomputable`.
- **Чистка:** удалены `src/console_ui/`, `bpc_management.py`,
  `tree_builder.apply_scenario` + `build_production_tree`,
  `db_manager.set_active_plan / get_active_plan`, колонка
  `production_plan.runs_per_job`.
- **Косметика редактора:** FlowingTextDelegate, NoFrame дерева,
  `_apply_strategy_visual_state` синхронизирует `is_expanded`,
  `QTimer.singleShot(0)` для отложенного пересчёта.
- **Дефолт «компонент со своим BP без записи BPC — закуплен».** Поля узла
  `te / has_bpc_record / run_price`. Тесты: `test_tree_model.py`,
  `test_tree_builder_nodes.py`.

## 15.12.2026

- **Решения Global-tree-plus:** «1 БПЦ на предмет», base_cost → bpc_cost,
  run_costs для цен ранов, UI Blueprints-страницы, диалог BpcDialog,
  API-автофетч отложен. Детали — `archive/7_Global-tree-plus.md`.

## Ранее (архив)

- **Run-model (фаза 5)** — завершена: ран-центричное ядро, `run_price`
  per-activity, `runs_per_job` в UI убран (backend инертен, дефолт max_runs).
  Док — `archive/5_Run_model.md`.
- **Data-reform (фаза 6)** — завершена: три БД (Main/SDE/Market),
  `get_connection` через ATTACH (SDE read-only по URI `mode=ro`), fail-fast
  при отсутствии файлов БД, тест-инфраструктура на общей фикстуре (conftest) +
  ATTACH-хелпер. Док — `archive/6_Data_reform.md`.