# ESI Client — План доработки

> Документ описывает текущее состояние и пошаговый план развития
> библиотеки доступа к EVE Swagger Interface (ESI). Является
> самодостаточным: содержит все схемы таблиц, форматы файлов и
> контракты, необходимые для внедрения в общий проект калькулятора
> производства и торговли. Не ссылается на другие документы.

---

## 0. Назначение

Библиотека — единственная точка доступа к ESI во всём проекте.
Все модули (сканер рынка, калькулятор производства, трекер ордеров)
работают через неё, а не напрямую с HTTP. Задача библиотеки —
инкапсулировать:

- ETag-кеширование (экономия токенов лимита).
- Обработку rate limiting (`420` / `429`) и `5xx`-ошибок.
- Пагинацию.
- Обязательные для ESI заголовки (`User-Agent`,
  `X-Compatibility-Date`).
- Аутентификацию через SSO (PKCE).
- Телеметрию (аудит расхода токенов).

---

## 1. Текущее состояние

**Готово:**

- Асинхронный `ESIClient` на `aiohttp` с единой `ClientSession`.
- ETag-кеширование (in-memory) + обработка `304 Not Modified`.
- Пагинация через `X-Pages` с ограничением конкурентности.
- `420` / `429` с уважением `Retry-After` и
  `X-ESI-Error-Limit-Reset`; блокировка до истечения окна.
- Retry на `5xx` и `aiohttp.ClientError`; `4xx` — сразу.
- Захват заголовков лимитов в `RateLimitState`.
- Обязательные заголовки: `User-Agent` (из `data/secrets.py`),
  `X-Compatibility-Date`.
- Стабильный ключ ETag-кеша (порядок `params` не важен).
- Юнит-тесты на моках + интеграционный smoke (`/status/`).
- Интеграционный тест скипается без `data/secrets.py`.

**Не готово:**

- Персистентный ETag-кеш (теряется при перезапуске).
- Слой типизированных методов.
- Телеметрия запросов.
- SSO (PKCE) и приватные эндпоинты.
- Кеш резолва `type_id → name`.
- Конфигурация в одном месте.
- Circuit breaker, джиттер retry.

---

## 2. Хранилище: все таблицы и файлы

Библиотека использует SQLite-базу (путь задаётся конфигом,
по умолчанию — `data/market.db`) и файлы в папке `data/`.
Все объекты ниже создаются при первом запуске, если их нет.

### 2.1. Таблица `esi_etag_cache`

Назначение — персистентное хранение ETag для экономии токенов
между перезапусками.

CREATE TABLE IF NOT EXISTS esi_etag_cache (
    url_key              TEXT PRIMARY KEY,
    etag                 TEXT NOT NULL,
    last_modified        TEXT,
    cache_control_max_age INTEGER,
    fetched_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_etag_fetched_at
    ON esi_etag_cache(fetched_at);
Поля:

url_key — ключ запроса: path + отсортированные params,
сериализованные в стабильном виде (см. _cache_key в клиенте).

etag — значение заголовка ETag от последнего 200 OK.

last_modified — Last-Modified, если ESI его прислал.

cache_control_max_age — TTL в секундах из Cache-Control,
если был; используется для фоновой очистки.

fetched_at — ISO8601 UTC, время последнего 200 OK.

2.2. Таблица esi_request_log
Назначение — телеметрия: сколько токенов потрачено, куда,
какие ошибки и задержки.

sql
CREATE TABLE IF NOT EXISTS esi_request_log (
    request_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    url               TEXT NOT NULL,
    method            TEXT NOT NULL DEFAULT 'GET',
    status_code       INTEGER NOT NULL,
    tokens_cost       INTEGER NOT NULL,
    response_time_ms  INTEGER NOT NULL,
    error_limit_remain INTEGER,
    ratelimit_remain  INTEGER,
    fetched_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_request_log_fetched_at
    ON esi_request_log(fetched_at);
CREATE INDEX IF NOT EXISTS idx_request_log_status
    ON esi_request_log(status_code, fetched_at);
Поля:

tokens_cost — 2 для 2XX, 1 для 304, 5 для 4XX,
0 для 5XX (согласно политике ESI).

error_limit_remain и ratelimit_remain — снимок
соответствующих заголовков ответа.

response_time_ms — время от начала запроса до получения
заголовков.

2.3. Таблица esi_types_cache
Назначение — резолв type_id → name, group_id, volume и т.п.
без повторных запросов к /universe/types/{id}/.

CREATE TABLE IF NOT EXISTS esi_types_cache (
    type_id          INTEGER PRIMARY KEY,
    name             TEXT NOT NULL,
    group_id         INTEGER,
    market_group_id  INTEGER,
    volume           REAL,
    packaged_volume  REAL,
    published        INTEGER NOT NULL DEFAULT 1,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_types_name ON esi_types_cache(name);
CREATE INDEX IF NOT EXISTS idx_types_group ON esi_types_cache(group_id);
Поля:

volume / packaged_volume — для расчёта логистики.

published — 0 для непубликуемых предметов (фильтр
в сканере).

updated_at — для фонового обновления раз в N дней.

2.4. Таблица esi_characters
Назначение — учёт авторизованных персонажей для SSO.

CREATE TABLE IF NOT EXISTS esi_characters (
    character_id     INTEGER PRIMARY KEY,
    character_name   TEXT NOT NULL,
    scopes           TEXT NOT NULL,
    added_at         TEXT NOT NULL,
    last_refresh_at  TEXT,
    is_active        INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_characters_active
    ON esi_characters(is_active) WHERE is_active = 1;
Поля:

scopes — JSON-массив строк запрошенных скоупов.

last_refresh_at — время последнего успешного refresh
access-токена.

is_active — флаг выбранного персонажа (ровно один в БД
через partial unique index). Refresh-токены в этой таблице
не хранятся — они в зашифрованном файле (см. 2.5).

2.5. Файлы в data/
data/secrets.py (НЕ коммитится — папка data/ в .gitignore):

ESI_CONTACT_EMAIL = "your.email@example.com"
ESI_CLIENT_ID = ""       # заполняется при регистрации SSO-приложения
ESI_CLIENT_SECRET = ""   # для native-flow не требуется

data/secrets.enc (НЕ коммитится):
Зашифрованный блоб с refresh-токенами и метаданными
(character_id, expires_at).

Шифрование — Fernet (AES-128-CBC + HMAC-SHA256), ключ
производный от пароля пользователя через PBKDF2-HMAC-SHA256
(или из keyring на Windows/macOS/Linux, если доступен).

Атомарная запись: write to secrets.enc.tmp → os.replace().

data/market.db (НЕ коммитится):

SQLite-база с таблицами из разделов 2.1–2.4.

Режим WAL, synchronous=NORMAL, foreign_keys=ON.

3. Шаги доработки
Каждый шаг — самостоятельный инкремент. Порядок выбран так,
чтобы следующий шаг опирался на предыдущий.

Шаг 1. SQLiteETagCache
Зачем: при перезапуске приложения ETag теряется, и первый
запрос к каждому type_id — «холодный» (2 токена вместо 1).
Для сканера с сотнями type_id это критично.

Что сделать:

Таблица esi_etag_cache (см. 2.1).

Класс SQLiteETagCache реализует ETagCacheProtocol
(get/set/delete). Доступ через asyncio.to_thread
вокруг stdlib sqlite3 — без новой зависимости.

Инициализация схемы при создании объекта
(CREATE TABLE IF NOT EXISTS).

Фоновая очистка записей старше N дней при старте
(по умолчанию 30).

Путь к БД — из esi_config.DB_PATH (см. шаг 6).

Критерии приёмки:

Unit-тесты get / set / delete на временной БД.

Тест «данные переживают пересоздание объекта».

Тест на конкурентную запись (два set параллельно).

Интеграционный тест: два ESIClient с общим SQLite-кешем;
первый делает 200, второй — 304 и None.

Шаг 2. Слой репозитория
Зачем: client.get("/markets/...") — низкий уровень.
В коде приложения нужны осмысленные методы и типизированные
возвраты.

Что сделать:

Модуль esi/repository.py с методами:

get_market_orders(region_id, type_id=None, page=None)

get_market_history(region_id, type_id)

get_market_type_ids(region_id)

get_universe_type(type_id) (с кешем в esi_types_cache)

Pydantic-модели (или dataclasses + валидация) для ответов:

Order: order_id, type_id, location_id, is_buy_order,
price, volume_total, volume_remain, min_volume,
duration, issued, range. extra="allow" — чтобы
новые поля ESI не терялись.

HistoryEntry: date, average, highest, lowest,
volume, order_count.

TypeInfo: поля из esi_types_cache (см. 2.3).

Валидация region_id по списку допустимых (in-memory
кеш из /universe/regions/).

Иерархия исключений: ESIError → ESINotFound,
ESIValidationError, ESIRateLimited, ESIAuthError.

Критерии приёмки:

Unit-тесты на каждый метод с моками ESIClient.

Интеграционный тест: get_market_orders(THE_FORGE, type_id=34)
возвращает непустой список Order.

Docstrings с примерами для каждого метода.

Шаг 3. Телеметрия и аудит
Зачем: понять, куда уходят токены и где узкие места.

Что сделать:

Таблица esi_request_log (см. 2.2).

Каждый запрос логируется в БД после получения ответа:
url, method, status_code, tokens_cost,
response_time_ms, error_limit_remain, ratelimit_remain,
fetched_at.

В памяти: tokens_spent_total, requests_total,
error_rate_window_1m (rolling window на collections.deque).

Hook on_request в ESIClient.__init__ — вызывается после
каждого запроса с метаданными (для UI-прогрессбара).

Structured logging (JSON-формат) — для парсинга в будущем.

Критерии приёмки:

Тест: 5 успешных запросов → tokens_spent_total == 10.

Тест: 4xx пишется в лог с tokens_cost=5.

Тест: on_request вызывается на каждый запрос.

Шаг 4. Устойчивость и стратегия retry
Зачем: ESI периодически отдаёт 5xx при деплоях и
перегрузках; хорошая стратегия экономит нервы и токены.

Что сделать:

Джиттер в экспоненциальном backoff:
backoff_base * 2^n * random(0.5..1.5) вместо
фиксированного множителя.

Классификация ошибок:

5xx — retry с джиттером.

429 / 420 — уважать Retry-After, но с верхним
пределом (не спать больше 5 минут; иначе — ESIRateLimited).

404 — не retry, помечать объект как «мёртвый»
(в esi_types_cache.published = 0), не дёргать N дней.

Прочие 4xx — не retry, пробрасывать с телом ответа
в сообщении.

Circuit breaker на маршрут: если за 60 секунд > X ошибок
(по умолчанию 10), приостановить маршрут на 30 секунд.
Состояние — in-memory (не персистентное).

Метрика p99_latency_ms по маршруту в памяти.

Критерии приёмки:

Тест джиттера: два retry-цикла дают разные задержки.

Тест «404 не ретраится».

Тест circuit breaker: после N ошибок маршрут блокируется.

Шаг 5. ESI-специфичные правила
Зачем: ESI живёт по своим законам; клиент должен их
инкапсулировать, чтобы приложение не думало о них.

Что сделать:

X-Compatibility-Date — вынести в esi_config, обновлять
при поломках, не хардкодить в коде.

X-Pages — кешировать на короткий TTL (5–10 минут) в
in-memory dict, чтобы не дёргать первую страницу ради
числа страниц при повторных запросах.

esi_types_cache (см. 2.3) — заполнять при первом запросе
/universe/types/{id}/; в сканере использовать локальный
кеш, а не сетевой вызов.

Accept-Encoding: gzip в заголовках (ESI поддерживает).

resp.json(content_type=None) — на случай нестандартного
Content-Type.

Не использовать HEAD для проверки ETag — ESI не
поддерживает.

Критерии приёмки:

Тест: get_universe_type при повторном вызове не делает
HTTP-запрос (читает из кеша).

Тест: X-Pages кешируется и инвалидируется через TTL.

Тест: Accept-Encoding: gzip присутствует в запросе.

Шаг 6. Конфигурация
Зачем: собрать все настройки в одном месте.

Что сделать:

Модуль esi/config.py (или esi_config.py, уточнить):

ESI_BASE_URL — по умолчанию https://esi.evetech.net/latest.

ESI_COMPATIBILITY_DATE — по умолчанию 2026-06-09.

ESI_MAX_RETRIES — по умолчанию 3.

ESI_RETRY_BACKOFF_BASE — по умолчанию 1.0 (секунды).

ESI_REQUEST_TIMEOUT — по умолчанию 30.0 (секунды).

ESI_MAX_CONCURRENT_PAGES — по умолчанию 4.

ESI_CONTACT_EMAIL — читается из data/secrets.py.

ESI_CLIENT_ID — читается из data/secrets.py.

DB_PATH — по умолчанию data/market.db.

SECRETS_PATH — по умолчанию data/secrets.enc.

Валидация при старте: если критичных значений нет — падать
с понятным сообщением, не падать на первом запросе.

Возможность переопределить любую настройку через
env-переменную (ESI_MAX_RETRIES=5) — для CI.

Критерии приёмки:

Тест: значения по умолчанию корректны.

Тест: env-переменные переопределяют дефолты.

Тест: отсутствие ESI_CONTACT_EMAIL в data/secrets.py →
RuntimeError при создании ESIClient без явного UA.

Шаг 7. SSO (PKCE)
Зачем: доступ к приватным эндпоинтам (кошелёк, ордера,
индустрия) без этого невозможен.

Что сделать:

Модуль esi/auth.py:

Генерация code_verifier (43–128 символов) и
code_challenge = base64url(SHA256(verifier)), метод S256.

Локальный callback-сервер на localhost:PORT
(через aiohttp.web), парсит code из query string,
отвечает HTML-страницей «можно закрыть окно» и
останавливается.

Обмен code + code_verifier на пару
access_token / refresh_token через
POST https://login.eveonline.com/v2/oauth/token.

Refresh с учётом ротации refresh-токена: если SSO
вернул новый refresh_token — перезаписать файл.

Таблица esi_characters (см. 2.4) — реестр авторизованных
персонажей и их скоупов.

data/secrets.enc (см. 2.5) — зашифрованный refresh-токен.

Скоупы — только необходимые:

esi-wallet.read_character_wallet.v1

esi-markets.read_character_orders.v1

esi-industry.read_character_jobs.v1

ESIClient получает access_token через параметр
или middleware. Автообновление за ~60 секунд до истечения.

При 401 от ESI — принудительный refresh и один retry.

Критерии приёмки:

Unit-тест PKCE: code_challenge = base64url(SHA256(verifier)).

Мок SSO-сервер: обмен кода на токены, refresh.

Тест ротации: при refresh пришёл новый refresh_token →
файл перезаписан → следующий refresh работает с новым.

Тест протухшего access_token: клиент обновляет и retry.

Тест: data/secrets.enc нельзя прочитать без ключа.

Шаг 8. Приватные эндпоинты
Зачем: данные о своём персонаже для трекера ордеров и
будущих фич.

Что сделать:

Модуль esi/character.py:

get_wallet(character_id) -> float

get_wallet_journal(character_id, page=N) -> list[dict]

get_character_orders(character_id) -> list[dict]

get_industry_jobs(character_id) -> list[dict]

У каждого метода — ETag-кеш (для приватных запросов 304
тоже работает; экономит токены).

Учёт: лимиты приватных запросов считаются по
<appID>:<charID>, а не по IP — не пересекаются с
публичным сканером.

Мультиперсонажность: активный персонаж — из
esi_characters.is_active.

Критерии приёмки:

Мок-тесты на каждый метод.

Ручной интеграционный тест с реальным SSO.

Тест: истёкший access_token триггерит refresh и retry.

Шаг 9. Расширение тестов
Зачем: библиотека — фундамент; её баги дороже всего.

Что сделать:

Property-based (Hypothesis) на _cache_key:
перестановка params → тот же ключ; None в params
выкидывается.

Параллельные get_all_pages: 10 страниц × 10 повторов,
проверить стабильность результата и отсутствие гонок
в кеше.

get_all_pages при X-Pages=0 — грациозная обработка.

Интеграционные smoke-тесты (за ESI_INTEGRATION=1):

/status/ — players, server_version.

/markets/10000002/orders/?type_id=34 — order_id,
price, volume_remain.

/markets/10000002/history/?type_id=34 — date,
volume, average.

Тест X-Compatibility-Date: клиент всегда отправляет.

Тест UA: без data/secrets.py и без явного UA →
RuntimeError.

Шаг 10. Производительность
Что сделать:

aiohttp.TCPConnector(limit=20, limit_per_host=20, ttl_dns_cache=300, force_close=False) — переиспользование
соединений.

Accept-Encoding: gzip (см. шаг 5).

max_concurrent — вынести в конфиг.

resp.json(content_type=None) (см. шаг 5).

Бенчмарк: 1000 запросов к /status/ с ETag; замерить
p50/p99 latency и tokens/sec.

Шаг 11. Документация


4. Порядок выполнения
Шаг	Название	Зависит от	Оценка
1	SQLiteETagCache	—	1 вечер
2	Слой репозитория	1	1 вечер
3	Телеметрия	2	1 вечер
4	Устойчивость и retry	1, 3	1 вечер
5	ESI-специфичные правила	2	0.5 вечера
6	Конфигурация	—	0.5 вечера
7	SSO (PKCE)	1, 6	2–3 вечера
8	Приватные эндпоинты	7	1 вечер
9	Расширение тестов	1–8	параллельно
10	Производительность	1, 4	1 вечер
11	Документация	1–10	параллельно
Критический путь до первого сканера рынка: шаги
1 → 2 → 3 → 4 → 5 → 6. После этого библиотека готова
к использованию в сканере. SSO (шаг 7) — отдельная ветка,
нужна только для приватных данных.

5. Критерии готовности ESI-клиента v1.0
□ ETag-кеш персистентный (SQLite), переживает перезапуск.
□ Типизированные методы для рыночных эндпоинтов
(Order, HistoryEntry, TypeInfo).
□ Телеметрия: tokens_spent_total, error_rate_window_1m,
лог в esi_request_log.
□ Retry с джиттером, circuit breaker, различение 404
от прочих 4xx.
□ Конфигурация в одном месте, валидация при старте.
□ SSO-флоу работает end-to-end (ручной тест).
□ Приватные эндпоинты (кошелёк, ордера, индустрия) рабочие.
□ Покрытие тестами: unit ≥ 90%, интеграционные smoke
на все публичные эндпоинты.
□ Документация: примеры для всех основных сценариев.
□ Бенчмарк: 1000 запросов с ETag без утечек памяти,
p99 < 500 ms.
Документ — живой. При появлении новых требований от сканера,
калькулятора или UI — дополнять, не переписывая существующие
шаги: они уже покрыты тестами и работают.