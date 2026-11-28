"""研究中心双来源回测身份兑换测试。"""

from typing import Any

import pytest
from fastapi import HTTPException

from src.server.auth import research_session
from src.server.app import research_auth


def test_configuration_rejects_partial_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        research_session,
        "_BACKTEST_SOURCES",
        {"local": ("http://local:8000", ""), "server": ("", "")},
    )

    with pytest.raises(ValueError, match="local"):
        research_session.validate_research_auth_configuration()


@pytest.mark.asyncio
async def test_exchange_uses_selected_source(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class Response:
        status_code = 200

        @staticmethod
        def json() -> dict[str, Any]:
            return {
                "backtestUserId": "user-1",
                "role": "user",
                "jti": "exchange-1",
                "active": True,
                "expiresAt": "2026-09-03T00:00:00Z",
            }

    class Client:
        def __init__(self, timeout: float) -> None:
            captured["timeout"] = timeout

        async def __aenter__(self) -> "Client":
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def post(self, url: str, **kwargs: Any) -> Response:
            captured["url"] = url
            captured["headers"] = kwargs["headers"]
            return Response()

    monkeypatch.setattr(
        research_session,
        "_BACKTEST_SOURCES",
        {"local": ("http://local:8000", "local-token"), "server": ("http://server:8000", "server-token")},
    )
    monkeypatch.setattr(research_session.httpx, "AsyncClient", Client)

    principal = await research_session.exchange_authorization_code("a" * 32, "b" * 16, "server")

    assert captured["url"] == "http://server:8000/internal/v1/research-identity/exchange"
    assert captured["headers"] == {"X-Service-Token": "server-token"}
    assert principal.backtest_source == "server"


def test_parse_session_accepts_legacy_cookie_without_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_session, "_SESSION_SECRET", "s" * 32)
    principal = research_session.ResearchPrincipal("user-1", "user", "exchange-1")

    restored = research_session.parse_session(research_session.create_session(principal))

    assert restored is not None
    assert restored.backtest_source == "legacy"


@pytest.mark.asyncio
async def test_session_summary_and_exit_use_originating_backtest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        research_auth,
        "_BACKTEST_WEB_URLS",
        {"legacy": "http://legacy", "local": "http://local:28601", "server": "https://server.example"},
    )
    principal = research_session.ResearchPrincipal("user-1", "user", "exchange-1", "server")

    summary = await research_auth.get_research_session(principal)
    response = await research_auth.exit_research_session(principal)

    assert summary == {
        "userId": "user-1",
        "role": "user",
        "source": "server",
        "returnUrl": "https://server.example",
    }
    assert response.body == b'{"returnUrl":"https://server.example"}'
    assert "xlquant_research_session=\"\"" in response.headers["set-cookie"]


def test_return_url_rejects_unconfigured_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_auth, "_BACKTEST_WEB_URLS", {"server": ""})

    with pytest.raises(HTTPException, match="返回地址尚未配置"):
        research_auth._return_url("server")
