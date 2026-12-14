from __future__ import annotations

import os
import sys
import types
from unittest.mock import AsyncMock, patch

import pytest

from src.esi.client import (
    ESIClient,
    ESIError,
    ESIRateLimited,
    build_user_agent,
    load_esi_contact_email,
)


class MockResponse:
    def __init__(self, status: int, *, json_data=None, text: str = "", headers=None):
        self.status = status
        self._json = json_data
        self._text = text
        self.headers = headers or {}

    async def json(self):
        return self._json

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class MockSession:
    def __init__(self):
        self._responses: list[MockResponse] = []
        self.calls: list[dict] = []
        self.closed = False

    def queue(self, response: MockResponse) -> None:
        self._responses.append(response)

    def get(self, url, *, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers or {}})
        if not self._responses:
            raise RuntimeError(f"Нет запланированного ответа для {url}")
        return self._responses.pop(0)

    async def close(self):
        self.closed = True


def make_client(session=None) -> ESIClient:
    return ESIClient(
        user_agent="TestApp/1.0 (test@example.com)",
        session=session,
        max_retries=2,
        retry_backoff_base=0.0,
    )


# --- unit: существующее поведение ---


@pytest.mark.asyncio
async def test_headers_sent():
    session = MockSession()
    client = make_client(session)
    session.queue(MockResponse(200, json_data={"ok": True}))

    await client.get("/status/")

    headers = session.calls[0]["headers"]
    assert headers["User-Agent"] == "TestApp/1.0 (test@example.com)"
    assert headers["X-Compatibility-Date"] == "2026-06-09"
    assert headers["Accept"] == "application/json"


@pytest.mark.asyncio
async def test_etag_200_then_304():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(200, json_data=[{"order_id": 1}], headers={"ETag": '"v1"'}))
    result = await client.get("/markets/10000002/orders/", params={"type_id": 34})
    assert result == [{"order_id": 1}]
    assert "If-None-Match" not in session.calls[0]["headers"]

    session.queue(MockResponse(304, headers={"ETag": '"v1"'}))
    result = await client.get("/markets/10000002/orders/", params={"type_id": 34})
    assert result is None
    assert session.calls[1]["headers"]["If-None-Match"] == '"v1"'


@pytest.mark.asyncio
async def test_etag_key_stable_for_param_order():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(200, json_data=[], headers={"ETag": '"abc"'}))
    await client.get("/x/", params={"a": 1, "b": 2})

    session.queue(MockResponse(304, headers={"ETag": '"abc"'}))
    await client.get("/x/", params={"b": 2, "a": 1})

    assert session.calls[1]["headers"]["If-None-Match"] == '"abc"'


@pytest.mark.asyncio
async def test_429_waits_and_retries():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(429, headers={"Retry-After": "1"}))
    session.queue(MockResponse(200, json_data={"ok": True}))

    with patch("src.esi.client.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        result = await client.get("/test")
        assert result == {"ok": True}
        mock_sleep.assert_any_await(1.0)


@pytest.mark.asyncio
async def test_420_waits_and_retries():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(420, headers={"X-ESI-Error-Limit-Reset": "60"}))
    session.queue(MockResponse(200, json_data={"ok": True}))

    with patch("src.esi.client.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        result = await client.get("/test")
        assert result == {"ok": True}
        mock_sleep.assert_any_await(60.0)


@pytest.mark.asyncio
async def test_429_exhausts_retries_and_raises():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(429, headers={"Retry-After": "1"}))
    session.queue(MockResponse(429, headers={"Retry-After": "1"}))
    session.queue(MockResponse(429, headers={"Retry-After": "1"}))

    with patch("src.esi.client.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(ESIRateLimited):
            await client.get("/test")


@pytest.mark.asyncio
async def test_5xx_retries_then_succeeds():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(500, text="boom"))
    session.queue(MockResponse(502, text="bad gateway"))
    session.queue(MockResponse(200, json_data={"ok": True}))

    with patch("src.esi.client.asyncio.sleep", new_callable=AsyncMock):
        result = await client.get("/test")
        assert result == {"ok": True}


@pytest.mark.asyncio
async def test_5xx_exhausts_and_raises():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(500, text="boom"))
    session.queue(MockResponse(500, text="boom"))
    session.queue(MockResponse(500, text="boom"))

    with patch("src.esi.client.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(ESIError):
            await client.get("/test")


@pytest.mark.asyncio
async def test_4xx_raises_immediately_no_retry():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(404, text="not found"))
    with pytest.raises(ESIError, match="404"):
        await client.get("/test")
    assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_rate_limit_headers_captured():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(
        200,
        json_data={},
        headers={
            "X-ESI-Error-Limit-Remain": "87",
            "X-Ratelimit-Remaining": "11998",
            "X-Ratelimit-Limit": "12000",
        },
    ))
    await client.get("/test")

    assert client.rate_limit.error_limit_remain == 87
    assert client.rate_limit.rate_limit_remaining == 11998
    assert client.rate_limit.rate_limit_limit == 12000


@pytest.mark.asyncio
async def test_get_all_pages_single_page():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(200, json_data=[{"id": 1}], headers={"X-Pages": "1"}))
    result = await client.get_all_pages("/markets/10000002/orders/")
    assert result == [{"id": 1}]
    assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_get_all_pages_multiple_pages():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(
        200, json_data=[{"id": 1}, {"id": 2}], headers={"X-Pages": "3"},
    ))
    session.queue(MockResponse(200, json_data=[{"id": 3}, {"id": 4}]))
    session.queue(MockResponse(200, json_data=[{"id": 5}]))

    result = await client.get_all_pages("/markets/10000002/orders/", max_concurrent=2)
    assert result == [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}, {"id": 5}]
    assert len(session.calls) == 3


@pytest.mark.asyncio
async def test_get_all_pages_does_not_use_etag():
    session = MockSession()
    client = make_client(session)

    session.queue(MockResponse(200, json_data=[], headers={"X-Pages": "1", "ETag": '"v1"'}))
    await client.get_all_pages("/test/")

    assert "If-None-Match" not in session.calls[0]["headers"]


# --- unit: чтение секрета и построение UA ---


def _install_fake_secrets(monkeypatch, email: str) -> None:
    fake_secrets = types.ModuleType("data.secrets")
    fake_secrets.ESI_CONTACT_EMAIL = email
    fake_data = types.ModuleType("data")
    fake_data.secrets = fake_secrets
    monkeypatch.setitem(sys.modules, "data", fake_data)
    monkeypatch.setitem(sys.modules, "data.secrets", fake_secrets)


def test_load_esi_contact_email_reads_secrets(monkeypatch):
    _install_fake_secrets(monkeypatch, "pilot@example.com")
    assert load_esi_contact_email() == "pilot@example.com"


def test_load_esi_contact_email_missing_module(monkeypatch):
    # None в sys.modules говорит import-системе, что модуль импортировать нельзя
    monkeypatch.setitem(sys.modules, "data", None)
    monkeypatch.setitem(sys.modules, "data.secrets", None)
    assert load_esi_contact_email() is None


def test_load_esi_contact_email_empty_string(monkeypatch):
    _install_fake_secrets(monkeypatch, "   ")
    assert load_esi_contact_email() is None


def test_build_user_agent_with_email(monkeypatch):
    monkeypatch.setattr("src.esi.client.load_esi_contact_email", lambda: "pilot@example.com")
    ua = build_user_agent()
    assert ua == "EveMarketRadar/0.1.0 (pilot@example.com)"


def test_build_user_agent_without_email(monkeypatch):
    monkeypatch.setattr("src.esi.client.load_esi_contact_email", lambda: None)
    with pytest.raises(RuntimeError, match="ESI_CONTACT_EMAIL"):
        build_user_agent()


def test_client_picks_up_user_agent_from_secrets(monkeypatch):
    monkeypatch.setattr("src.esi.client.load_esi_contact_email", lambda: "pilot@example.com")
    client = ESIClient()  # без явного user_agent
    assert client.user_agent == "EveMarketRadar/0.1.0 (pilot@example.com)"


# --- integration: реальный ESI ---


@pytest.mark.integration
@pytest.mark.asyncio
async def test_real_esi_status():
    if not os.environ.get("ESI_INTEGRATION"):
        pytest.skip("Установите ESI_INTEGRATION=1 для запуска интеграционных тестов")

    try:
        user_agent = build_user_agent()
    except RuntimeError as e:
        pytest.skip(f"data/secrets.py не настроен: {e}")

    async with ESIClient(user_agent=user_agent) as client:
        status = await client.get("/status/")
        assert status is not None
        assert "players" in status
        assert "server_version" in status