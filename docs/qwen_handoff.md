=== OCSD FLOW: ХЕНДОФФ ПРОЕКТА — ЧАТ 3 (для нового чата) ===

ПРОЕКТ Десктопный калькулятор производства EVE Online (Python 3.15 + PySide6, SQLite). Репозиторий: https://github.com/Sidusdirum/OCSD (владелец Sidusdirum; приватный, git-доступа у ассистента нет - работаем по присланным юзером файлам). Локальный путь: C:\Projects\OCSD_Flow. Документация в репо: docs/ocsd.md и docs/refactoring.md - ОБА обновлены начисто в этом чате (декабрь 2026, второй проход); читай их как источник истины.

ГЛАВНОЕ СОСТОЯНИЕ: ядро верифицировано на живых данных. T1 подтверждён (Mobile Tractor Unit с ME-exception; капитальные корабли). T2-инвент полностью встроен в редактор и работает (проверено на Large Core Defense Field Extender II): attempts → floor(T2 BPC) → объём всего производства от виртуального BPC. Юзер тестировал дальше - всё стабильно.

ТЕКУЩАЯ МОДЕЛЬ И ФОРМУЛЫ (кратко, детали в refactoring.md §§1–6)

production_plan: label UNIQUE, product_typeid, run_count, bp_typeid+kind, activity, is_active («план в пуле»). БЕЗ total_product_qty. ВАЖНО: для T2-планов run_count = ПОЛНЫЕ ЗАПУЩИ T1 BPC (источник инвента).
blueprint (PK bp_typeid+kind ∈ bpo/bpc/reaction): me, te, max_runs, source, base_cost, quantity. Job cost НЕ хранится - свойство предмета (production_job_costs, location_key='default').
plan_invention (1:1): t1_bp_typeid, t1_bpc_runs, t1_invention_job_cost_per_run, t2_manufacturing_job_cost_per_run, datacore_a/b (typeid+qty), decryptor_typeid, t2_bp_typeid, t2_product_typeid.
T2-модель v0 (редактор, refactoring.md §6): attempts = run_count × t1.max_runs; t2_bpcs = floor(attempts × chance) (консервативно, осознанно); total_items = t2_bpcs × virtual_runs × pq; jobs_root = t2_bpcs; cost_bpc = expected_cost × ВСЕ попытки (сгоревшие тоже); виртуальный T2 BPC (runs/me=2+/te=4+ с decryptor-модификаторами) - единственный источник параметров производственного дерева. Инвент-инпуты (датакоры+декриптор) в дереве - display-only узлы «(invention input)», В profit НЕ входят (уже в attempt_cost). Пробелы v0 (осознанные): load_scenario не восстанавливает invent-блок сохранённого T2-плана; создание нового T1 BPC через комбо не автоселектится.
Формула инвента: chance = clamp(base+skill_bonus,0,1) × dec_mult; attempt_cost = t1_job + Σ(dc×price)+decryptor; expected = /chance. Base chance из blueprint_products.probability; skill_bonus из invention_skills (вручную). Dec modifiers берутся из таблицы decryptors.
EVE ME-EXCEPTION ( نوво е, проверено): компоненты с базовым количеством 1 за ран НЕ сокращаются ME: при base==1 и me>0 → per_job = parent.max_runs. Зашито в tree_builder._build_nodes. Legacy apply_scenario исключения НЕ содержит (transitional, удаление на чистке).
ЦЕНЫ В ДЕРЕВЕ - ЗА ОДНУ ЕДИНИЦУ (изменено по просьбе юзера): buy_price = max_buy_price, sell_price = min_sell_price, produce_price = unit_cost (правка _annotate_prices + инвент-инпуты тоже единичные). Display-only, profit не зависит.
ТЕРМИНОЛОГИЯ (не путать!)

Runs per copy = max_runs копии BPC; Run count = run_count плана (полных запусков); Job cost = цена ОДНОГО ПОЛНОГО ЗАПУСКА (джобы), множитель cost_jobs - ЧИСЛО ДЖОБОВ (вариант Y).
GUI-поля T2-режима: единое поле «T1 BPC» (единственный выбор чертежа), «Invention run count», «T2 job cost», «Invention job cost» (дефолт из production_job_costs T1-предмета → plan_invention.t1_invention_job_cost_per_run; закрывает дыру нулевой платы за инвент-работу), Decryptor combo.
BPC cost (base_cost) - свойство blueprint, код планов никогда не перезаписывает.
СТРУКТУРА КОДА

src/core/: tree_builder (per-node; цены за единицу; ME-exception), invention (чистые функции + БД-обёртка; VirtualT2BPC), profit (live-override инвент: invention_params + invention_total_attempts имеют приоритет над сохранённым планом; report #N логирование), aggregate (PoolReport), blueprints (bpsm.* сервисный слой; create_t2_plan_with_invention), bpc_management (compat, удалить позже).
src/db/: db_manager (~1000 строк, все запросы; commit в get_connection; get_job_cost/set_job_cost/list_job_costs; list_decryptors добавлена в этом чате; get_invention_info_for_t2_product - детект T2→T1; ACTIVITY_* константы; PRAGMA foreign_keys ON), market (get_prices_bulk).
src/gui/: main_window + debug_console (панель внизу, DEBUG), pages/scenario_editor (~900 строк после всех правок этого чата - см. ниже), dialogs/new_bpc, models/tree_model.
РЕДАКТОР ПЛАНОВ (scenario_editor.py) - ТЕКУЩАЯ ФУНКЦИОНАЛЬНОСТЬ

Поиск продуктов QCompleter + принудительный complete(); автодетект T2 при выборе продукта (_detect_invention); единое поле BPC (T1 в T2-режиме); блок Invent (Decryptor + живое превью chance/runs/ME/TE/attempts/expected); форма переключает лейблы (_update_form_labels); Save T2 через create_t2_plan_with_invention с полным набором 10 ключей plan_invention.
Перестроение дерева по сигнатуре параметров (_tree_sig/_tree_signature: run_count/BPC/max_runs/me/decryptor; job cost НЕ входит); состояние свёрнутости переживает перестроения (tree_model.update_expanded_state).
Дерево без своего скроллбара: высота по числу видимых строк (_count_visible_rows/ _resize_tree_view); вся правая часть страницы - единая QScrollArea (шапка приложения не тронута).
Живой расчёт: QTimer 300 мс;calculate_profit получает is_invention_scenario/root_product_quantity/invention_params/invention_total_attempts.
Стратегия: local_strategy + setExpanded; tree_model отдаёт данные словарями.
ЗНАЕМЫЕ ГРАБЛИ (полный список refactoring.md §7)

setup_sql дропает ВСЕ таблицы → обязательны setup_staticdata + setup_marketdata.
upsert_blueprint затирает дефолтами - передавать опциональные явно.
Qt-слоты глотают исключения - всё логировать ([editor] ...).
Реакция-корень build_scenario_tree даёт пустое дерево (Broken) - блокер шага 8.
reaction-узлы не участвуют в закупках (двойной учёт был, +754k ISK на Gila).
Сообщения ошибок core - English. Логирование через logging (ocsd.core.*).
Сохранённый T2-план: run_count из БД подменяет поле формы; invent-блок не восстанавливается - пересчитается без инвент-override (известный пробел).
ИНЦИДЕНТ DECRYPTORS (закрыт, урок зафиксирован) Таблица decryptors в setup_sql была с перепутанными name↔typeid (симптом: выбор Parity → в дереве Symmetry и его цена; причины: имена строки vs typeid в market-снапшоте). Эталон подтвердил юзер: 34201 Accelerant, 34202 Attainment, 34203 Augmentation, 34204 Parity, 34205 Process, 34206 Symmetry, 34207 Opt. Attainment, 34208 Opt. Augmentation (параметры соответствовали имени, typeid'ы были верные - исправлены имена в setup_sql). Запись в журнал: хардкод справочников опасен; нужны тест-эталон + SDE-импорт (фаза II).

ЖУРНАЛ ОТЛОЖЕННЫХ ПРАВОК (юзер просил копить, делать одним проходом) Все основные правки УЖЕ внесены в docs в этом чате (оба md обновлены начисто). Остаётся по желанию:

Тест-эталоны справочников (decryptors: 8 пар typeid↔name; иерархия items→groups→categories непустая).
Фаза II roadmap уже записана в обоих md (SDE-импорт вместо хардкода; классификация T2-компонентов через иерархию - наполнена и проверена: 48 категорий/1611 групп/все items привязаны; слои+склад).
Опечатки в ocsd.md, оставленные как в оригинале юзера: «матемрики» (§1), «дейтакоры» (§3.3) - заменить если юзер захочет.
ROADMAP (refactoring.md §9, фаза I)

✅ Верификация ядра на живых данных (T1/T2) - выполнена декабрь 2026.
🔄 В ПРОЦЕССЕ: update_production_plan в db_manager (+ тесты) - см. ниже.
Остаток PlanEditor: восстановление invent-блока T2-плана при загрузке (load_scenario читает plan_invention), пул-переключатель, known bugs.
Overview → PoolReport.
Пулинг реакций в агрегации (без склада) - мотивация refactoring.md §5.
Экран Blueprints + редактируемый label BPC.
Чистка: compat-слой, legacy set_active_plan, console_ui, apply_scenario.
Реакции как корень (сначала починить пустое дерево).
Инвент-детализация: разбивка attempt_cost (+ строка «Invention job costs» в саммари - сознательно отложено сюда).
Сквозной учёт BPC-стоимостей (design discussion).
Финальные документы.
ТЕКУЩАЯ ЗАДАЧА - ШАГ 2 (НЕ ЗАВЕРШЁН) Юзер просил whole-file доставку, затем попросил хендофф. Состояние кода:

Функция update_production_plan НАПИСАНА и проверена логически (whitelist UPDATABLE_PLAN_FIELDS = label/product_typeid/run_count/blueprint_bp_typeid/ blueprint_kind/activity; unknown field → ValueError; empty fields → ValueError; label strip + UNIQUE → IntegrityError→ValueError("already used"); run_count>=1; activity/kind валидация; missing plan → KeyError; частичное обновление; log.info "plan #%s updated"). Вставка делается ПЕРЕД строкой "# --- Чтение ---" (между create_production_plan и get_production_plan), imports/константы в файле уже есть. Код функции полностью приведён в чате 3 - новый ассистент должен попросить юзера вставить этот блок (или прислать актуальный db_manager и вставить сам).
Тесты tests/test_db_manager_step3.py (13 штук) написаны и приведены в чате: обновление каждого поля, partial update, strip label, rebind bp/activity, unknown field, empty, bad run_count/activity/kind, duplicate label, same plan keeps own label, missing plan KeyError, контракт whitelist (is_active/created_at НЕ входят). Хелпер _make_plan может потребовать подгонки под фикстуру БД юзера.
ДАЛЬНЕЙШИЙ ШАГ после зелёных тестов: подключить в GUI - ветка «existing scenario» в _on_save_scenario дёргает update_production_plan(plan_id, run_count=...) вместо нынешнего set_job_cost; решить судьбу readonly label (разблокировать или оставить). Затем шаг 3 (восстановление invent-блока при load_scenario).
ПРАВИЛА РАБОТЫ С ЮЗОМ (важно!)

Присылать файлы ЦЕЛИКОМ или точечные вставки с явными ориентирами; юзер тестирует локально. При точечных вставках давать ориентиры поиска + точный контекст (были incidents с неполным вставленным блоком: задвоенный параметр в сигнатуре profit.calculate_profit, super().init(self), незакрытая скобка). Если юзер просит whole-file - собирать аккуратно; большой файл лучше вставкой.
После каждого шага: юзер прогоняет, присылает падения/логи - точечные фиксы.
Не утверждать, что читал код из репо, если не читал (git недоступен; researcher-worker к приватному репо не пустил).
Логи core и сообщения ошибок - ENGLISH. GUI на английском.
Без костылей и лишних флагов; мёртвое удалять сразу.
Диагностика GUI-слотов обязательна (Qt глотает исключения, [editor]).
Верификация арифметики: юзер создаёт планы в GUI, кидает логи report #N.
Md-форматирование: без вложенных ``` блоков внутри; кавычки прямые ".
Стиль общения: юзер ценит прямой технический анализ, честные границы («расчёт Broken», «пробел v0»), не любит растянутые ответы-простыни без дела; на вопросы отвечает по существу. Любит эмодзи-реакцию на находки.
Скрипты-диагностики кладутся либо в scripts/ (parent.parent от file), либо временные в корень (parent) - путь к БД вычислять accordingly.
РАЗНОЕ ИЗ ЧАТА (контекст)

Данные инвеента T1 BPC (пример юзера): t1_bp=26089 (Large Core Defense Field Extender I), t2_bp=26449, product 26448; datacores {20171: 3.0, 20414: 3.0}; Invention job cost тяжёлых T1 ригов ~21.28M ISK/джоб (юзер считает тяжёлые риги - это нормально).
Region default: The Forge 10000002 (Jita).
Иерархия item_categories/item_groups/items наполнена и проверена скриптом - используется в будущем для классификации T2-компонентов (фаза II).
Декриптор Parity: dec_mult 1.5, runs+3, me+1, te−2 (в таблице теперь верно).

=== КОНЕЦ ХЕНДОФФА ===