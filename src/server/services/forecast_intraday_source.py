"""Collect completed morning bars for forecast stocks and indices."""

import asyncio
import json
import logging
import math
from datetime import datetime, timedelta

import requests

from src.server.database.forecast_midday_snapshots import (
  MiddaySnapshot,
  MorningBar,
  load_snapshots,
  save_snapshots,
)

logger = logging.getLogger(__name__)
_SINA = "https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService.getKLineData"
_EASTMONEY = "https://push2his.eastmoney.com/api/qt/stock/trends2/get"
_TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
_MARKET_ID = {"SH": "1", "SZ": "0", "BJ": "0"}

MinuteRow = tuple[str, float, float, float, float]


class ForecastIntradaySource:
  async def collect(self, cutoff_at: datetime, symbols: list[str]) -> dict[str, MiddaySnapshot]:
    cached = await load_snapshots(cutoff_at, symbols)
    missing = [symbol for symbol in symbols if symbol not in cached]
    if not missing:
      return cached
    semaphore = asyncio.Semaphore(6)
    collected = await asyncio.gather(*(
      self._fetch_symbol(semaphore, symbol, cutoff_at) for symbol in missing
    ))
    await save_snapshots([item for item in collected if item is not None])
    return await load_snapshots(cutoff_at, symbols)

  async def _fetch_symbol(
    self, semaphore: asyncio.Semaphore, symbol: str, cutoff_at: datetime,
  ) -> MiddaySnapshot | None:
    sources = (
      ("sina_minute", self._sina), ("eastmoney_minute", self._eastmoney),
      ("tencent_minute", self._tencent),
    )
    if symbol.endswith(".BJ"):
      sources = (sources[2], sources[1])
    async with semaphore:
      for source, fetch in sources:
        for attempt in range(1, 3):
          try:
            rows = await asyncio.to_thread(fetch, symbol, cutoff_at)
            bar = _morning_bar(rows, cutoff_at)
            if source == "tencent_minute":
              bar.price_basis = "minute_close"
            return MiddaySnapshot(
              symbol=symbol, cutoff_at=cutoff_at, data_source=source, morning_bar=bar,
            )
          except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            status = (
              exc.response.status_code
              if isinstance(exc, requests.RequestException) and exc.response is not None else None
            )
            logger.warning(
              "forecast_intraday.unavailable symbol=%s source=%s attempt=%s http=%s error=%s",
              symbol, source, attempt, status, type(exc).__name__,
            )
            if attempt == 1:
              await asyncio.sleep(0.5)
    return None

  @staticmethod
  def _sina(symbol: str, cutoff_at: datetime) -> list[MinuteRow]:
    code, exchange = symbol.split(".")
    response = requests.get(_SINA, params={
      "symbol": f"{exchange.lower()}{code}", "scale": "1", "ma": "no", "datalen": "1970",
    }, timeout=(4, 8))
    response.raise_for_status()
    _, marker, payload = response.text.partition("=(")
    if not marker:
      raise ValueError("新浪分钟行情响应格式异常")
    rows = json.loads(payload.split(");", 1)[0])
    return [
      (row["day"], float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]))
      for row in rows
      if _in_morning(row["day"], cutoff_at)
    ]

  @staticmethod
  def _eastmoney(symbol: str, cutoff_at: datetime) -> list[MinuteRow]:
    code, exchange = symbol.split(".")
    days = 1 if cutoff_at.date() == datetime.now(cutoff_at.tzinfo).date() else 5
    response = requests.get(_EASTMONEY, params={
      "secid": f"{_MARKET_ID[exchange]}.{code}", "ndays": days, "iscr": "0",
      "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
      "fields2": "f51,f52,f53,f54,f55,f56,f57,f58", "ut": "7eea3edcaed734bea9cbfc24409ed989",
    }, timeout=(4, 8))
    response.raise_for_status()
    trends = response.json()["data"]["trends"]
    rows = (record.split(",") for record in trends)
    return [
      (row[0], float(row[1]), float(row[3]), float(row[4]), float(row[2]))
      for row in rows
      if _in_morning(row[0], cutoff_at)
    ]

  @staticmethod
  def _tencent(symbol: str, cutoff_at: datetime) -> list[MinuteRow]:
    code, exchange = symbol.split(".")
    ticker = f"{exchange.lower()}{code}"
    response = requests.get(_TENCENT, params={"code": ticker}, timeout=(4, 8))
    response.raise_for_status()
    minute = response.json()["data"][ticker]["data"]
    if minute["date"] != cutoff_at.strftime("%Y%m%d"):
      raise ValueError("腾讯分钟行情日期与预测日期不一致")
    rows = []
    for row in minute["data"]:
      hhmm, raw_price, *_ = row.split()
      timestamp = f"{cutoff_at.date().isoformat()} {hhmm[:2]}:{hhmm[2:]}"
      if _in_morning(timestamp, cutoff_at):
        price = float(raw_price)
        rows.append((timestamp, price, price, price, price))
    return rows


def _in_morning(timestamp: str, cutoff_at: datetime) -> bool:
  starts_at = cutoff_at.replace(hour=9, minute=31)
  minute = datetime.fromisoformat(timestamp).replace(tzinfo=cutoff_at.tzinfo)
  return starts_at <= minute <= cutoff_at


def _morning_bar(rows: list[MinuteRow], cutoff_at: datetime) -> MorningBar:
  bars = {
    datetime.fromisoformat(timestamp).replace(tzinfo=cutoff_at.tzinfo): (open_, high, low, close)
    for timestamp, open_, high, low, close in rows
    if _in_morning(timestamp, cutoff_at)
    and all(math.isfinite(price) and price > 0 for price in (open_, high, low, close))
    and low <= min(open_, close) <= max(open_, close) <= high
  }
  if cutoff_at not in bars:
    raise ValueError("缺少 11:30 有效分钟收盘价")
  first = min(bars)
  if first > cutoff_at - timedelta(minutes=1):
    raise ValueError("缺少上午行情窗口")
  return MorningBar(
    first_bar_at=first, open=bars[first][0], high=max(bar[1] for bar in bars.values()),
    low=min(bar[2] for bar in bars.values()), close=bars[cutoff_at][3], bar_count=len(bars),
  )
