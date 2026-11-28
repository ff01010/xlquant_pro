import base64
import hashlib
from typing import Any
from unittest.mock import AsyncMock

import pytest

from src.server.services import wecom_notifier
from src.server.services.wecom_notifier import WecomNotifier

_PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"


class _FakeResponse:
  def __init__(self, body: dict, ok: bool = True) -> None:
    self._body = body
    self.is_success = ok
    self.status_code = 200 if ok else 500

  def json(self) -> dict:
    return self._body

  @property
  def text(self) -> str:
    return str(self._body)


class _FakeClient:
  def __init__(self, response: _FakeResponse) -> None:
    self._response = response
    self.posted: dict | None = None

  async def __aenter__(self) -> "_FakeClient":
    return self

  async def __aexit__(self, *_: Any) -> bool:
    return False

  async def post(self, url: str, json: dict | None = None, **_: Any) -> _FakeResponse:
    self.posted = json
    return self._response


@pytest.mark.asyncio
async def test_notify_renders_then_posts_image(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(wecom_notifier, "WECOM_WEBHOOK_URL", "https://qyapi.weixin.qq.com/x")
  render = AsyncMock(return_value=_PNG)
  monkeypatch.setattr(wecom_notifier, "render_pool_forecast_image", render)
  notifier = WecomNotifier()
  notifier._post_image = AsyncMock(return_value=True)

  ok = await notifier.notify_pool_forecast("user-1", "POSTCLOSE", "2026-08-10")

  assert ok is True
  render.assert_awaited_once_with("user-1", "POSTCLOSE", "2026-08-10")
  notifier._post_image.assert_awaited_once_with(_PNG)


@pytest.mark.asyncio
async def test_notify_skips_when_webhook_unconfigured(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(wecom_notifier, "WECOM_WEBHOOK_URL", "")
  notifier = WecomNotifier()
  notifier._post_image = AsyncMock()

  ok = await notifier.notify_pool_forecast("user-1", "POSTCLOSE", "2026-08-10")

  assert ok is False
  notifier._post_image.assert_not_awaited()


@pytest.mark.asyncio
async def test_notify_returns_false_when_render_fails(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(wecom_notifier, "WECOM_WEBHOOK_URL", "https://qyapi.weixin.qq.com/x")
  monkeypatch.setattr(
    wecom_notifier,
    "render_pool_forecast_image",
    AsyncMock(side_effect=RuntimeError("db down")),
  )
  notifier = WecomNotifier()
  notifier._post_image = AsyncMock()

  ok = await notifier.notify_pool_forecast("user-1", "POSTCLOSE", "2026-08-10")

  assert ok is False
  notifier._post_image.assert_not_awaited()


@pytest.mark.asyncio
async def test_notify_returns_false_when_image_post_fails(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(wecom_notifier, "WECOM_WEBHOOK_URL", "https://qyapi.weixin.qq.com/x")
  monkeypatch.setattr(wecom_notifier, "render_pool_forecast_image", AsyncMock(return_value=_PNG))
  notifier = WecomNotifier()
  notifier._post_image = AsyncMock(return_value=False)

  ok = await notifier.notify_pool_forecast("user-1", "POSTCLOSE", "2026-08-10")

  assert ok is False


@pytest.mark.asyncio
async def test_post_image_sends_base64_md5_payload(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(wecom_notifier, "WECOM_WEBHOOK_URL", "https://qyapi.weixin.qq.com/x")
  client = _FakeClient(_FakeResponse({"errcode": 0, "errmsg": "ok"}))
  monkeypatch.setattr(wecom_notifier.httpx, "AsyncClient", lambda timeout=15.0: client)

  ok = await WecomNotifier()._post_image(_PNG)

  assert ok is True
  assert client.posted["msgtype"] == "image"
  image = client.posted["image"]
  assert image["base64"] == base64.b64encode(_PNG).decode("ascii")
  assert image["md5"] == hashlib.md5(_PNG).hexdigest()


@pytest.mark.asyncio
async def test_post_image_returns_false_when_rejected(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(wecom_notifier, "WECOM_WEBHOOK_URL", "https://qyapi.weixin.qq.com/x")
  client = _FakeClient(_FakeResponse({"errcode": 93000, "errmsg": "invalid message"}))
  monkeypatch.setattr(wecom_notifier.httpx, "AsyncClient", lambda timeout=15.0: client)

  ok = await WecomNotifier()._post_image(_PNG)

  assert ok is False
