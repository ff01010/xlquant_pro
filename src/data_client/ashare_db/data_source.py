"""Read-only A-share market-data adapter backed by ``ashare_agent``."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def _stock_code(symbol: str) -> str:
  """Extract and validate a mainland A-share code from a display symbol."""
  code = symbol.strip().upper().split(".", maxsplit=1)[0]
  if len(code) != 6 or not code.isdigit():
    raise ValueError(f"Unsupported A-share symbol: {symbol}")
  return code


def _symbol_suffix(exchange: str | None) -> str:
  return "SH" if (exchange or "").upper() in {"SH", "SSE", "XSHG"} else "SZ"


def _bar_time(trade_date: date) -> int:
  return int(datetime.combine(trade_date, time(15), _SHANGHAI_TZ).timestamp() * 1000)


def _number(value: Any) -> float | None:
  return float(value) if value is not None else None


class AshareDatabaseSource:
  """Expose local EOD prices as a :class:`MarketDataSource`.

  The business database is deliberately opened per query with PostgreSQL's
  ``default_transaction_read_only`` option. This keeps LangAlpha's own Docker
  database isolated from the user's market-data pipeline.
  """

  def __init__(
    self,
    host: str,
    port: int,
    database: str,
    user: str,
    password: str,
  ) -> None:
    self._connect_kwargs = {
      "host": host,
      "port": port,
      "dbname": database,
      "user": user,
      "password": password,
      "options": "-c default_transaction_read_only=on",
      "row_factory": dict_row,
    }

  async def _fetchall(
    self, query: str, params: tuple[Any, ...],
  ) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._connect_kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def get_intraday(
    self,
    symbol: str,
    interval: str,
    from_date: str | None = None,
    to_date: str | None = None,
    is_index: bool = False,
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    raise ValueError("Local A-share database stores EOD bars only")

  async def get_daily(
    self,
    symbol: str,
    from_date: str | None = None,
    to_date: str | None = None,
    is_index: bool = False,
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    if is_index:
      raise ValueError("Local A-share database does not store index bars")
    code = _stock_code(symbol)
    rows = await self._fetchall(
      """
      SELECT trade_date, open, high, low, close, volume
      FROM market.raw_daily_price
      WHERE split_part(stock_code, '.', 1) = %s
        AND (%s::date IS NULL OR trade_date >= %s::date)
        AND (%s::date IS NULL OR trade_date <= %s::date)
      ORDER BY trade_date ASC
      """,
      (code, from_date, from_date, to_date, to_date),
    )
    return [
      {
        "time": _bar_time(row["trade_date"]),
        "open": _number(row["open"]),
        "high": _number(row["high"]),
        "low": _number(row["low"]),
        "close": _number(row["close"]),
        "volume": _number(row["volume"]),
      }
      for row in rows
    ]

  async def get_snapshots(
    self,
    symbols: list[str],
    asset_type: str = "stocks",
    user_id: str | None = None,
  ) -> list[dict[str, Any]]:
    if asset_type == "indexes":
      return []
    requested = {
      _stock_code(symbol): symbol.strip().upper()
      for symbol in symbols
      if symbol.strip()
    }
    if not requested:
      return []
    rows = await self._fetchall(
      """
      SELECT DISTINCT ON (price.stock_code)
        price.stock_code, stock.stock_name, stock.exchange, price.trade_date,
        price.open, price.high, price.low, price.close, price.pre_close,
        price.change_amount, price.pct_chg, price.volume
      FROM market.raw_daily_price AS price
      JOIN market.dim_stock AS stock ON stock.stock_code = price.stock_code
      WHERE split_part(price.stock_code, '.', 1) = ANY(%s)
      ORDER BY price.stock_code, price.trade_date DESC
      """,
      (list(requested),),
    )
    snapshots: list[dict[str, Any]] = []
    for row in rows:
      code = str(row["stock_code"]).split(".", maxsplit=1)[0]
      previous_close = _number(row["pre_close"])
      price = _number(row["close"])
      change = _number(row["change_amount"])
      snapshots.append(
        {
          "symbol": requested[code],
          "name": row["stock_name"] or f"{code}.{_symbol_suffix(row['exchange'])}",
          "price": price,
          "change": change if change is not None else (price - previous_close if price is not None and previous_close is not None else None),
          "change_percent": _number(row["pct_chg"]),
          "previous_close": previous_close,
          "open": _number(row["open"]),
          "high": _number(row["high"]),
          "low": _number(row["low"]),
          "volume": _number(row["volume"]),
          "market_status": "closed",
          "as_of": _bar_time(row["trade_date"]),
        }
      )
    return snapshots

  async def get_market_status(self, user_id: str | None = None) -> dict[str, Any]:
    now = datetime.now(_SHANGHAI_TZ)
    rows = await self._fetchall(
      """
      SELECT is_open
      FROM market.dim_trade_calendar
      WHERE trade_date = %s
      ORDER BY is_open DESC
      LIMIT 1
      """,
      (now.date(),),
    )
    is_trading_day = bool(rows and rows[0]["is_open"])
    current_time = now.time()
    in_session = (
      time(9, 30) <= current_time < time(11, 30)
      or time(13, 0) <= current_time < time(15, 0)
    )
    return {
      "market_status": "open" if is_trading_day and in_session else "closed",
      "current_market_phase": "regular" if is_trading_day and in_session else "closed",
      "timezone": "Asia/Shanghai",
      "as_of": now.isoformat(),
    }

  async def close(self) -> None:
    return None
