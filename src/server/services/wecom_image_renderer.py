"""Render the research-pool forecast board as a PNG for WeCom image push.

The layout mirrors web/src/pages/TrendForecast/ResearchPoolForecastOverview.tsx:
a dark theme, a header band, and a card grid where each stock shows its symbol,
confidence badge, name, direction, probabilities, and target date.

All functions here are synchronous (matplotlib draws the board headlessly);
callers read the forecast rows themselves and pass normalized entries in.
"""

from __future__ import annotations

import logging
import math
from io import BytesIO
from typing import Any

import matplotlib

matplotlib.use("Agg")  # headless renderer for the backend container

from matplotlib import font_manager
from matplotlib import pyplot as plt
from matplotlib.patches import FancyBboxPatch

from src.server.database.agent_forecast_assessment import get_latest_assessments
from src.server.services.ashare_research_service import AshareResearchService

logger = logging.getLogger(__name__)

# 时段标识（与 wecom_notifier._RUN_SLOT_LABELS 保持一致）
_RUN_SLOT_LABELS = {
  "PREOPEN": "开盘前",
  "MIDDAY": "午间",
  "POSTCLOSE": "收盘后",
}

# A 股红涨绿跌：看多→红、震荡→灰、看空→绿
_REGIEM_COLORS = {
  "bull": "#E0483E",
  "range": "#8A8A8A",
  "bear": "#2E9E5B",
}

# 前端深色主题配色（web/src/styles/tokens.css :root）
_BG_PAGE = "#000000"
_BG_CARD = "#0F0F0F"
_BG_INPUT = "#141414"
_BORDER_MUTED = "#262626"
_TEXT_PRIMARY = "#FFFFFF"
_TEXT_SECONDARY = "#999999"
_ACCENT_PRIMARY = "#4161A4"
_PROFIT = "#0FEDBE"
_LOSS = "#FF383C"

_FONT_CANDIDATES = ["Microsoft YaHei", "WenQuanYi Zen Hei", "DejaVu Sans"]

_HEADER_HEIGHT = 110
_CARD_GAP = 14
_CARD_MIN_WIDTH = 200
_CARD_MIN_HEIGHT = 168
_PADDING = 24
_MAX_COLS = 4


async def render_pool_forecast_image(
  user_id: str,
  run_slot: str,
  target_date: str | None = None,
  *,
  assessment_ids: list[str] | None = None,
) -> bytes:
  """Read the latest pool forecast and return a PNG of the card board."""
  research = AshareResearchService()
  pool = await research.get_pool(include_forecast_availability=False)
  items = pool["items"]
  if not items:
    entries: list[dict[str, Any]] = []
  else:
    symbols = [item["stock"]["symbol"] for item in items]
    assessments = await get_latest_assessments(
      user_id, symbols, run_slot, target_date, assessment_ids=assessment_ids,
    )
    if assessment_ids is not None:
      assessments = {
        symbol: row for symbol, row in assessments.items()
        if row["status"] == "completed" and row.get("reference_date") is not None
        and (price := float(row.get("reference_price") or 0)) > 0 and math.isfinite(price)
      }
      items = [item for item in items if item["stock"]["symbol"].upper() in assessments]
    entries = build_entries(items, assessments)
  if assessment_ids is not None:
    entries = [entry for entry in entries if entry["available"]]
    if not entries:
      raise ValueError("当前批次无带有效参考价的可推送预测")
  return render_board_image(entries, run_slot, target_date)


def build_entries(
  pool_items: list[dict[str, Any]],
  rows: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
  """Normalize pool items + assessment rows into render entries."""
  entries: list[dict[str, Any]] = []
  for item in pool_items:
    stock = item["stock"]
    symbol = stock["symbol"]
    entry: dict[str, Any] = {
      "symbol": symbol,
      "name": stock.get("name") or symbol,
      "available": False,
      "regime": None,
      "confidence": None,
      "bull": None,
      "range": None,
      "bear": None,
      "target_date": None,
    }
    row = rows.get(symbol.upper())
    if row is not None:
      conclusion = row.get("conclusion")
      if isinstance(conclusion, dict):
        view = conclusion.get("research_view")
        if isinstance(view, dict):
          entry["available"] = True
          entry["regime"] = view.get("regime")
          entry["confidence"] = view.get("confidence")
          entry["bull"] = view.get("bull")
          entry["range"] = view.get("range")
          entry["bear"] = view.get("bear")
          entry["target_date"] = row.get("target_date")
    entries.append(entry)
  return entries


def render_board_image(
  entries: list[dict[str, Any]],
  run_slot: str,
  target_date: str | None = None,
) -> bytes:
  """Draw the card grid and return PNG bytes."""
  _setup_font()
  figure = _draw_board(entries, run_slot, target_date)
  buffer = BytesIO()
  figure.savefig(buffer, format="png", dpi=120, facecolor=_BG_PAGE)
  plt.close(figure)
  return buffer.getvalue()


def _setup_font() -> None:
  available = {f.name for f in font_manager.fontManager.ttflist}
  for family in _FONT_CANDIDATES:
    if family in available:
      plt.rcParams["font.family"] = family
      return
  plt.rcParams["font.family"] = "DejaVu Sans"


def _draw_board(
  entries: list[dict[str, Any]],
  run_slot: str,
  target_date: str | None,
) -> Any:
  if not entries:
    entries = [{"symbol": "-", "name": "研究池为空", "available": False}]
  cols = max(1, min(len(entries), _MAX_COLS))
  rows_count = max(1, -(-len(entries) // cols))
  card_width = _CARD_MIN_WIDTH
  card_height = _CARD_MIN_HEIGHT
  figure_width = _PADDING * 2 + cols * card_width + (cols - 1) * _CARD_GAP
  figure_height = (
    _HEADER_HEIGHT
    + rows_count * card_height
    + (rows_count - 1) * _CARD_GAP
    + _PADDING
  )
  figure, axes = plt.subplots(figsize=(figure_width / 100, figure_height / 100), dpi=120)
  # 数据坐标铺满整个画布，避免默认子图内嵌边距造成不均等留白。
  # y 轴翻转：更大的 y = 更靠下，便于用"距顶部"偏移直接排版。
  axes.set_position([0, 0, 1, 1])
  axes.set_facecolor(_BG_PAGE)
  axes.set_xlim(0, figure_width)
  axes.set_ylim(figure_height, 0)
  axes.axis("off")
  _draw_header(axes, figure_width, run_slot, target_date)
  for index, entry in enumerate(entries):
    row_idx, col_idx = divmod(index, cols)
    x = _PADDING + col_idx * (card_width + _CARD_GAP)
    y = _HEADER_HEIGHT + row_idx * (card_height + _CARD_GAP)
    _draw_card(axes, entry, x, y, card_width, card_height)
  return figure


def _draw_header(axes: Any, figure_width: float, run_slot: str, target_date: str | None) -> None:
  """标题栏：小字英文标签 + 大字中文标题（含时段与日期）+ 分隔线（y 为距顶部偏移）。"""
  axes.text(24, 20, "POOL FORECAST BOARD", color=_ACCENT_PRIMARY, fontsize=13, fontweight="bold", fontfamily="monospace")
  slot_label = _RUN_SLOT_LABELS.get(run_slot, "研究池")
  date_part = f"（{target_date}）" if target_date else ""
  axes.text(24, 52, f"{slot_label}预测总览{date_part}", color=_TEXT_PRIMARY, fontsize=26, fontweight="bold")
  axes.plot([0, figure_width], [_HEADER_HEIGHT - 10, _HEADER_HEIGHT - 10], color=_BORDER_MUTED, linewidth=1)


def _draw_card(axes: Any, entry: dict[str, Any], x: float, y: float, w: float, h: float) -> None:
  """Draw one forecast card at the given top-left corner (y 为距顶部偏移)."""
  border_color = _PROFIT if entry["available"] else _LOSS
  axes.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=8", facecolor=_BG_CARD, edgecolor=_BORDER_MUTED, linewidth=1))
  axes.add_patch(FancyBboxPatch((x, y), w, 5, boxstyle="round,pad=0,rounding_size=0", facecolor=border_color, edgecolor="none"))

  axes.text(x + 14, y + 14, entry["symbol"], color=_TEXT_SECONDARY, fontsize=11, fontfamily="monospace")
  if entry["available"]:
    confidence = entry["confidence"] or "low"
    label = f"置信度 {confidence}"
    badge_color = _PROFIT if confidence != "low" else _TEXT_SECONDARY
  else:
    label = "暂不可用"
    badge_color = _LOSS
  axes.text(x + w - 14, y + 14, label, color=badge_color, fontsize=10, fontweight="bold", ha="right")

  axes.text(x + 14, y + 42, entry["name"], color=_TEXT_PRIMARY, fontsize=17, fontweight="bold")
  regime = entry["regime"]
  if regime:
    regime_label = {"bull": "看多", "range": "震荡", "bear": "看空"}.get(regime, regime)
    regime_color = _REGIEM_COLORS.get(regime, _TEXT_SECONDARY)
    axes.text(x + 14, y + 78, regime_label, color=regime_color, fontsize=24, fontweight="bold")

  if entry["bull"] is not None:
    _draw_probabilities(axes, entry, x, y, w, h)

  target = entry["target_date"]
  footer = f"目标日 {target}" if target else "等待数据"
  axes.text(x + 14, y + h - 16, footer, color=_TEXT_SECONDARY, fontsize=10)


def _draw_probabilities(
  axes: Any,
  entry: dict[str, Any],
  x: float,
  y: float,
  w: float,
  h: float,
) -> None:
  """Draw the 多/锯/空 probability strip near the card bottom."""
  cell_width = (w - 28) / 3
  cell_top = y + h - 60
  for index, (key, label) in enumerate((("bull", "多"), ("range", "锯"), ("bear", "空"))):
    value = entry.get(key)
    text = f"{label} {value * 100:.0f}%" if isinstance(value, (int, float)) else f"{label} --"
    cell_x = x + 14 + index * cell_width
    axes.add_patch(FancyBboxPatch((cell_x, cell_top), cell_width - 2, 22, boxstyle="round,pad=0,rounding_size=4", facecolor=_BG_INPUT, edgecolor=_BORDER_MUTED, linewidth=0.5))
    color = _REGIEM_COLORS.get(entry["regime"]) if index == 0 else _TEXT_SECONDARY
    axes.text(cell_x + cell_width / 2, cell_top + 11, text, color=color, fontsize=11, fontweight="bold", ha="center", va="center")
