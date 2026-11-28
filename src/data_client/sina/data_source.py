"""Sina snapshot fallback implemented through AkShare."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_SINA_INTERVALS = {"1min": 1, "5min": 5, "15min": 15, "30min": 30, "1hour": 60}


def _code(symbol: str) -> str:
  code = symbol.strip().upper().split(".", maxsplit=1)[0]
  if len(code) != 6 or not code.isdigit():
    raise ValueError(f"Unsupported A-share symbol: {symbol}")
  return code


def _to_float(value: Any) -> float | None:
  return float(value) if value is not None else None


def _sina_symbol(code: str) -> str:
  if code.startswith(("5", "6", "9")):
    return f"sh{code}"
  if code.startswith("8"):
    return f"bj{code}"
  return f"sz{code}"


def _fetch_snapshot_payload(symbols: list[str]) -> str:
  url = f"https://hq.sinajs.cn/list={','.join(symbols)}"
  request = Request(
    url,
    headers={
      "Referer": "https://finance.sina.com.cn/",
      "User-Agent": "Mozilla/5.0",
    },
  )
  with urlopen(request, timeout=5) as response:  # noqa: S310 - fixed public provider URL
    return response.read().decode("gbk", errors="ignore")


def _fetch_kline_payload(symbol: str, interval: int) -> str:
  url = (
    "https://quotes.sina.cn/cn/api/json_v2.php/"
    f"CN_MarketDataService.getKLineData?symbol={symbol}&scale={interval}&ma=no&datalen=1023"
  )
  request = Request(url, headers={"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"})
  with urlopen(request, timeout=8) as response:  # noqa: S310 - fixed public provider URL
    return response.read().decode("utf-8")


def _kline_timestamp(value: str) -> int:
  timestamp = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_SHANGHAI_TZ)
  return int(timestamp.timestamp() * 1000)


class SinaDataSource:
  """将新浪 A 股实时快照与分钟K线统一为行情数据协议。"""

  async def get_snapshots(
    self,
    symbols: list[str],
    asset_type: str = "stocks",
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    if asset_type == "indexes":
      return []

    requested = {_code(symbol): symbol.strip().upper() for symbol in symbols if symbol.strip()}
    if not requested:
      return []

    requested_by_sina = {_sina_symbol(code): (code, symbol) for code, symbol in requested.items()}
    payload = await asyncio.to_thread(_fetch_snapshot_payload, list(requested_by_sina))
    snapshots: list[dict[str, Any]] = []
    for match in re.finditer(r'var hq_str_([^=]+)="([^"]*)";', payload):
      sina_symbol, values = match.groups()
      requested_item = requested_by_sina.get(sina_symbol)
      if requested_item is None:
        continue
      code, symbol = requested_item
      fields = values.split(",")
      if len(fields) < 9 or not fields[0].strip():
        continue
      previous_close = _to_float(fields[2])
      price = _to_float(fields[3])
      change = price - previous_close if price is not None and previous_close is not None else None
      change_percent = change / previous_close * 100 if change is not None and previous_close else None
      snapshots.append(
        {
          "symbol": symbol,
          "name": fields[0].strip() or requested[code],
          "price": price,
          "change": change,
          "change_percent": change_percent,
          "previous_close": previous_close,
          "open": _to_float(fields[1]),
          "high": _to_float(fields[4]),
          "low": _to_float(fields[5]),
          "volume": _to_float(fields[8]),
          "market_status": "unknown",
        }
      )
    return snapshots

  async def get_intraday(
    self,
    symbol: str,
    interval: str,
    from_date: str | None = None,
    to_date: str | None = None,
    is_index: bool = False,
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    if is_index:
      return []
    scale = _SINA_INTERVALS.get(interval)
    if scale is None:
      raise ValueError(f"Sina does not support interval={interval}")
    payload = await asyncio.to_thread(_fetch_kline_payload, _sina_symbol(_code(symbol)), scale)
    raw_rows = json.loads(payload)
    if not isinstance(raw_rows, list):
      raise ValueError("Sina returned an invalid intraday payload")
    lower_bound = (from_date or "")[:10]
    upper_bound = (to_date or "")[:10]
    bars: list[dict[str, Any]] = []
    for row in raw_rows:
      row_time = str(row.get("day", ""))
      if not row_time or (lower_bound and row_time[:10] < lower_bound) or (upper_bound and row_time[:10] > upper_bound):
        continue
      bars.append(
        {
          "time": _kline_timestamp(row_time),
          "open": _to_float(row.get("open")),
          "high": _to_float(row.get("high")),
          "low": _to_float(row.get("low")),
          "close": _to_float(row.get("close")),
          "volume": _to_float(row.get("volume")),
          "amount": _to_float(row.get("amount")),
        }
      )
    return bars

  async def get_daily(
    self,
    symbol: str,
    from_date: str | None = None,
    to_date: str | None = None,
    is_index: bool = False,
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    raise ValueError("Sina fallback only supports A-share snapshots")

  async def get_market_status(self, user_id: str | None = None) -> dict[str, Any]:
    return {"market_status": "unknown"}

  async def close(self) -> None:
    return None
