# Фаза 6 — Data-reform (дизайн-док)

Цель фазы: разделить единую БД на три — пользовательские данные, SDE-справочники
и маркет-данные — и переименовать `Blueprints.sqlite` в `Main.sqlite`. Мотив —
dev-цикл: сейчас `setup_sql` дропает ВСЕ таблицы (и планы тоже), любое изменение
схемы стоит живых данных + полного ре-импорта SDE/market. С разделением можно
обновлять SDE/market, **не трогая пользовательские данные**.

Статус: **ЗАВЕРШЕНА** (код + тесты + живая верификация пройдена). Принципы и
грабли — `../development.md`; текущая архитектура — `ocsd.md`; предшественник —
`archive/5_Run_model.md` (ран-модель, закрыта).

> **Порядок (решение).** Data-reform — **фаза 6**, делается **до** Global-tree
> (**фаза 7**) — чтобы Global-tree строился уже на разделённых БД. Нумерация
> доков: `6_Data_reform.md`, `7_Global_tree.md`.

---

## 1. Scope

**Внутри Data-reform:**
- market-данные (`price_snapshots`) → отдельная БД `Market.sqlite`;
- всё импортируемое из SDE (справочники) → отдельная БД `SDE.sqlite`;
- пользовательские данные → `Main.sqlite` (переименование `Blueprints.sqlite`);
- слой подключения: `get_connection` открывает Main + ATTACH-ит SDE и Market;
- setup-скрипты под три БД;
- миграция существующих пользовательских данных;
- тест-инфраструктура под три БД.

**Вне scope Data-reform:**
- изменение схемы/семантики таблиц (только разделение по файлам, таблицы не
  переизобретаем);
- Global-tree (склад / неттинг / Blueprints UI) — отдельная фаза 7;
- чистка compat-слоя — «После Global-tree» (`../development.md` §1).

---

## 2. Текущее состояние (одна БД)

`Blueprints.sqlite` — все таблицы в одном файле (`../../data/sql`):

| Категория | Таблицы |
|---|---|
| **SDE / справочники** | items, blueprints, blueprint_activities, blueprint_products, blueprint_materials, regions, solar_systems, item_groups, item_categories, decryptors, invention_skills* |
| **Пользовательские** | blueprint (BPC-копии), run_costs, app_settings, production_plan, plan_strategy, plan_invention |
| **Маркет** | price_snapshots |

\* `invention_skills` — заполняется вручную (не SDE-импорт); categorize-решение — §8.

Подключение: `db_manager.DB_PATH` и `setup_sql.DB_PATH` → `get_connection()` =
один `sqlite3.connect`. `market.py` ходит через тот же connection.

---

## 3. Целевое состояние (три БД)

| БД | Содержимое | Доступ |
|---|---|---|
| **Main.sqlite** | production_plan, blueprint, plan_strategy, plan_invention, run_costs, app_settings, invention_skills | read-write |
| **SDE.sqlite** | items, blueprints, blueprint_activities/products/materials, regions, solar_systems, item_groups/categories, decryptors | read-only (пересоздаётся `setup_staticdata`) |
| **Market.sqlite** | price_snapshots (снапшоты по времени) | **read-write** — приложение пишет снапшоты в процессе (история/динамика); `setup_marketdata` — первичный импорт |

Пути: `../../data/sql/Main.sqlite`, `data/sql/SDE.sqlite`, `data/sql/Market.sqlite`.

---

## 4. Боли и смягчение (ATTACH)

**Боль 1 — cross-категорийные JOIN'ы (существуют!):**
- `market.py:60`: `price_snapshots JOIN regions` — market ↔ SDE;
- `db_manager.py:~513`: пользовательский `blueprint` JOIN SDE `blueprints` /
  `blueprint_activities` / `blueprint_products` — user ↔ SDE.

**Смягчение — SQLite ATTACH.** Имена таблиц между категориями НЕ коллидируют
(сверено: `blueprint` (user) vs `blueprints` (SDE) — разные; `items`/`regions`
только в SDE; `price_snapshots` только в market). Значит после
`ATTACH ... AS sde; ATTACH ... AS market` неаквалифицированные JOIN'ы продолжают
работать (SQLite резолвит таблицы по attached-БД). **Слой запросов — не
переписывание.**

**Боль 2 — connection-слой:** `get_connection()` (один `connect`) → `connect(Main)`
+ два `ATTACH`. `market.py` и `db_manager` остаются на том же connection.

**Боль 3 — тест-инфраструктура:** ~10 db-фикстур monkeypatch-ят один `test.sqlite`.
Варианты: (a) явные три пути в фикстурах; (b) производные пути (SDE/Market от
базового DIR) — меньше правок. Решение — §8.2.

**Боль 4 — setup-скрипты:** `setup_sql` (схема) / `setup_staticdata` (SDE) /
`setup_marketdata` (market) — каждый в свою БД; инициализация создаёт три файла.

**Боль 5 — миграция:** живые данные `Blueprints.sqlite` → `Main.sqlite`. Если
планов мало (свежий rebuild после ран-модели) — тривиально; иначе — перенос.

---

## 5. Impact-карта

| Область | Что меняется |
|---|---|
| `db_manager` | `DB_PATH` → три пути (Main/SDE/Market); `get_connection`: connect(Main) + ATTACH(SDE, Market) |
| `market.py` | запросы не меняются (ATTACH резолвит `regions`); при необходимости свой путь к Market |
| `setup_sql` | инициализация трёх БД (схема Main + SDE + Market) либо разнесение по скриптам |
| `setup_staticdata` | пишет в `SDE.sqlite` |
| `setup_marketdata` | пишет в `Market.sqlite` |
| запросы (`db_manager`) | JOIN'ы работают через ATTACH без переписывания (имена уникальны) |
| tests | db-фикстуры: три БД или производные пути |
| миграция | пользовательские данные `Blueprints.sqlite` → `Main.sqlite` |
| docs | `../ocsd.md` §2 (структура), §3 (модель данных), §8 (порядок запуска); `development.md` §1/§5 |

---

## 6. Порядок работ

Принцип: каждый шаг — с прогоном `pytest tests/` до/после (правило `../development.md` §2).

1. **Connection + setup (обратная совместимость):** `get_connection` ATTACH-ит три
   БД; инициализация создаёт три. На этом шаге допустимо оставить производные пути
   для тестов, чтобы не ломать фикстуры сразу.
2. **Проверка запросов:** прогон тестов — убедиться, что JOIN'ы через ATTACH
   работают (имена уникальны → неаквалифицированные запросы резолвятся).
3. **Тест-инфраструктура:** производные пути (решение §8.2) — SDE/Market от
   базового DIR; обновить фикстуры.
4. **Main.sqlite:** пересоздать начисто (миграция не нужна — решение §8.5).
5. **Docs:** `../ocsd.md` (структура / модель данных / порядок запуска),
   `development.md` (§1 фаза, §5 тесты).

---

## 7. Критерии приёмки

- Три БД создаются setup-скриптами (Main / SDE / Market); пользовательские данные
  изолированы в `Main.sqlite`.
- Все тесты зелёные (JOIN'ы через ATTACH работают).
- GUI (PlanEditor / Overview / Settings) работает без изменений (слой запросов тот же).
- **Главная ценность:** пересоздание SDE/Market (`setup_staticdata` /
  `setup_marketdata`) НЕ трогает `Main.sqlite` — планы / BPC / run_costs /
  app_settings остаются живы.
- `Blueprints.sqlite` переименован в `Main.sqlite`; живые данные перенесены.

---

## 8. Принятые решения

1. **Порядок:** Data-reform — **фаза 6**, делается **до** Global-tree (**фаза 7**).
   Нумерация доков: `6_Data_reform.md`, `7_Global_tree.md`.
2. **Тест-фикстуры:** производные пути — SDE/Market резолвятся от базового DIR
   (меньше правок фикстур); явные три пути не дублируем.
3. **ATTACH:** SDE — **read-only** (только чтение); Market — **read-write**
   (приложение пишет снапшоты цен по времени — история / анализ динамики).
4. **`invention_skills`:** в **Main.sqlite** (ручной справочник, не SDE-импорт).
5. **Миграция:** не нужна — `Main.sqlite` пересоздаём начисто.
6. **Имена файлов:** `Main.sqlite` / `SDE.sqlite` / `Market.sqlite` — подтверждены.