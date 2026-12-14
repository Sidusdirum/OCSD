from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.parse import urlencode

import aiohttp

logger = logging.getLogger(__name__)

ESI_BASE_URL = "https://esi.evetech.net/latest"
DEFAULT_APP_NAME = "OCSD Industry"
DEFAULT_APP_VERSION = "0.1.0"


def load_esi_contact_email() -> str | None:
    """Вернуть ESI_CONTACT_EMAIL из data/secrets.py, если он есть.

    data/ целиком в .gitignore — в свежем клоне или CI файла нет.
    В этом случае возвращаем None, а не падаем: unit-тестам почта не нужна.
    """
    try:
        from data.secrets import ESI_CONTACT_EMAIL
    except ImportError:
        return None
    email = (ESI_CONTACT_EMAIL or "").strip()
    return email or None


def build_user_agent(
        app_name: str = DEFAULT_APP_NAME,
        version: str = DEFAULT_APP_VERSION,
) -> str:
    """Сформировать User-Agent для ESI из data/secrets.py.

    CCP требует информативный User-Agent; неинформативные UA режутся
    лимитами и могут быть заблокированы. Поэтому отсутствие почты —
    ошибка конфигурации, а не тихий fallback.
    """
    email = load_esi_contact_email()
    if not email:
        raise RuntimeError(
            "ESI_CONTACT_EMAIL не найден. Создайте data/secrets.py со строкой "
            'ESI_CONTACT_EMAIL = "your.email@example.com" '
            "(папка data/ в .gitignore и в репозиторий не попадает)."
        )
    return f"{app_name}/{version} ({email})"


class ETagCacheProtocol(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, etag: str) -> None: ...
    async def delete(self, key: str) -> None: ...


class InMemoryETagCache:
    """Простой in-memory кеш. SQLite-версия — следующим шагом."""

    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self._store.get(key)

    async def set(self, key: str, etag: str) -> None:
        self._store[key] = etag

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)


class ESIError(Exception):
    pass


class ESIRateLimited(ESIError):
    pass


@dataclass
class RateLimitState:
    error_limit_remain: int = 100
    error_limit_reset: datetime | None = None
    rate_limit_remaining: int | None = None
    rate_limit_limit: int | None = None
    blocked_until: datetime | None = None

    def is_blocked(self) -> bool:
        if self.blocked_until is None:
            return False
        return datetime.now(timezone.utc) < self.blocked_until

    def seconds_until_unblocked(self) -> float:
        if self.blocked_until is None:
            return 0.0
        delta = (self.blocked_until - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)


class ESIClient:
    def __init__(
            self,
            user_agent: str | None = None,
            compatibility_date: str = "2026-06-09",
            *,
            base_url: str = ESI_BASE_URL,
            etag_cache: ETagCacheProtocol | None = None,
            session: aiohttp.ClientSession | None = None,
            max_retries: int = 3,
            retry_backoff_base: float = 1.0,
            request_timeout: float = 30.0,
    ) -> None:
        if user_agent is None:
            user_agent = build_user_agent()
        self.user_agent = user_agent
        self.compatibility_date = compatibility_date
        self.base_url = base_url.rstrip("/")
        self._etag_cache = etag_cache or InMemoryETagCache()
        self._session = session
        self._owns_session = session is None
        self.max_retries = max_retries
        self.retry_backoff_base = retry_backoff_base
        self.request_timeout = request_timeout
        self.rate_limit = RateLimitState()

    async def __aenter__(self) -> "ESIClient":
        await self._ensure_session()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def close(self) -> None:
        if self._session is not None and self._owns_session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or getattr(self._session, "closed", False):
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.request_timeout),
            )
            self._owns_session = True
        return self._session

    def _base_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "X-Compatibility-Date": self.compatibility_date,
            "Accept": "application/json",
        }

    @staticmethod
    def _cache_key(path: str, params: dict[str, Any] | None) -> str:
        if not params:
            return path
        items = sorted((k, str(v)) for k, v in params.items() if v is not None)
        return f"{path}?{urlencode(items)}"

    async def _wait_if_blocked(self) -> None:
        if self.rate_limit.is_blocked():
            wait_s = self.rate_limit.seconds_until_unblocked()
            logger.warning("ESI rate-limited; sleeping %.1fs", wait_s)
            await asyncio.sleep(wait_s)

    def _block_for(self, seconds: float) -> None:
        until = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        current = self.rate_limit.blocked_until
        if current is None or until > current:
            self.rate_limit.blocked_until = until

    def _update_rate_limit_from_headers(self, headers: Any) -> None:
        def _int(name: str) -> int | None:
            v = headers.get(name)
            if v is None:
                return None
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        err_remain = _int("X-ESI-Error-Limit-Remain")
        if err_remain is not None:
            self.rate_limit.error_limit_remain = err_remain

        err_reset = _int("X-ESI-Error-Limit-Reset")
        if err_reset is not None:
            self.rate_limit.error_limit_reset = (
                    datetime.now(timezone.utc) + timedelta(seconds=err_reset)
            )

        rl_remaining = _int("X-Ratelimit-Remaining")
        if rl_remaining is not None:
            self.rate_limit.rate_limit_remaining = rl_remaining

        rl_limit = _int("X-Ratelimit-Limit")
        if rl_limit is not None:
            self.rate_limit.rate_limit_limit = rl_limit

    async def _request_json(
            self,
            path: str,
            params: dict[str, Any] | None,
            *,
            use_etag: bool = True,
    ) -> tuple[Any | None, dict[str, str]]:
        await self._wait_if_blocked()
        session = await self._ensure_session()
        url = f"{self.base_url}{path}"
        cache_key = self._cache_key(path, params)

        base_headers = self._base_headers()
        if use_etag:
            etag = await self._etag_cache.get(cache_key)
            if etag:
                base_headers["If-None-Match"] = etag

        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 2):
            try:
                async with session.get(url, params=params, headers=base_headers) as resp:
                    self._update_rate_limit_from_headers(resp.headers)

                    if resp.status == 304:
                        return None, dict(resp.headers)

                    if resp.status == 200:
                        data = await resp.json()
                        if use_etag:
                            new_etag = resp.headers.get("ETag")
                            if new_etag:
                                await self._etag_cache.set(cache_key, new_etag)
                        return data, dict(resp.headers)

                    if resp.status in (420, 429):
                        retry_after = resp.headers.get("Retry-After")
                        if retry_after:
                            wait_s = float(retry_after)
                        else:
                            wait_s = float(resp.headers.get("X-ESI-Error-Limit-Reset", "60"))
                        self._block_for(wait_s)
                        if attempt > self.max_retries:
                            raise ESIRateLimited(
                                f"ESI rate limit ({resp.status}); retry after {wait_s:.0f}s"
                            )
                        logger.warning(
                            "ESI %s on %s; sleeping %.1fs then retrying",
                            resp.status, path, wait_s,
                        )
                        await asyncio.sleep(wait_s)
                        continue

                    if 500 <= resp.status < 600:
                        body = await resp.text()
                        last_error = ESIError(f"ESI {resp.status} on {url}: {body[:200]}")
                        if attempt > self.max_retries:
                            raise last_error
                        backoff = self.retry_backoff_base * (2 ** (attempt - 1))
                        logger.warning(
                            "ESI %s on %s; retry %d/%d in %.1fs",
                            resp.status, path, attempt, self.max_retries, backoff,
                        )
                        await asyncio.sleep(backoff)
                        continue

                    body = await resp.text()
                    raise ESIError(f"ESI {resp.status} on {url}: {body[:200]}")

            except aiohttp.ClientError as e:
                last_error = ESIError(f"Network failure on {url}: {e}")
                if attempt > self.max_retries:
                    raise last_error from e
                backoff = self.retry_backoff_base * (2 ** (attempt - 1))
                logger.warning(
                    "Network error on %s; retry %d/%d in %.1fs",
                    path, attempt, self.max_retries, backoff,
                )
                await asyncio.sleep(backoff)

        raise last_error or ESIError("Unexpected: request loop exhausted")

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any | None:
        """GET с ETag. Возвращает тело при 200, None при 304 (не изменилось)."""
        data, _ = await self._request_json(path, params, use_etag=True)
        return data

    async def get_all_pages(
            self,
            path: str,
            params: dict[str, Any] | None = None,
            *,
            max_concurrent: int = 4,
    ) -> list[Any]:
        """Собирает все страницы пагинированного эндпоинта. Всегда свежие данные."""
        params = dict(params or {})

        first_params = {**params, "page": 1}
        first_data, first_headers = await self._request_json(
            path, first_params, use_etag=False
        )
        if not isinstance(first_data, list):
            raise ESIError(
                f"Ожидался list от {path}, получено {type(first_data).__name__}"
            )

        try:
            total_pages = int(first_headers.get("X-Pages", "1"))
        except (TypeError, ValueError):
            total_pages = 1

        if total_pages <= 1:
            return first_data

        results: dict[int, list[Any]] = {1: first_data}
        semaphore = asyncio.Semaphore(max_concurrent)

        async def fetch_page(page_num: int) -> None:
            async with semaphore:
                page_params = {**params, "page": page_num}
                data, _ = await self._request_json(path, page_params, use_etag=False)
                results[page_num] = data if isinstance(data, list) else []

        await asyncio.gather(*(fetch_page(i) for i in range(2, total_pages + 1)))

        combined: list[Any] = []
        for i in range(1, total_pages + 1):
            combined.extend(results.get(i, []))
        return combined