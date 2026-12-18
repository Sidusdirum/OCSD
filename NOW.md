# NOW — статус и следующий шаг

## Где мы

**Завершено** (детали — `docs/archive/`, читать только если задача про них):
- Run-model (фаза 5)
- Data-reform (фаза 6): три БД Main/SDE/Market, ATTACH (SDE read-only)
- Global-tree-plus: Blueprints UI, BpcDialog, run/ME/BPC-cost UI, base_cost→bpc_cost
- Глобальный неттинг + склад: `global_netting.py`, вкладка Netting, стоимость излишков
- MRP-неттинг Фаза A (план-выпуск как scheduled receipts) и Фаза B
  (чистый MRP, `produced(X) = есть план на X`)
- Реакция-корень починен (`build_scenario_tree` работает для reaction-планов)
- Редактор: реакция-продукты разблокированы (`find_plan_products`, `current_activity`,
  BpcDialog kind=reaction)
- **Deep-chain MRP (18.12.2026):** неттинг-цикл покрывает `by_plan ∪ receipts`
  — план-продукты без прямых потребителей (глубокие цепи, напр. Carbon Fiber
  под закупленным RCF) видны в неттинге, весь выпуск → на продажу; каскад
  только в производимые (Вариант А). Решения + тесты —
  `docs/archive/8_MRP_netting.md` §«Deep-chain MRP»
- **Переезд в новый GUI — фаза 9, active scope закрыт (18.12.2026):**
  GUI в `src/gui_flat` (стили theme.py + main.qss, сайдбар «OCSD Flow»,
  отладочная панель скрыта); Overview (временная) / Blueprints / Settings /
  Plan editor (порт с полным функционалом) / Netting «Netting»
  (Production/Invent/Components/Buy/Output); увод стратегии выполнен;
  старый GUI (`src/gui` + `old_main.py`) удалён; косметика 18.12.2026.
  Детали — `docs/archive/9_New_gui.md`

**Тесты:**
198 passed + 1 skip (ESI-интеграционный, скипается без secrets)
(см. список тестов development.md §4)

**HEAD:** Build 20261217.0.7.2 (обновляет пользователь; ассистент не пушит и не коммитит).

## Следующий шаг

**Зафиксировано 18.12.2026: завтра (19.12.2026) — фаза 7 + отложенные
пункты.**

- **Фаза 7** (`docs/phases/7_Global_tree.md`) — слои компонентов
  (реакции / рефайн / топливо); единственная фаза, оставшаяся в
  `docs/phases/`.
- **Отложенные пункты** (`docs/archive/9_New_gui.md` §«Отложено»):
  ISK производимых в неттинге (interim runs/run_cost=0 — блокирует
  колонки стоимости неттинга и sold-маржу); (а) sold-излишки в
  глобальную маржу; (б) метрика эффективности пула.

Фазы 8 (MRP-неттинг) и 9 (переезд в новый GUI) — **в архиве**
(`docs/archive/`): active scope закрыт 18.12.2026, тесты 198 passed +
1 skip, единственный вход — `main.py` → gui_flat.

## Что читать (по задаче)

| Задача | Файл |
|---|---|
| Любая — старт сессии | `NOW.md` (этот) |
| Архитектура / формулы | `docs/ocsd.md` |
| Как работаем + Known Issues | `docs/development.md` |
| Следующая работа (фаза 7: слои компонентов) | `docs/phases/7_Global_tree.md` |
| Отложенные пункты (ISK в неттинге, sold-маржа, метрика пула) | `docs/archive/9_New_gui.md` §«Отложено» |
| Завершённые фазы (5, 6, 7-plus, 8 MRP-неттинг, 9 переезд GUI) | `docs/archive/` — НЕ читать без явной причины |