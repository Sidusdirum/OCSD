# EVE Industry Job Cost — Reference

## 1. Формула

```
job_cost = EIV × (SCI × (1 − bonus) + facility_tax + scc_surcharge)
```

где:

- **EIV** — Estimated Item Value (база активности, см. таблицу ниже)
- **SCI** — System Cost Index для системы и конкретной активности (из ESI)
- **bonus** — итоговый бонус структуры с ригами (`0..1`), применяется только к SCI-части
- **facility_tax** — налог владельца структуры (`0..1`), вводится вручную
- **scc_surcharge** — константа по активности (см. таблицу)

## 2. Модель завода

```json
{
  "id": "muvolailen-golden-mom",
  "structure_id": 1035768592387,
  "name": "Muvolailen - Golden Mom's Structure Factory",
  "type_id": 35825,
  "type_name": "Raitaru",
  "solar_system_id": 30002780,
  "system_name": "Muvolailen",
  "region_id": 10000033,
  "region_name": "The Citadel",

  "facility_tax": 0.01,

  "bonus_presets": {
    "manufacturing_default": { "bonus": 0.235, "note": "M-Set Manufacturing Job Cost I + II" },
    "invention_default":     { "bonus": 0.20,  "note": "M-Set Invention Cost I + II" },
    "reaction_default":      { "bonus": 0.20,  "note": "M-Set Reactor Efficiency I + II" }
  },
  "default_preset": "manufacturing_default"
}
```

Завод хранит только статику структуры.
`SCI` и `adjusted_price` — динамика, в объекте не хранятся.

## 3. ESI-запросы (все публичные, без токена)

| Назначение | Эндпоинт |
| :--- | :--- |
| SCI по системам и активностям | `GET https://esi.evetech.net/v1/industry/systems/?datasource=tranquility` |
| Глобальные `adjusted_price` | `GET https://esi.evetech.net/v1/markets/prices/?datasource=tranquility` |

Важно! Не дергать ESI часто - эти данные обновляются редко и их можно обновлять раз в неделю.
Нужно хранить их у себя в базе, а в приложении предусмотреть возможность ручного запрооса к ESI и проверки
последнего обновления при старте приложения - если обновлялось последний раз больше 7 дней назад - автоматически обновить.
Предусмотреть для информации об обновлении ESI и Marketdata строку состояния внизу приложения.
Так же важно свериться с esi.md! Важно, что бы этот инструментарий вписывался в ESI клиент и концепцию
бережного и экологичного обращения к ESI. Смотреть на этот инструментарий как на часть общей инфраструктуры приложения
по работе с ESI!


**Формат ответа `/v1/industry/systems/`:**

```json
[{"cost_indices":
[{"activity":"manufacturing","cost_index":0.0023},{"activity":"researching_time_efficiency","cost_index":0.0014},
{"activity":"researching_material_efficiency","cost_index":0.0014},{"activity":"copying","cost_index":0.0014},
{"activity":"invention","cost_index":0.0014},{"activity":"reaction","cost_index":0.0014}],
"solar_system_id":30020141},
{"cost_indices":[{"activity":"manufacturing","cost_index":0.0339},{"activity":"researching_time_efficiency","cost_index":0.0093},
{"activity":"researching_material_efficiency","cost_index":0.0113},{"activity":"copying","cost_index":0.0092},
{"activity":"invention","cost_index":0.0099},{"activity":"reaction","cost_index":0.0014}],
"solar_system_id":30021392},
```

Искать запись по `solar_system_id`, затем активность по строковому ключу `activity`.

**Формат ответа `/v1/markets/prices/`:**

```json
[{"adjusted_price":29.800293091705946,"average_price":27.5,"type_id":18},
  {"adjusted_price":871.9438790061024,"average_price":9195.24,"type_id":19},
  {"adjusted_price":414.7016661178668,"average_price":536.86,"type_id":20},
  {"adjusted_price":557.9020171841524,"average_price":514.27,"type_id":21},
```

Для EIV используется **только `adjusted_price`** — глобальный показатель CCP.

## 4. Активности

| Активность        | Ключ в `cost_indices` | База EIV                          | Множитель EIV | SCC      |
| **Manufacturing** | `manufacturing`       | EIV материалов (ME 0)             | `1.0`         | `0.04` * |
| **Invention**     | `invention`           | EIV материалов T2-продукта (ME 0) | `0.02`        | `0.04` * |
| **Reaction**      | `reaction`            | EIV материалов реакции            | `1.0`         | `0.04` * |

\* Ставку SCC стоит один раз сверить в игре/на актуальных источниках.
В калькуляторе держите её полем конфига, а не хардкодом.

## 5. Расчёт EIV по активностям

**Manufacturing:**

```
EIV = Σ(qty_material × adjusted_price)
```

**Invention:**

```
EIV_product = Σ(qty_material_of_T2 × adjusted_price)
EIV_for_job = EIV_product × 0.02
```

Важно: база — материалы **T2-продукта**, а не T1-чертежа.
Множитель 2% применяется к EIV, а не к `adjusted_price` напрямую.

**Reaction:**

```
EIV = Σ(qty_material × adjusted_price)
```

## 6. Что вводится руками (один раз на завод)

- `structure_id`, `name`, `solar_system_id`
- `facility_tax` — из окна структуры / окна запуска задания в игре


## 7. Что подтягивается динамически (при каждом расчёте)

- `SCI` — из `/v1/industry/systems/` по `solar_system_id` + ключ активности (кэш 1–6 ч, ESI отдаёт `Expires`)
- `adjusted_price` — из `/v1/markets/prices/` (кэш на несколько часов; глобальный, не привязан к заводу)
- EIV — пересчитывается из SDE + `adjusted_price` при каждом расчёте (или кэшируется по `type_id` + ME)