import logging
from typing import Any

import httpx

from src.config.env import FEISHU_APP_ID, FEISHU_APP_SECRET, FEISHU_WEBHOOK_URL
from src.server.services.wecom_image_renderer import render_pool_forecast_image

logger = logging.getLogger(__name__)

_API_BASE = "https://open.feishu.cn/open-apis"


class FeishuNotifier:
  async def notify_pool_forecast(
    self, user_id: str, run_slot: str, target_date: str | None = None,
    *, assessment_ids: list[str] | None = None,
  ) -> bool:
    if not all((FEISHU_APP_ID, FEISHU_APP_SECRET, FEISHU_WEBHOOK_URL)):
      logger.warning("[FEISHU] Application credentials or webhook are missing; skipping push")
      return False
    try:
      image = await render_pool_forecast_image(
        user_id, run_slot, target_date, assessment_ids=assessment_ids,
      )
      async with httpx.AsyncClient(timeout=15.0) as client:
        token = await self._get_token(client)
        image_key = await self._upload_image(client, token, image)
        await self._send_image(client, image_key)
      return True
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
      logger.error("[FEISHU] Forecast image push failed: %s", type(error).__name__)
      return False
    except Exception:
      logger.exception("[FEISHU] Forecast image rendering or push failed")
      return False

  async def _get_token(self, client: httpx.AsyncClient) -> str:
    response = await client.post(
      f"{_API_BASE}/auth/v3/tenant_access_token/internal",
      json={"app_id": FEISHU_APP_ID, "app_secret": FEISHU_APP_SECRET},
    )
    body = self._checked_body(response, "authentication")
    token = body.get("tenant_access_token")
    if not isinstance(token, str) or not token:
      raise ValueError("Feishu did not return a tenant access token")
    return token

  async def _upload_image(self, client: httpx.AsyncClient, token: str, image: bytes) -> str:
    response = await client.post(
      f"{_API_BASE}/im/v1/images",
      headers={"Authorization": f"Bearer {token}"},
      data={"image_type": "message"},
      files={"image": ("forecast.png", image, "image/png")},
    )
    body = self._checked_body(response, "image upload")
    image_key = body.get("data", {}).get("image_key")
    if not isinstance(image_key, str) or not image_key:
      raise ValueError("Feishu did not return an image key")
    return image_key

  async def _send_image(self, client: httpx.AsyncClient, image_key: str) -> None:
    response = await client.post(
      FEISHU_WEBHOOK_URL,
      json={"msg_type": "image", "content": {"image_key": image_key}},
    )
    self._checked_body(response, "message send")

  @staticmethod
  def _checked_body(response: httpx.Response, operation: str) -> dict[str, Any]:
    body = response.json()
    if not response.is_success or not isinstance(body, dict) or body.get("code") != 0:
      code = body.get("code") if isinstance(body, dict) else "invalid response"
      logger.warning(
        "[FEISHU] %s rejected: HTTP %s, code %s", operation, response.status_code, code,
      )
      raise ValueError(f"Feishu {operation} failed")
    return body
