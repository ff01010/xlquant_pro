"""AkShare implementation used only to supplement local A-share data gaps."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time
from typing import Any, Callable
from zoneinfo import ZoneInfo

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_INDEX_PREFIXES = {"000001": "sh", "399001": "sz", "399006": "sz", "000300": "sh", "000688": "sh"}


def _code(symbol: str) -> str:
  code = symbol.strip().upper().split(".", maxsplit=1)[0]
  if len(code) != 6 or not code.isdigit():
    raise ValueError(f"Unsupported A-share symbol: {symbol}")
  return code


def _value(row: dict[str, Any], *names: str) -> Any:
  for name in names:
    value = row.get(name)
    if value is not None:
      return value
  return None


def _to_float(value: Any) -> float | None:
  return float(value) if value is not None else None


def _to_time(value: Any) -> int:
  timestamp = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
  if isinstance(timestamp, str):
    timestamp = datetime.fromisoformat(timestamp)
  if isinstance(timestamp, date) and not isinstance(timestamp, datetime):
    timestamp = datetime.combine(timestamp, time(15))
  if timestamp.tzinfo is None:
    timestamp = timestamp.replace(tzinfo=_SHANGHAI_TZ)
  return int(timestamp.timestamp() * 1000)


class AkshareDataSource:
  """Adapt AkShare's synchronous Eastmoney endpoints to the common contract."""

  async def _run(self, callback: Callable[..., Any], **kwargs: Any) -> list[dict[str, Any]]:
    frame = await asyncio.to_thread(callback, **kwargs)
    return frame.to_dict("records")

  def _normalize_bars(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bars = [
      {
        "time": _to_time(_value(row, "时间", "日期", "date", "datetime")),
        "open": _to_float(_value(row, "开盘", "open")),
        "high": _to_float(_value(row, "最高", "high")),
        "low": _to_float(_value(row, "最低", "low")),
        "close": _to_float(_value(row, "收盘", "close")),
        "volume": _to_float(_value(row, "成交量", "volume")),
        "amount": _to_float(_value(row, "成交额", "amount")),
      }
      for row in rows
    ]
    return sorted(bars, key=lambda item: item["time"])

  async def get_intraday(
    self,
    symbol: str,
    interval: str,
    from_date: str | None = None,
    to_date: str | None = None,
    is_index: bool = False,
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    import akshare as ak

    code = _code(symbol)
    period = {"1min": "1", "5min": "5", "15min": "15", "30min": "30", "1hour": "60"}.get(interval)
    if period is None:
      raise ValueError(f"AkShare does not support interval={interval}")
    start_date = from_date.replace("T", " ") if from_date else "1979-09-01 09:30:00"
    end_date = to_date.replace("T", " ") if to_date else "2222-01-01 15:00:00"
    if is_index:
      rows = await self._run(
        ak.index_zh_a_hist_min_em,
        symbol=code,
        period=period,
        start_date=start_date,
        end_date=end_date,
      )
    else:
      rows = await self._run(
        ak.stock_zh_a_hist_min_em,
        symbol=code,
        period=period,
        start_date=start_date,
        end_date=end_date,
        adjust="",
      )
    return self._normalize_bars(rows)

  async def get_daily(
    self,
    symbol: str,
    from_date: str | None = None,
    to_date: str | None = None,
    is_index: bool = False,
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    import akshare as ak

    code = _code(symbol)
    start_date = (from_date or "1979-09-01")[:10].replace("-", "")
    end_date = (to_date or datetime.now(_SHANGHAI_TZ).date().isoformat())[:10].replace("-", "")
    if is_index:
      prefix = _INDEX_PREFIXES.get(code, "sh" if code.startswith("0") else "sz")
      rows = await self._run(ak.stock_zh_index_daily_em, symbol=f"{prefix}{code}")
      rows = [row for row in rows if start_date <= str(_value(row, "date", "日期")).replace("-", "") <= end_date]
    else:
      try:
        rows = await self._run(
          ak.stock_zh_a_hist,
          symbol=code,
          period="daily",
          start_date=start_date,
          end_date=end_date,
          adjust="",
        )
      except Exception:
        prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
        rows = await self._run(
          ak.stock_zh_a_hist_tx,
          symbol=f"{prefix}{code}",
          start_date=start_date,
          end_date=end_date,
          adjust="",
          timeout=15,
        )
    return self._normalize_bars(rows)

  async def get_snapshots(
    self,
    symbols: list[str],
    asset_type: str = "stocks",
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    import akshare as ak

    requested = {_code(symbol): symbol.strip().upper() for symbol in symbols if symbol.strip()}
    if not requested:
      return []
    if asset_type == "indexes":
      rows = await asyncio.wait_for(
        self._run(ak.stock_zh_index_spot_em, symbol="沪深重要指数"),
        timeout=5,
      )
    else:
      rows = await asyncio.wait_for(self._run(ak.stock_zh_a_spot_em), timeout=5)
    snapshots: list[dict[str, Any]] = []
    for row in rows:
      code = str(_value(row, "代码", "code")).zfill(6)
      if code not in requested:
        continue
      snapshots.append(
        {
          "symbol": requested[code],
          "name": _value(row, "名称", "name") or requested[code],
          "price": _to_float(_value(row, "最新价", "close", "price")),
          "change": _to_float(_value(row, "涨跌额", "change")),
          "change_percent": _to_float(_value(row, "涨跌幅", "change_percent")),
          "previous_close": _to_float(_value(row, "昨收", "previous_close")),
          "open": _to_float(_value(row, "今开", "开盘", "open")),
          "high": _to_float(_value(row, "最高", "high")),
          "low": _to_float(_value(row, "最低", "low")),
          "volume": _to_float(_value(row, "成交量", "volume")),
          "market_status": "open",
        }
      )
    return snapshots

  async def get_market_status(self, user_id: str | None = None) -> dict[str, Any]:
    now = datetime.now(_SHANGHAI_TZ)
    in_session = now.weekday() < 5 and (
      now.time().replace(tzinfo=None) >= datetime.strptime("09:30", "%H:%M").time()
      and now.time().replace(tzinfo=None) < datetime.strptime("11:30", "%H:%M").time()
      or now.time().replace(tzinfo=None) >= datetime.strptime("13:00", "%H:%M").time()
      and now.time().replace(tzinfo=None) < datetime.strptime("15:00", "%H:%M").time()
    )
    return {
      "market_status": "open" if in_session else "closed",
      "current_market_phase": "regular" if in_session else "closed",
      "timezone": "Asia/Shanghai",
      "as_of": now.isoformat(),
    }

  async def close(self) -> None:
    return None
