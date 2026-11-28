"""Push research-pool forecast results to a WeCom group bot."""

from __future__ import annotations

import base64
import hashlib
import logging
from typing import Any

import httpx

from src.config.env import WECOM_WEBHOOK_URL
from src.server.database.agent_forecast_assessment import get_latest_assessments
from src.server.services.ashare_research_service import AshareResearchService
from src.server.services.wecom_image_renderer import render_pool_forecast_image

logger = logging.getLogger(__name__)

_RUN_SLOT_LABELS = {
  "PREOPEN": "开盘前预测",
  "MIDDAY": "午间预测",
  "POSTCLOSE": "收盘后预测",
}

_REGIEM_LABELS = {
  "bull": "看多",
  "range": "震荡",
  "bear": "看空",
}

# 企微 markdown 支持标准色名：red/green/gray，也支持 info=绿/comment=灰/warning=橙红。
# A 股红涨绿跌：看多→红、震荡→灰、看空→绿。
_REGIEM_COLORS = {
  "bull": "red",
  "range": "gray",
  "bear": "green",
}


class WecomNotifier:
  """Assemble and deliver one batched forecast summary to a WeCom group bot."""

  async def notify_pool_forecast(
    self,
    user_id: str,
    run_slot: str,
    target_date: str | None = None,
  ) -> bool:
    """Render the latest pool forecast as a PNG and push it to the WeCom bot.

    Returns False when the webhook is unconfigured, rendering fails, or the
    image POST fails; never raises.
    """
    if not WECOM_WEBHOOK_URL:
      logger.warning("[WECOM] WECOM_WEBHOOK_URL not configured, skipping push")
      return False
    try:
      image_bytes = await render_pool_forecast_image(user_id, run_slot, target_date)
    except Exception as error:
      logger.error("[WECOM] render forecast image failed: %s", error)
      return False
    return await self._post_image(image_bytes)

  async def _post_image(self, image_bytes: bytes) -> bool:
    """Send an image message with base64 + md5 (group-bot webhook format)."""
    payload = {
      "msgtype": "image",
      "image": {
        "base64": base64.b64encode(image_bytes).decode("ascii"),
        "md5": hashlib.md5(image_bytes).hexdigest(),
      },
    }
    try:
      async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(WECOM_WEBHOOK_URL, json=payload)
        if not resp.is_success:
          logger.warning(
            "[WECOM] image non-2xx: status=%s body=%s",
            resp.status_code,
            resp.text[:200],
          )
          return False
        body = resp.json()
        # 企微机器人返回 {errcode:0, errmsg:"ok"} 表示成功
        if body.get("errcode") != 0:
          logger.warning("[WECOM] WeCom rejected image: %s", body.get("errmsg"))
          return False
        return True
    except Exception as error:
      logger.error("[WECOM] image request failed: %s", error)
      return False

  async def _build_markdown(
    self,
    user_id: str,
    run_slot: str,
    target_date: str | None,
  ) -> str:
    research = AshareResearchService()
    pool = await research.get_pool(include_forecast_availability=False)
    items = pool["items"]
    if not items:
      return self._title(run_slot, target_date) + "\n> 研究池为空，暂无预测结果。"
    symbols = [item["stock"]["symbol"] for item in items]
    assessments = await get_latest_assessments(user_id, symbols, run_slot, target_date)
    lines = [self._title(run_slot, target_date)]
    counts = {"bull": 0, "range": 0, "bear": 0}
    unavailable = 0
    for item in items:
      stock = item["stock"]
      row = assessments.get(stock["symbol"].upper())
      line, regime = self._stock_line(stock["name"], row)
      if line is None:
        unavailable += 1
        continue
      counts[regime] += 1
      lines.append(line)
    lines.insert(1, self._summary_line(counts))
    if unavailable:
      lines.append(f"\n> 另有 {unavailable} 只标的本次未生成预测。")
    return "\n".join(lines)

  def _title(self, run_slot: str, target_date: str | None) -> str:
    label = _RUN_SLOT_LABELS.get(run_slot, run_slot)
    date_part = f"（{target_date}）" if target_date else f"（{self._today()}）"
    return f"# {label}{date_part}"

  @staticmethod
  def _today() -> str:
    """Today's date in Asia/Shanghai, used when the caller omits target_date."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")

  def _summary_line(self, counts: dict[str, int]) -> str:
    """One compact line: colored counts per direction."""
    parts = []
    for regime in ("bull", "range", "bear"):
      color = _REGIEM_COLORS[regime]
      parts.append(f"<font color=\"{color}\">{_REGIEM_LABELS[regime]} {counts[regime]}</font>")
    return "  ".join(parts)

  def _stock_line(self, name: str, row: dict[str, Any] | None) -> tuple[str | None, str]:
    """Render one stock compactly on a single line, or None when missing.

    Returns (line, regime) so the caller can tally direction counts.
    """
    if row is None:
      return None, "range"
    conclusion = row.get("conclusion")
    if not isinstance(conclusion, dict):
      return None, "range"
    view = conclusion.get("research_view")
    if not isinstance(view, dict):
      return None, "range"
    regime = str(view.get("regime") or "range")
    color = _REGIEM_COLORS.get(regime, "comment")
    regime_label = _REGIEM_LABELS.get(regime, regime)
    return f"**{name}** <font color=\"{color}\">{regime_label}</font>", regime

  async def _post(self, content: str) -> bool:
    payload = {
      "msgtype": "markdown",
      "markdown": {"content": content},
    }
    try:
      async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(WECOM_WEBHOOK_URL, json=payload)
        if not resp.is_success:
          logger.warning(
            "[WECOM] Non-2xx response: status=%s body=%s",
            resp.status_code,
            resp.text[:200],
          )
          return False
        body = resp.json()
        # 企微机器人返回 {errcode:0, errmsg:"ok"} 表示成功
        if body.get("errcode") != 0:
          logger.warning("[WECOM] WeCom rejected push: %s", body.get("errmsg"))
          return False
        return True
    except Exception as error:
      logger.error("[WECOM] Request failed: %s", error)
      return False
