"""Store the verified morning window separately from daily OHLCV."""

from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)

_CONNECTION = {
  "host": ASHARE_DB_HOST,
  "port": ASHARE_DB_PORT,
  "dbname": ASHARE_DB_NAME,
  "user": ASHARE_DB_USER,
  "password": ASHARE_DB_PASSWORD,
}


class MorningBar(BaseModel):
  first_bar_at: datetime
  open: float
  high: float
  low: float
  close: float
  bar_count: int
  price_basis: Literal["minute_ohlc", "minute_close"] = "minute_ohlc"


class MiddaySnapshot(BaseModel):
  symbol: str
  cutoff_at: datetime
  data_source: str
  morning_bar: MorningBar


async def load_snapshots(cutoff_at: datetime, symbols: list[str]) -> dict[str, MiddaySnapshot]:
  if not symbols:
    return {}
  async with await AsyncConnection.connect(**_CONNECTION, row_factory=dict_row) as conn:
    cursor = await conn.execute(
      """
      SELECT symbol, cutoff_at, data_source, morning_bar
      FROM market.forecast_midday_snapshots
      WHERE cutoff_at = %s AND symbol = ANY(%s)
      """,
      (cutoff_at, symbols),
    )
    rows = await cursor.fetchall()
    for row in rows:
      row["cutoff_at"] = row["cutoff_at"].astimezone(ZoneInfo("Asia/Shanghai"))
    return {row["symbol"]: MiddaySnapshot.model_validate(row) for row in rows}


async def save_snapshots(snapshots: list[MiddaySnapshot]) -> None:
  if not snapshots:
    return
  async with await AsyncConnection.connect(**_CONNECTION) as conn:
    async with conn.cursor() as cursor:
      # 保留首份已验证的时点数据，任务重试时复用相同输入。
      await cursor.executemany(
        """
        INSERT INTO market.forecast_midday_snapshots (symbol, cutoff_at, data_source, morning_bar)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (cutoff_at, symbol) DO NOTHING
        """,
        [
          (row.symbol, row.cutoff_at, row.data_source, Jsonb(row.morning_bar.model_dump(mode="json")))
          for row in snapshots
        ],
      )
