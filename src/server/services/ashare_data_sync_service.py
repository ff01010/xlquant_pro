"""System-owned Eastmoney EOD synchronization for the A-share warehouse."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from src.config.env import (
  ASHARE_DB_ENABLED,
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.config.settings import get_ashare_data_sync_config

logger = logging.getLogger(__name__)

_SHANGHAI_TZ = ZoneInfo('Asia/Shanghai')
_INDEX_CODES = ('000001.SH', '399001.SZ', '399006.SZ', '000300.SH', '000688.SH')
_LOCK_NAME = 'langalpha:ashare-data-sync'
_RECOVERY_CHECK_TIMES = ('15:50', '16:00', '16:15', '16:30', '17:00')
_RECOVERY_CUTOFF = time(18, 0)
_DERIVED_FACTOR_SOURCE = 'exchange_pre_close_derived'
_MIN_DAILY_ADJUSTMENT_RATIO = Decimal('0.1')
_MAX_DAILY_ADJUSTMENT_RATIO = Decimal('10')


@dataclass(frozen=True)
class DailyBar:
  symbol: str
  trade_date: date
  open: float | None
  high: float | None
  low: float | None
  close: float | None
  change_amount: float | None
  pct_chg: float | None
  volume: float | None
  amount: float | None
  pre_close: float | None = None
  data_source: str = "sina"


@dataclass(frozen=True)
class StockMaster:
  symbol: str
  name: str | None
  exchange: str
  board: str | None


@dataclass(frozen=True)
class SyncHealth:
  healthy: bool
  detail: dict[str, Any]


@dataclass(frozen=True)
class SourceSnapshot:
  source: str
  masters: list[StockMaster]
  stock_bars: list[DailyBar]
  index_bars: list[DailyBar]
  missing_stocks: tuple[str, ...] = ()


def _value(row: dict[str, Any], *names: str) -> Any:
  for name in names:
    value = row.get(name)
    if value is not None:
      return value
  return None


def _number(value: Any) -> float | None:
  return float(value) if value is not None else None


def _trade_date(value: Any) -> date:
  if isinstance(value, datetime):
    return value.date()
  if isinstance(value, date):
    return value
  return date.fromisoformat(str(value)[:10])


def _next_run(now: datetime, run_time: str) -> datetime:
  hour, minute = (int(part) for part in run_time.split(':', maxsplit=1))
  candidate = datetime.combine(now.date(), time(hour, minute), _SHANGHAI_TZ)
  return candidate if candidate > now else candidate + timedelta(days=1)


def _clock(value: str) -> time:
  hour, minute = (int(part) for part in value.split(':', maxsplit=1))
  return time(hour, minute)


def _in_recovery_window(now: datetime, run_time: str) -> bool:
  return _clock(run_time) <= now.timetz().replace(tzinfo=None) < _RECOVERY_CUTOFF


def _next_sync_check(now: datetime, run_time: str) -> datetime:
  times = (run_time, *_RECOVERY_CHECK_TIMES)
  candidates = [
    datetime.combine(now.date(), _clock(value), _SHANGHAI_TZ)
    for value in times
    if datetime.combine(now.date(), _clock(value), _SHANGHAI_TZ) > now
  ]
  if candidates:
    return min(candidates)
  return datetime.combine(now.date() + timedelta(days=1), _clock(run_time), _SHANGHAI_TZ)


class SinaDailySource:
  """Fetch one post-close A-share snapshot from Sina through AkShare."""

  data_source = 'sina'

  def __init__(self) -> None:
    self._inflight: dict[str, asyncio.Task[Any]] = {}

  async def _run_akshare(self, key: str, function: Any, *args: Any, **kwargs: Any) -> Any:
    task = self._inflight.get(key)
    if task is None:
      task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
      self._inflight[key] = task
      task.add_done_callback(lambda result: self._finish_akshare(key, result))
    return await asyncio.shield(task)

  def _finish_akshare(self, key: str, task: asyncio.Task[Any]) -> None:
    if self._inflight.get(key) is task:
      self._inflight.pop(key, None)
    if not task.cancelled():
      task.exception()

  async def stock_snapshot(self, target: date) -> tuple[list[StockMaster], list[DailyBar]]:
    rows = await self._stock_snapshot_rows()
    masters = self._stock_masters(rows)
    symbols = {stock.symbol for stock in masters}
    return masters, self._stock_bars(rows, target, symbols, self.data_source)

  async def _stock_snapshot_rows(self) -> list[dict[str, Any]]:
    base = 'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/'
    params: dict[str, str | int] = {
      'num': 80, 'sort': 'symbol', 'asc': 1, 'node': 'hs_a', 'symbol': '', '_s_r_a': 'page',
    }
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=10.0, limits=httpx.Limits(max_connections=1)) as client:
      response = await client.get(base + 'Market_Center.getHQNodeStockCount', params={'node': 'hs_a'})
      response.raise_for_status()
      count = int(response.text.strip().strip('"'))
      for page in range(1, math.ceil(count / 80) + 1):
        response = await client.get(base + 'Market_Center.getHQNodeData', params={**params, 'page': page})
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
          raise ValueError(f'Sina snapshot page {page} has an invalid response')
        rows.extend(self._normalize_stock_row(row) for row in data)
    if len(rows) < count:
      raise ValueError(f'Sina snapshot incomplete: {len(rows)}/{count}')
    if len({row.get('代码') for row in rows}) != len(rows):
      raise ValueError('Sina snapshot contains duplicate symbols')
    return rows

  @staticmethod
  def _normalize_stock_row(row: dict[str, Any]) -> dict[str, Any]:
    fields = {
      '代码': 'symbol', '名称': 'name', '今开': 'open', '最高': 'high', '最低': 'low',
      '最新价': 'trade', '昨收': 'settlement', '涨跌额': 'pricechange', '涨跌幅': 'changepercent',
      '成交量': 'volume', '成交额': 'amount',
    }
    return {name: row.get(key) for name, key in fields.items()}

  async def stock_bars(self, target: date, active_symbols: set[str]) -> list[DailyBar]:
    import akshare as ak

    frame = await asyncio.to_thread(ak.stock_zh_a_spot)
    return self._stock_bars(frame.to_dict('records'), target, active_symbols, self.data_source)

  async def stock_masters(self) -> list[StockMaster]:
    import akshare as ak

    frame = await asyncio.to_thread(ak.stock_zh_a_spot)
    return self._stock_masters(frame.to_dict('records'))

  async def history_bars(
    self,
    symbol: str,
    start_date: date,
    end_date: date,
  ) -> list[DailyBar]:
    import akshare as ak

    prefix = {'SH': 'sh', 'SZ': 'sz', 'BJ': 'bj'}.get(symbol.rsplit('.', maxsplit=1)[-1])
    if prefix is None:
      raise ValueError(f'Unsupported A-share symbol: {symbol}')
    frame = await asyncio.to_thread(
      ak.stock_zh_a_daily,
      symbol=f'{prefix}{symbol[:6]}',
      start_date=start_date.isoformat(),
      end_date=end_date.isoformat(),
      adjust='',
    )
    return self._history_bars(frame.to_dict('records'), symbol)

  async def index_bars(self, target: date) -> list[DailyBar]:
    codes = {f"{symbol[-2:].lower()}{symbol[:6]}": symbol for symbol in _INDEX_CODES}
    async with httpx.AsyncClient(timeout=10.0) as client:
      response = await client.get(
        'https://hq.sinajs.cn/list=' + ','.join(codes),
        headers={'Referer': 'https://finance.sina.com.cn/', 'User-Agent': 'Mozilla/5.0'},
      )
      response.raise_for_status()
    payload = response.content.decode('gbk')
    bars: list[DailyBar] = []
    for code, values in re.findall(r'var hq_str_([^=]+)="([^"]*)";', payload):
      fields = values.split(',')
      if code not in codes or len(fields) < 32 or fields[30] != target.isoformat():
        continue
      previous, close = float(fields[2]), float(fields[3])
      bars.append(DailyBar(
        symbol=codes[code], trade_date=target, open=float(fields[1]), high=float(fields[4]),
        low=float(fields[5]), close=close, change_amount=close - previous,
        pct_chg=(close - previous) / previous * 100 if previous else None,
        volume=float(fields[8]), amount=float(fields[9]), pre_close=previous, data_source=self.data_source,
      ))
    return sorted(bars, key=lambda bar: bar.symbol)

  @staticmethod
  def _stock_bars(
    rows: list[dict[str, Any]],
    target: date,
    active_symbols: set[str],
    data_source: str = 'sina',
  ) -> list[DailyBar]:
    bars = [
      SinaDailySource._bar(row, target, _sina_stock_symbol(str(row['代码'])), data_source)
      for row in rows
      if _sina_stock_symbol(str(row['代码'])) in active_symbols
    ]
    return sorted(bars, key=lambda bar: bar.symbol)

  @staticmethod
  def _stock_masters(rows: list[dict[str, Any]]) -> list[StockMaster]:
    stocks = []
    for row in rows:
      symbol = _sina_stock_symbol(str(row['代码']))
      exchange = symbol.rsplit('.', maxsplit=1)[-1]
      stocks.append(StockMaster(
        symbol=symbol,
        name=str(_value(row, '名称')) if _value(row, '名称') is not None else None,
        exchange=exchange,
        board='北交所' if exchange == 'BJ' else None,
      ))
    return sorted(stocks, key=lambda stock: stock.symbol)

  @staticmethod
  def _index_bars(
    rows: list[dict[str, Any]],
    target: date,
    data_source: str = 'sina',
  ) -> list[DailyBar]:
    bars = [
      SinaDailySource._bar(row, target, _sina_index_symbol(str(row['代码'])), data_source)
      for row in rows
      if _sina_index_symbol(str(row['代码'])) in _INDEX_CODES
    ]
    return sorted(bars, key=lambda bar: bar.symbol)

  @staticmethod
  def _bar(row: dict[str, Any], target: date, symbol: str, data_source: str = 'sina') -> DailyBar:
    return DailyBar(
      symbol=symbol,
      trade_date=target,
      open=_number(_value(row, '今开')),
      high=_number(_value(row, '最高')),
      low=_number(_value(row, '最低')),
      close=_number(_value(row, '最新价')),
      change_amount=_number(_value(row, '涨跌额')),
      pct_chg=_number(_value(row, '涨跌幅')),
      volume=_number(_value(row, '成交量')),
      amount=_number(_value(row, '成交额')),
      pre_close=_number(_value(row, '昨收')),
      data_source=data_source,
    )

  @staticmethod
  def _history_bars(rows: list[dict[str, Any]], symbol: str) -> list[DailyBar]:
    return sorted([
      DailyBar(
        symbol=symbol,
        trade_date=_trade_date(_value(row, 'date', '日期')),
        open=_number(_value(row, 'open', '开盘')),
        high=_number(_value(row, 'high', '最高')),
        low=_number(_value(row, 'low', '最低')),
        close=_number(_value(row, 'close', '收盘')),
        change_amount=None,
        pct_chg=None,
        volume=_number(_value(row, 'volume', '成交量')),
        amount=_number(_value(row, 'amount', '成交额')),
      )
      for row in rows
      if _value(row, 'date', '日期') is not None
    ], key=lambda bar: bar.trade_date)


class EastmoneyDailySource(SinaDailySource):
  """Fetch one complete A-share snapshot from Eastmoney through AkShare."""

  data_source = 'eastmoney'

  async def stock_snapshot(self, target: date) -> tuple[list[StockMaster], list[DailyBar]]:
    import akshare as ak

    frame = await self._run_akshare('snapshot', ak.stock_zh_a_spot_em)
    rows = frame.to_dict('records')
    masters = [
      StockMaster(symbol, str(_value(row, '名称')) if _value(row, '名称') is not None else None,
                  symbol.rsplit('.', maxsplit=1)[-1], '北交所' if symbol.endswith('.BJ') else None)
      for row in rows
      for symbol in [_eastmoney_stock_symbol(str(row['代码']))]
    ]
    bars = [self._bar(row, target, _eastmoney_stock_symbol(str(row['代码'])), self.data_source) for row in rows]
    return masters, bars

  async def stock_bars(self, target: date, active_symbols: set[str]) -> list[DailyBar]:
    import akshare as ak

    frame = await asyncio.to_thread(ak.stock_zh_a_spot_em)
    symbols_by_code = {symbol[:6]: symbol for symbol in active_symbols}
    bars = [
      self._bar(row, target, symbols_by_code[str(row['代码']).zfill(6)], self.data_source)
      for row in frame.to_dict('records')
      if str(row['代码']).zfill(6) in symbols_by_code
    ]
    return sorted(bars, key=lambda bar: bar.symbol)

  async def stock_masters(self) -> list[StockMaster]:
    import akshare as ak

    frame = await asyncio.to_thread(ak.stock_zh_a_spot_em)
    stocks = []
    for row in frame.to_dict('records'):
      symbol = _eastmoney_stock_symbol(str(row['代码']))
      stocks.append(StockMaster(
        symbol=symbol,
        name=str(_value(row, '名称')) if _value(row, '名称') is not None else None,
        exchange=symbol.rsplit('.', maxsplit=1)[-1],
        board='北交所' if symbol.endswith('.BJ') else None,
      ))
    return sorted(stocks, key=lambda stock: stock.symbol)

  async def index_bars(self, target: date) -> list[DailyBar]:
    import akshare as ak

    frame = await self._run_akshare('indices', ak.stock_zh_index_spot_em, symbol='沪深重要指数')
    index_codes = {symbol[:6] for symbol in _INDEX_CODES}
    bars = [
      self._bar(row, target, _eastmoney_index_symbol(str(row['代码'])), self.data_source)
      for row in frame.to_dict('records')
      if str(row['代码']).zfill(6) in index_codes
    ]
    return sorted(bars, key=lambda bar: bar.symbol)


def _sina_stock_symbol(value: str) -> str:
  market, code = value[:2].lower(), value[2:]
  suffix = {'sh': 'SH', 'sz': 'SZ', 'bj': 'BJ'}.get(market)
  if suffix is None or len(code) != 6 or not code.isdigit():
    raise ValueError(f'Unsupported Sina stock code: {value}')
  return f'{code}.{suffix}'


def _sina_index_symbol(value: str) -> str:
  market, code = value[:2].lower(), value[2:]
  suffix = {'sh': 'SH', 'sz': 'SZ'}.get(market)
  if suffix is None or len(code) != 6 or not code.isdigit():
    raise ValueError(f'Unsupported Sina index code: {value}')
  return f'{code}.{suffix}'


def _eastmoney_stock_symbol(value: str) -> str:
  code = value.zfill(6)
  if len(code) != 6 or not code.isdigit():
    raise ValueError(f'Unsupported Eastmoney stock code: {value}')
  if code.startswith('6'):
    return f'{code}.SH'
  if code.startswith(('4', '8', '92')):
    return f'{code}.BJ'
  return f'{code}.SZ'


def _eastmoney_index_symbol(value: str) -> str:
  code = value.zfill(6)
  symbols = {
    '000001': '000001.SH',
    '399001': '399001.SZ',
    '399006': '399006.SZ',
    '000300': '000300.SH',
    '000688': '000688.SH',
  }
  if code not in symbols:
    raise ValueError(f'Unsupported Eastmoney index code: {value}')
  return symbols[code]


class AshareDataWriter:
  """Write through the internal A-share warehouse connection."""

  def __init__(self) -> None:
    self._kwargs = {
      'host': ASHARE_DB_HOST,
      'port': ASHARE_DB_PORT,
      'dbname': ASHARE_DB_NAME,
      'user': ASHARE_DB_USER,
      'password': ASHARE_DB_PASSWORD,
      'row_factory': dict_row,
    }
    self._lock_connection: AsyncConnection[dict[str, Any]] | None = None

  async def acquire_lock(self) -> bool:
    self._lock_connection = await AsyncConnection.connect(**self._kwargs)
    async with self._lock_connection.cursor() as cursor:
      await cursor.execute('SELECT pg_try_advisory_lock(hashtext(%s)) AS locked', (_LOCK_NAME,))
      row = await cursor.fetchone()
    if row and row['locked']:
      return True
    await self.release_lock()
    return False

  async def release_lock(self) -> None:
    if self._lock_connection is None:
      return
    try:
      async with self._lock_connection.cursor() as cursor:
        await cursor.execute('SELECT pg_advisory_unlock(hashtext(%s))', (_LOCK_NAME,))
    finally:
      await self._lock_connection.close()
      self._lock_connection = None

  async def is_open_day(self, target: date) -> bool:
    rows = await self._fetchall(
      'SELECT is_open FROM market.dim_trade_calendar WHERE trade_date = %s',
      (target,),
    )
    return bool(rows and rows[0]['is_open'])

  async def active_symbols(self) -> list[str]:
    excluded_symbols = list(get_ashare_data_sync_config().excluded_symbols)
    rows = await self._fetchall(
      'SELECT stock_code FROM market.dim_stock WHERE is_active AND NOT stock_code = ANY(%s) ORDER BY stock_code',
      (excluded_symbols,),
    )
    return [str(row['stock_code']) for row in rows]

  async def upsert_stock_masters(self, stocks: list[StockMaster]) -> int:
    excluded_symbols = set(get_ashare_data_sync_config().excluded_symbols)
    stocks = [stock for stock in stocks if stock.symbol not in excluded_symbols]
    if not stocks:
      return 0
    rows = [(stock.symbol, stock.name, stock.exchange, stock.board, True, 'sina') for stock in stocks]
    query = """
      INSERT INTO market.dim_stock (stock_code, stock_name, exchange, board, is_active, data_source)
      VALUES (%s, %s, %s, %s, %s, %s)
      ON CONFLICT (stock_code) DO UPDATE SET
        stock_name = EXCLUDED.stock_name,
        exchange = EXCLUDED.exchange,
        board = COALESCE(EXCLUDED.board, market.dim_stock.board),
        is_active = EXCLUDED.is_active,
        data_source = EXCLUDED.data_source,
        updated_at = CURRENT_TIMESTAMP
    """
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.executemany(query, rows)
    return len(rows)

  async def stocks_below_history(
    self,
    minimum_days: int,
    exchanges: tuple[str, ...],
    max_symbols: int | None,
  ) -> list[str]:
    rows = await self._fetchall(
      """
      SELECT stock.stock_code
      FROM market.dim_stock AS stock
      LEFT JOIN market.raw_daily_price AS price ON price.stock_code = stock.stock_code
      WHERE stock.is_active AND stock.exchange = ANY(%s)
      GROUP BY stock.stock_code
      HAVING COUNT(price.trade_date) < %s
      ORDER BY stock.stock_code
      LIMIT %s
      """,
      (list(exchanges), minimum_days, max_symbols),
    )
    return [str(row['stock_code']) for row in rows]

  async def latest_dates(self, table: str, code_column: str) -> dict[str, date]:
    if table not in {'market.raw_daily_price', 'market.raw_daily_index'}:
      raise ValueError(f'Unsupported warehouse table: {table}')
    rows = await self._fetchall(
      f'SELECT {code_column} AS symbol, MAX(trade_date) AS trade_date FROM {table} GROUP BY {code_column}',
      (),
    )
    return {str(row['symbol']): row['trade_date'] for row in rows if row['trade_date']}

  async def upsert_stock_bars(self, bars: list[DailyBar]) -> int:
    return await self._upsert_bars(bars, 'market.raw_daily_price', 'stock_code')

  async def upsert_index_bars(self, bars: list[DailyBar]) -> int:
    return await self._upsert_bars(bars, 'market.raw_daily_index', 'index_code')

  async def sync_adjustment_factors(self, target: date) -> int:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        return await self._sync_adjustment_factors(cursor, target)

  async def rebuild_features(self) -> None:
    await self._execute(_FEATURE_REBUILD_SQL)

  async def health(self, target: date) -> SyncHealth:
    rows = await self._fetchall(_HEALTH_SQL, (target,))
    detail = {str(row['name']): row['value'] for row in rows}
    expected = detail.get('expected_trade_date')
    healthy = (
      expected is not None
      and detail.get('latest_price_date') == expected
      and detail.get('latest_feature_date') == expected
      and int(detail.get('today_stock_count') or 0) == int(detail.get('active_stock_count') or 0)
      and int(detail.get('today_adjustment_factor_count') or 0) == int(detail.get('active_stock_count') or 0)
      and int(detail.get('today_index_count') or 0) == len(_INDEX_CODES)
      and int(detail.get('today_feature_count') or 0) == int(detail.get('active_stock_count') or 0)
      and int(detail.get('invalid_ohlc_rows') or 0) == 0
    )
    return SyncHealth(healthy=healthy, detail=detail)

  async def is_complete(self, target: date) -> bool:
    health = await self.health(target)
    if not health.healthy:
      return False
    rows = await self._fetchall(
      """
      SELECT 1
      FROM app.data_quality_log
      WHERE run_date = %s
        AND check_name = 'ashare_data_sync'
        AND status = 'pass'
        AND detail::jsonb ->> 'expected_trade_date' = %s
      ORDER BY created_at DESC
      LIMIT 1
      """,
      (target, target.isoformat()),
    )
    return bool(rows)

  async def record(self, status: str, detail: dict[str, Any], run_date: date) -> None:
    payload = json.dumps(detail, ensure_ascii=False, default=str, sort_keys=True)
    await self._execute(
      'INSERT INTO app.data_quality_log (run_date, check_name, status, detail) VALUES (%s, %s, %s, %s)',
      (run_date, 'ashare_data_sync', status, payload),
    )

  async def _upsert_bars(self, bars: list[DailyBar], table: str, code_column: str) -> int:
    if not bars:
      return 0
    previous = await self._previous_closes(bars, table, code_column)
    is_stock = table == 'market.raw_daily_price'
    rows = _upsert_rows(bars, previous, is_stock)
    columns = _bar_columns(code_column, is_stock)
    updates = _bar_updates(is_stock)
    query = f'INSERT INTO {table} ({columns}) VALUES ({_bar_placeholders(is_stock)}) ON CONFLICT ({code_column}, trade_date) DO UPDATE SET {updates}'
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.executemany(query, rows)
        if is_stock:
          by_date: dict[date, list[DailyBar]] = {}
          for bar in bars:
            by_date.setdefault(bar.trade_date, []).append(bar)
          derivation_dates = sorted(
            target
            for target, target_bars in by_date.items()
            if all(bar.pre_close is not None for bar in target_bars)
          )
          for target in derivation_dates:
            await self._sync_adjustment_factors(cursor, target)
    return len(rows)

  async def _sync_adjustment_factors(self, cursor: Any, target: date) -> int:
    await cursor.execute(_ADJUSTMENT_FACTOR_INPUT_SQL, (target,))
    factor_rows = _derive_adjustment_factor_rows(list(await cursor.fetchall()))
    if factor_rows:
      await cursor.executemany(_ADJUSTMENT_FACTOR_UPSERT_SQL, factor_rows)
    return len(factor_rows)

  async def _previous_closes(self, bars: list[DailyBar], table: str, code_column: str) -> dict[str, float | None]:
    symbols = sorted({bar.symbol for bar in bars})
    first_date = min(bar.trade_date for bar in bars)
    rows = await self._fetchall(
      f'SELECT DISTINCT ON ({code_column}) {code_column} AS symbol, close FROM {table} WHERE {code_column} = ANY(%s) AND trade_date < %s ORDER BY {code_column}, trade_date DESC',
      (symbols, first_date),
    )
    return {str(row['symbol']): _number(row['close']) for row in rows}

  async def _fetchall(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def _execute(self, query: str, params: tuple[Any, ...] = ()) -> None:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)


class AshareDataSyncService:
  """Run one safe, idempotent A-share EOD synchronization per trading day."""

  _instance: 'AshareDataSyncService | None' = None

  @classmethod
  def get_instance(cls) -> 'AshareDataSyncService':
    if cls._instance is None:
      cls._instance = cls()
    return cls._instance

  def __init__(self) -> None:
    self._task: asyncio.Task[None] | None = None
    self._stopping = asyncio.Event()
    self._source = SinaDailySource()
    self._fallback_source = EastmoneyDailySource()
    self._writer = AshareDataWriter()

  async def start(self) -> None:
    config = get_ashare_data_sync_config()
    if not config.enabled:
      logger.info('A-share data sync is disabled by config')
      return
    if not ASHARE_DB_ENABLED:
      logger.warning('A-share data sync is disabled because database credentials are missing')
      return
    self._stopping.clear()
    self._task = asyncio.create_task(self._run_loop(), name='ashare_data_sync')
    logger.info('A-share data sync service started')

  async def stop(self) -> None:
    self._stopping.set()
    if self._task and not self._task.done():
      self._task.cancel()
      await asyncio.gather(self._task, return_exceptions=True)

  async def run_once(self, trigger: str = 'manual') -> dict[str, Any]:
    if not ASHARE_DB_ENABLED:
      return {'status': 'disabled', 'reason': 'missing_database_credentials'}
    if not await self._writer.acquire_lock():
      return {'status': 'skipped', 'reason': 'already_running'}
    try:
      return await self._sync_current_day(trigger)
    finally:
      await self._writer.release_lock()

  async def _run_loop(self) -> None:
    startup_checked = False
    while not self._stopping.is_set():
      now = datetime.now(_SHANGHAI_TZ)
      config = get_ashare_data_sync_config()
      if not startup_checked and _in_recovery_window(now, config.daily_run_time):
        startup_checked = True
        if not await self._writer.is_complete(now.date()):
          await self._run_safely('startup_recovery')
        continue
      startup_checked = True
      next_check = _next_sync_check(now, config.daily_run_time)
      delay = max(1.0, (next_check - now).total_seconds())
      try:
        await asyncio.wait_for(self._stopping.wait(), timeout=delay)
        return
      except asyncio.TimeoutError:
        pass
      trigger = 'scheduled' if next_check.strftime('%H:%M') == config.daily_run_time else f'recovery_{next_check:%H%M}'
      if trigger == 'scheduled' or not await self._writer.is_complete(next_check.date()):
        await self._run_safely(trigger)

  async def _run_safely(self, trigger: str) -> None:
    try:
      await self.run_once(trigger)
    except Exception:
      logger.exception('A-share data sync run failed | trigger=%s', trigger)

  async def _sync_current_day(self, trigger: str) -> dict[str, Any]:
    config = get_ashare_data_sync_config()
    today = datetime.now(_SHANGHAI_TZ).date()
    if not await self._writer.is_open_day(today):
      return {'status': 'skipped', 'reason': 'not_trading_day', 'trade_date': today.isoformat()}
    try:
      active_symbols = set(await self._writer.active_symbols())
      snapshot, attempts = await self._fetch_snapshot(today, config.sync_indices, active_symbols)
      master_count = await self._writer.upsert_stock_masters(snapshot.masters)
      count = await self._writer.upsert_stock_bars(snapshot.stock_bars)
      index_count = await self._writer.upsert_index_bars(snapshot.index_bars) if config.sync_indices else 0
      await self._writer.rebuild_features()
      health = await self._writer.health(today)
      settlement = await self._settle_forecasts()
      status = 'pass' if health.healthy and not snapshot.missing_stocks else 'warn'
      selection: dict[str, Any] = {'status': 'skipped', 'reason': 'data_sync_not_healthy'}
      if status == 'pass':
        try:
          from src.server.services.stock_selection_service import StockSelectionService

          selection = await StockSelectionService().run(today)
        except Exception as error:
          logger.exception('Stock-selection snapshot failed after healthy data sync')
          selection = {'status': 'failed', 'error_type': type(error).__name__}
      detail = {
        'trigger': trigger,
        'source': snapshot.source,
        'source_attempts': attempts,
        'stock_master_rows': master_count,
        'stock_rows': count,
        'index_rows': index_count,
        'failures': [
          {'type': 'missing_stock_bars', 'symbols': list(snapshot.missing_stocks)},
        ] if snapshot.missing_stocks else [],
        'forecast_settlement': settlement,
        'stock_selection': selection,
        **health.detail,
      }
      await self._writer.record(status, detail, today)
      return {'status': status, **detail}
    except Exception as error:
      detail = {
        'trade_date': today.isoformat(),
        'trigger': trigger,
        'error_type': type(error).__name__,
        'error': str(error)[:500],
      }
      try:
        await self._writer.record('fail', detail, today)
      except Exception:
        logger.exception('Failed to persist A-share data sync failure audit')
      raise

  async def _settle_forecasts(self) -> dict[str, int]:
    try:
      from src.server.services.forecast_attribution_service import ForecastAttributionService
      from src.server.services.forecast_evaluation_service import ForecastEvaluationService
      from src.server.services.historical_direction_label_attribution_service import (
        HistoricalDirectionLabelAttributionService,
      )

      settlement = await ForecastEvaluationService().run_once()
      asyncio.create_task(
        ForecastAttributionService().run_once(),
        name='forecast_failure_attribution',
      )
      asyncio.create_task(
        HistoricalDirectionLabelAttributionService().run_once(),
        name='historical_direction_label_attribution',
      )
      return settlement
    except Exception:
      logger.exception('Forecast quality settlement failed after data sync')
      return {'settled': 0, 'pending': 0, 'unresolved': 0}

  async def _fetch_snapshot(
    self,
    target: date,
    sync_indices: bool,
    active_symbols: set[str],
  ) -> tuple[SourceSnapshot, list[dict[str, str | int]]]:
    config = get_ashare_data_sync_config()
    attempts: list[dict[str, str | int]] = []
    for source in (self._source, self._fallback_source):
      for attempt in range(1, config.retry_attempts + 1):
        try:
          snapshot = await asyncio.wait_for(
            self._request_snapshot(source, target, sync_indices, active_symbols),
            timeout=config.source_timeout_seconds,
          )
          result = 'partial' if snapshot.missing_stocks else 'success'
          attempts.append({'source': source.data_source, 'attempt': attempt, 'result': result})
          return snapshot, attempts
        except Exception as error:
          attempts.append({
            'source': source.data_source,
            'attempt': attempt,
            'result': f'{type(error).__name__}: {str(error)[:240]}',
          })
          if attempt < config.retry_attempts:
            await asyncio.sleep(config.retry_delay_seconds * attempt)
    raise RuntimeError(f'All A-share snapshot sources failed: {attempts}')

  async def _request_snapshot(
    self,
    source: SinaDailySource,
    target: date,
    sync_indices: bool,
    active_symbols: set[str],
  ) -> SourceSnapshot:
    excluded_symbols = set(get_ashare_data_sync_config().excluded_symbols)
    source_masters, source_bars = await source.stock_snapshot(target)
    masters = [stock for stock in source_masters if stock.symbol not in excluded_symbols]
    expected_symbols = active_symbols | {stock.symbol for stock in masters}
    if not expected_symbols:
      raise RuntimeError(f'{source.data_source} returned no stock masters')
    stock_bars = [bar for bar in source_bars if bar.symbol in expected_symbols]
    missing_stocks = sorted(expected_symbols - {bar.symbol for bar in stock_bars})
    if not stock_bars:
      raise RuntimeError(f'{source.data_source} returned no stock bars')
    index_bars = await source.index_bars(target) if sync_indices else []
    missing_indices = sorted(set(_INDEX_CODES) - {bar.symbol for bar in index_bars}) if sync_indices else []
    if missing_indices:
      raise RuntimeError(f'{source.data_source} index coverage missing: {missing_indices}')
    return SourceSnapshot(source.data_source, masters, stock_bars, index_bars, tuple(missing_stocks))

  async def _fetch_stocks(self, symbols: list[str], today: date) -> tuple[list[DailyBar], list[str]]:
    config = get_ashare_data_sync_config()
    active_symbols = set(symbols)
    for attempt in range(config.retry_attempts):
      try:
        bars = await self._source.stock_bars(today, active_symbols)
        returned_symbols = {bar.symbol for bar in bars}
        return bars, sorted(active_symbols - returned_symbols)
      except Exception as error:
        if attempt + 1 == config.retry_attempts:
          logger.warning('Sina A-share snapshot failed | error=%s', error)
          return [], sorted(active_symbols)
        await asyncio.sleep(config.retry_delay_seconds * (attempt + 1))
    return [], sorted(active_symbols)

  async def _sync_indices(self, today: date) -> int:
    config = get_ashare_data_sync_config()
    for attempt in range(config.retry_attempts):
      try:
        bars = await self._source.index_bars(today)
        received = {bar.symbol for bar in bars}
        missing = set(_INDEX_CODES) - received
        if missing:
          raise RuntimeError(f'Sina index snapshot missing: {sorted(missing)}')
        return await self._writer.upsert_index_bars(bars)
      except Exception as error:
        if attempt + 1 == config.retry_attempts:
          logger.warning('Sina index snapshot failed | error=%s', error)
          raise
        await asyncio.sleep(config.retry_delay_seconds * (attempt + 1))
    return 0


def _upsert_rows(
  bars: list[DailyBar],
  previous: dict[str, float | None],
  is_stock: bool,
) -> list[tuple[Any, ...]]:
  rows: list[tuple[Any, ...]] = []
  last_close = dict(previous)
  for bar in sorted(bars, key=lambda item: (item.symbol, item.trade_date)):
    pre_close = bar.pre_close if bar.pre_close is not None else last_close.get(bar.symbol)
    change_amount = bar.change_amount
    if change_amount is None and bar.close is not None and pre_close is not None:
      change_amount = bar.close - pre_close
    pct_chg = bar.pct_chg
    if pct_chg is None and change_amount is not None and pre_close not in {None, 0}:
      pct_chg = change_amount / pre_close * 100
    row = (
      bar.symbol, bar.trade_date, bar.open, bar.high, bar.low, bar.close,
      pre_close, change_amount, pct_chg, bar.volume, bar.amount,
    )
    rows.append(
      (*row, None, False, bar.data_source)
      if is_stock
      else (*row, bar.data_source)
    )
    if bar.close is not None:
      last_close[bar.symbol] = bar.close
  return rows


def _derive_adjustment_factor_rows(
  rows: list[dict[str, Any]],
) -> list[tuple[str, date, Decimal, str]]:
  factors: list[tuple[str, date, Decimal, str]] = []
  for row in rows:
    stock_code = str(row['stock_code'])
    trade_date = row['trade_date']
    previous_close = row['previous_close']
    previous_factor = row['previous_factor']
    if previous_close is None and previous_factor is None:
      factors.append((stock_code, trade_date, Decimal('1'), _DERIVED_FACTOR_SOURCE))
      continue
    if previous_close is None or previous_factor is None:
      raise ValueError(f'{stock_code} is missing adjustment-factor anchor for {trade_date}')
    pre_close = row['pre_close']
    previous_close_decimal = Decimal(str(previous_close))
    previous_factor_decimal = Decimal(str(previous_factor))
    pre_close_decimal = Decimal(str(pre_close)) if pre_close is not None else Decimal('0')
    if previous_close_decimal <= 0 or previous_factor_decimal <= 0 or pre_close_decimal <= 0:
      raise ValueError(f'{stock_code} has invalid adjustment-factor input for {trade_date}')
    ratio = previous_close_decimal / pre_close_decimal
    if not _MIN_DAILY_ADJUSTMENT_RATIO <= ratio <= _MAX_DAILY_ADJUSTMENT_RATIO:
      raise ValueError(f'{stock_code} has implausible adjustment ratio for {trade_date}: {ratio}')
    factors.append((
      stock_code,
      trade_date,
      previous_factor_decimal * ratio,
      _DERIVED_FACTOR_SOURCE,
    ))
  return factors


def _bar_columns(code_column: str, is_stock: bool) -> str:
  base = f'{code_column}, trade_date, open, high, low, close, pre_close, change_amount, pct_chg, volume, amount'
  return f'{base}, adj_factor, is_suspended, data_source' if is_stock else f'{base}, data_source'


def _bar_placeholders(is_stock: bool) -> str:
  return ', '.join(['%s'] * (14 if is_stock else 12))


def _bar_updates(is_stock: bool) -> str:
  base = 'open, high, low, close, pre_close, change_amount, pct_chg, volume, amount, data_source'
  fields = f'{base}, adj_factor, is_suspended' if is_stock else base
  table = 'market.raw_daily_price' if is_stock else 'market.raw_daily_index'
  updates = [
    f'{field} = COALESCE(EXCLUDED.amount, {table}.amount)'
    if field == 'amount'
    else f'{field} = EXCLUDED.{field}'
    for field in fields.split(', ')
  ]
  return ', '.join(updates) + ', updated_at = CURRENT_TIMESTAMP'


_ADJUSTMENT_FACTOR_INPUT_SQL = """
SELECT
  price.stock_code,
  price.trade_date,
  price.pre_close,
  previous.close AS previous_close,
  previous_factor.cumulative_dr AS previous_factor
FROM market.raw_daily_price AS price
LEFT JOIN LATERAL (
  SELECT older.close
  FROM market.raw_daily_price AS older
  WHERE older.stock_code = price.stock_code
    AND older.trade_date < price.trade_date
    AND older.close > 0
  ORDER BY older.trade_date DESC
  LIMIT 1
) AS previous ON true
LEFT JOIN LATERAL (
  SELECT factor.cumulative_dr
  FROM market.stock_adjustment_factor_daily AS factor
  WHERE factor.stock_code = price.stock_code
    AND factor.trade_date < price.trade_date
  ORDER BY factor.trade_date DESC
  LIMIT 1
) AS previous_factor ON true
WHERE price.trade_date = %s
ORDER BY price.stock_code
"""


_ADJUSTMENT_FACTOR_UPSERT_SQL = """
INSERT INTO market.stock_adjustment_factor_daily AS existing (
  stock_code,
  trade_date,
  cumulative_dr,
  data_source
)
VALUES (%s, %s, %s, %s)
ON CONFLICT (stock_code, trade_date) DO UPDATE SET
  cumulative_dr = EXCLUDED.cumulative_dr,
  data_source = EXCLUDED.data_source,
  synced_at = CURRENT_TIMESTAMP
WHERE existing.data_source = EXCLUDED.data_source
"""


_FEATURE_REBUILD_SQL = """
WITH recent_dates AS (
  SELECT trade_date FROM market.dim_trade_calendar
  WHERE is_open AND trade_date <= CURRENT_DATE ORDER BY trade_date DESC LIMIT 60
), scope AS (SELECT MIN(trade_date) AS min_date FROM recent_dates), base AS (
  SELECT p.stock_code, p.trade_date, p.close, p.pre_close, p.high, p.low, p.volume, p.is_suspended,
    LAG(p.close, 4) OVER stock_window AS close_4d_ago,
    AVG(p.close) OVER ma4_window AS ma4, AVG(p.close) OVER ma5_window AS ma5,
    AVG(p.close) OVER ma10_window AS ma10, AVG(p.close) OVER ma20_window AS ma20,
    AVG(p.volume) OVER volume5_window AS avg_volume_5d,
    AVG(GREATEST(p.high - p.low, ABS(p.high - p.pre_close), ABS(p.low - p.pre_close))) OVER atr14_window AS atr14
  FROM market.raw_daily_price AS p WHERE p.close IS NOT NULL
  WINDOW stock_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date),
    ma4_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date ROWS BETWEEN 3 PRECEDING AND CURRENT ROW),
    ma5_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW),
    ma10_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date ROWS BETWEEN 9 PRECEDING AND CURRENT ROW),
    ma20_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW),
    volume5_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date ROWS BETWEEN 5 PRECEDING AND 1 PRECEDING),
    atr14_window AS (PARTITION BY p.stock_code ORDER BY p.trade_date ROWS BETWEEN 13 PRECEDING AND CURRENT ROW)
), features AS (
  SELECT stock_code, trade_date,
    CASE WHEN pre_close IS NULL OR pre_close = 0 THEN NULL ELSE close / pre_close - 1 END AS ret_1d,
    CASE WHEN close_4d_ago IS NULL OR close_4d_ago = 0 THEN NULL ELSE close / close_4d_ago - 1 END AS ret_5d,
    ma4, ma5, ma10, ma20, CASE WHEN ma4 IS NULL OR ma4 = 0 THEN NULL ELSE close / ma4 - 1 END AS close_ma4_gap,
    ma4 - LAG(ma4) OVER (PARTITION BY stock_code ORDER BY trade_date) AS ma4_slope,
    CASE WHEN avg_volume_5d IS NULL OR avg_volume_5d = 0 THEN NULL ELSE volume / avg_volume_5d END AS volume_ratio_5d,
    atr14, is_suspended, 'v1'::text AS feature_version,
    'feature_daily_v1_incremental_' || TO_CHAR(CURRENT_DATE, 'YYYYMMDD') AS batch_id
  FROM base
)
INSERT INTO model.feature_daily (stock_code, trade_date, ret_1d, ret_5d, ma4, ma5, ma10, ma20, close_ma4_gap, ma4_slope, volume_ratio_5d, atr14, is_suspended, feature_version, batch_id, updated_at)
SELECT f.stock_code, f.trade_date, f.ret_1d, f.ret_5d, f.ma4, f.ma5, f.ma10, f.ma20, f.close_ma4_gap, f.ma4_slope, f.volume_ratio_5d, f.atr14, f.is_suspended, f.feature_version, f.batch_id, CURRENT_TIMESTAMP
FROM features AS f CROSS JOIN scope AS s WHERE f.trade_date >= s.min_date
ON CONFLICT (stock_code, trade_date, feature_version) DO UPDATE SET
  ret_1d = EXCLUDED.ret_1d, ret_5d = EXCLUDED.ret_5d, ma4 = EXCLUDED.ma4, ma5 = EXCLUDED.ma5,
  ma10 = EXCLUDED.ma10, ma20 = EXCLUDED.ma20, close_ma4_gap = EXCLUDED.close_ma4_gap,
  ma4_slope = EXCLUDED.ma4_slope, volume_ratio_5d = EXCLUDED.volume_ratio_5d, atr14 = EXCLUDED.atr14,
  is_suspended = EXCLUDED.is_suspended, batch_id = EXCLUDED.batch_id, updated_at = CURRENT_TIMESTAMP
"""

_HEALTH_SQL = """
WITH requested AS (
  SELECT %s::date AS trade_date
), expected_universe AS (
  SELECT stock.stock_code
  FROM market.dim_stock AS stock
  CROSS JOIN requested
  WHERE stock.is_active
    AND (
      NOT EXISTS (
        SELECT 1 FROM market.stock_instrument_period AS known
        WHERE known.stock_code = stock.stock_code
      )
      OR EXISTS (
        SELECT 1 FROM market.stock_instrument_period AS period
        WHERE period.stock_code = stock.stock_code
          AND period.listing_date <= requested.trade_date
          AND (period.delist_date IS NULL OR period.delist_date > requested.trade_date)
      )
    )
)
SELECT 'expected_trade_date' AS name, MAX(calendar.trade_date)::text AS value
FROM market.dim_trade_calendar AS calendar,requested
WHERE calendar.is_open AND calendar.trade_date <= requested.trade_date
UNION ALL SELECT 'latest_price_date', MAX(price.trade_date)::text
FROM market.raw_daily_price AS price,requested WHERE price.trade_date <= requested.trade_date
UNION ALL SELECT 'latest_feature_date', MAX(feature.trade_date)::text
FROM model.feature_daily AS feature,requested
WHERE feature.feature_version = 'v1' AND feature.trade_date <= requested.trade_date
UNION ALL SELECT 'active_stock_count', COUNT(*)::text FROM expected_universe
UNION ALL SELECT 'today_stock_count', COUNT(*)::text
FROM expected_universe AS stock
JOIN market.raw_daily_price AS price
  ON price.stock_code = stock.stock_code AND price.close IS NOT NULL
CROSS JOIN requested
WHERE price.trade_date = requested.trade_date
UNION ALL SELECT 'today_adjustment_factor_count', COUNT(*)::text
FROM expected_universe AS stock
JOIN market.stock_adjustment_factor_daily AS factor
  ON factor.stock_code = stock.stock_code
CROSS JOIN requested
WHERE factor.trade_date = requested.trade_date
UNION ALL SELECT 'today_index_count', COUNT(*)::text
FROM market.raw_daily_index AS index_price,requested
WHERE index_price.trade_date = requested.trade_date
  AND index_price.index_code = ANY(ARRAY['000001.SH', '399001.SZ', '399006.SZ', '000300.SH', '000688.SH'])
UNION ALL SELECT 'today_feature_count', COUNT(*)::text
FROM expected_universe AS stock
JOIN model.feature_daily AS feature
  ON feature.stock_code = stock.stock_code AND feature.feature_version = 'v1'
CROSS JOIN requested
WHERE feature.trade_date = requested.trade_date
UNION ALL SELECT 'invalid_ohlc_rows', COUNT(*)::text
FROM market.raw_daily_price AS price,requested
WHERE price.trade_date = requested.trade_date AND (
  price.high < price.low OR price.open < 0 OR price.high < 0 OR price.low < 0
  OR price.close < 0 OR price.volume < 0 OR price.amount < 0
  OR (NOT (
      COALESCE(price.is_suspended, false)
      OR (
        price.open = 0 AND price.high = 0 AND price.low = 0
        AND price.volume = 0 AND price.amount = 0
        AND price.close = price.pre_close AND price.pre_close > 0
      )
      OR (
        price.open = 0 AND price.high = 0 AND price.low = 0 AND price.close = 0
        AND price.volume = 0 AND price.amount = 0
      )
    )
    AND (
      price.open <= 0 OR price.high <= 0 OR price.low <= 0
      OR price.close <= 0 OR price.volume <= 0 OR price.amount <= 0
    )
  )
)
"""
