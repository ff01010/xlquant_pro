"""Automatic ingestion of upstream Chinese market news into ``ashare_agent``."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urljoin
from zoneinfo import ZoneInfo

import httpx
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.config.env import (
  ASHARE_DB_ENABLED,
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from src.config.settings import get_news_ingestion_config

logger = logging.getLogger(__name__)

_SHANGHAI_TZ = ZoneInfo('Asia/Shanghai')
_LOCK_NAME = 'langalpha:news-ingestion'
_BROWSER_HEADERS = {'User-Agent': 'Mozilla/5.0'}
_CNINFO_QUERY_URL = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
_CNINFO_STATIC_BASE = 'https://static.cninfo.com.cn/'
_CSRC_BASE_URL = 'https://www.csrc.gov.cn'
_CSRC_CHANNEL_ID = 'a1a078ee0bc54721ab6b148884c784a8'
_SSE_OFFICIAL_PAGES = (
  'https://www.sse.com.cn/disclosure/listedinfo/announcement/?page=1',
  'https://www.sse.com.cn/regulation/review/',
)
_SZSE_OFFICIAL_PAGES = (
  'https://www.szse.cn/disclosure/notice/',
  'https://www.szse.cn/disclosure/supervision/dynamic/',
)


@dataclass(frozen=True)
class NewsArticle:
  source: str
  article_type: str
  source_id: str
  url: str
  title: str
  summary: str
  content: str
  published_at: datetime
  raw_payload: dict[str, Any]
  stock_codes: tuple[str, ...] = ()

  @property
  def content_hash(self) -> str:
    text = f'{self.title}|{self.summary}|{self.url}'.lower()
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _clean_text(value: Any) -> str:
  plain = re.sub(r'<[^>]+>', '', str(value or ''))
  return html.unescape(re.sub(r'\s+', ' ', plain)).strip()


def _parse_datetime(value: Any) -> datetime | None:
  text = _clean_text(value)
  if not text:
    return None
  if text.isdigit() and len(text) >= 10:
    divisor = 1000 if len(text) >= 13 else 1
    return datetime.fromtimestamp(int(text) / divisor, tz=_SHANGHAI_TZ)
  for pattern in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%Y/%m/%d'):
    try:
      return datetime.strptime(text, pattern).replace(tzinfo=_SHANGHAI_TZ)
    except ValueError:
      continue
  return None


def _cls_sign_value(value: Any, key: str) -> str | None:
  if value is None:
    return None
  if isinstance(value, (str, int, float, bool)):
    return f'{key}={value}'
  if isinstance(value, list):
    return '&'.join(filter(None, (_cls_sign_value(item, f'{key}[{index}]') for index, item in enumerate(value))))
  if isinstance(value, dict):
    return '&'.join(filter(None, (_cls_sign_value(value[name], f'{key}[{name}]') for name in sorted(value))))
  return None


def _cls_sign(params: dict[str, Any]) -> str:
  serialized = '&'.join(filter(None, (_cls_sign_value(params[key], key) for key in sorted(params))))
  digest = hashlib.sha1(serialized.encode('utf-8')).hexdigest()
  return hashlib.md5(digest.encode('utf-8')).hexdigest()


def _article(
  source: str,
  source_id: Any,
  url: str,
  title: Any,
  summary: Any,
  published_at: Any,
  raw_payload: dict[str, Any],
  article_type: str = 'news',
  stock_codes: tuple[str, ...] = (),
) -> NewsArticle | None:
  timestamp = _parse_datetime(published_at)
  clean_title = _clean_text(title)
  clean_url = _clean_text(url)
  if timestamp is None or not clean_title or not clean_url:
    return None
  return NewsArticle(
    source=source,
    article_type=article_type,
    source_id=str(source_id or ''),
    url=clean_url,
    title=clean_title,
    summary=_clean_text(summary),
    content='',
    published_at=timestamp,
    raw_payload=raw_payload,
    stock_codes=stock_codes,
  )


class NewsCollector:
  """Migrate the external provider contracts previously owned by agent_console."""

  def __init__(self, client: httpx.AsyncClient, cninfo_max_pages: int, csrc_max_pages: int) -> None:
    self._client = client
    self._cninfo_max_pages = cninfo_max_pages
    self._csrc_max_pages = csrc_max_pages

  async def headlines(self) -> list[NewsArticle]:
    results = await asyncio.gather(
      self._cls(), self._eastmoney(), self._ths(), return_exceptions=True,
    )
    articles: list[NewsArticle] = []
    for name, result in zip(('cls', 'eastmoney', 'ths'), results, strict=True):
      if isinstance(result, Exception):
        logger.warning('News ingestion source failed | source=%s error=%s', name, result)
      else:
        articles.extend(result)
    return articles

  async def exchanges(self) -> list[NewsArticle]:
    results = await asyncio.gather(self._exchange('sse', _SSE_OFFICIAL_PAGES), self._exchange('szse', _SZSE_OFFICIAL_PAGES), return_exceptions=True)
    articles: list[NewsArticle] = []
    for source, result in zip(('sse', 'szse'), results, strict=True):
      if isinstance(result, Exception):
        logger.warning('Official exchange ingestion failed | source=%s error=%s', source, result)
      else:
        articles.extend(result)
    return articles

  async def csrc(self, start: datetime) -> list[NewsArticle]:
    articles: list[NewsArticle] = []
    for page in range(1, self._csrc_max_pages + 1):
      response = await self._get(_csrc_url(page))
      payload = response.json().get('data') or {}
      rows = payload.get('results') or []
      if not rows:
        break
      older = False
      for row in rows:
        article = _csrc_article(row)
        if article is None:
          continue
        if article.published_at < start:
          older = True
          continue
        articles.append(article)
      if older or page >= _page_count(payload, len(rows)):
        break
    return articles

  async def cninfo(self, start: date, end: date) -> list[NewsArticle]:
    articles: list[NewsArticle] = []
    for page in range(1, self._cninfo_max_pages + 1):
      response = await self._post(_CNINFO_QUERY_URL, data=_cninfo_query(start, end, page))
      payload = response.json()
      rows = payload.get('announcements') or []
      for row in rows:
        article = _cninfo_article(row)
        if article is not None:
          articles.append(article)
      total = int(payload.get('totalAnnouncement') or 0)
      if not rows or page >= _page_count({'total': total}, len(rows)):
        break
    return articles

  async def _cls(self) -> list[NewsArticle]:
    params: dict[str, Any] = {
      'refresh_type': 1, 'rn': 50, 'last_time': 0, 'os': 'web',
      'sv': '8.7.9', 'app': 'CailianpressWeb',
    }
    params['sign'] = _cls_sign(params)
    response = await self._get(
      f'https://www.cls.cn/v1/roll/get_roll_list?{urlencode(params)}',
      headers={'Referer': 'https://www.cls.cn/telegraph'},
    )
    rows = (response.json().get('data') or {}).get('roll_data') or []
    return [article for item in rows if (article := _article(
      'cls', item.get('id'), f"https://www.cls.cn/telegraph/{item.get('id') or ''}",
      item.get('brief') or item.get('content'), item.get('content'), item.get('ctime'), item,
    )) is not None]

  async def _eastmoney(self) -> list[NewsArticle]:
    response = await self._get(
      'https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_50_1_.html',
      headers={'Referer': 'https://kuaixun.eastmoney.com/'},
    )
    match = re.search(r'var ajaxResult=(\{.*\});?', response.text, re.DOTALL)
    if match is None:
      raise ValueError('Eastmoney response does not contain ajaxResult')
    rows = json.loads(match.group(1)).get('LivesList') or []
    return [article for item in rows if (article := _article(
      'eastmoney', item.get('newsid'), f"https://kuaixun.eastmoney.com/a/{item.get('newsid') or ''}",
      item.get('title'), item.get('digest'), item.get('showtime'), item,
    )) is not None]

  async def _ths(self) -> list[NewsArticle]:
    response = await self._get(
      'https://news.10jqka.com.cn/tapp/news/push/stock/?page=1&tag=&track=website&pagesize=50',
      headers={'Referer': 'https://news.10jqka.com.cn/'},
    )
    rows = (response.json().get('data') or {}).get('list') or []
    return [article for item in rows if (article := _article(
      'ths', item.get('seq'), f"https://news.10jqka.com.cn/{item.get('seq') or ''}",
      item.get('title'), item.get('digest') or item.get('remark'), item.get('ctime'), item,
      stock_codes=_ths_stock_codes(item),
    )) is not None]

  async def _exchange(self, source: str, pages: tuple[str, ...]) -> list[NewsArticle]:
    results = await asyncio.gather(*(self._get(page) for page in pages), return_exceptions=True)
    articles: list[NewsArticle] = []
    for page, result in zip(pages, results, strict=True):
      if isinstance(result, Exception):
        logger.warning('Official exchange page failed | source=%s page=%s error=%s', source, page, result)
        continue
      articles.extend(_exchange_articles(source, page, result.text))
    return articles

  async def _get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
    response = await self._client.get(url, headers={**_BROWSER_HEADERS, **(headers or {})})
    response.raise_for_status()
    return response

  async def _post(self, url: str, data: dict[str, str]) -> httpx.Response:
    headers = {
      **_BROWSER_HEADERS,
      'Accept': 'application/json, text/javascript, */*; q=0.01',
      'X-Requested-With': 'XMLHttpRequest',
      'Referer': 'https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search',
    }
    response = await self._client.post(url, data=data, headers=headers)
    response.raise_for_status()
    return response


def _page_count(payload: dict[str, Any], page_size: int) -> int:
  total = int(payload.get('total') or 0)
  return max(1, (total + page_size - 1) // page_size) if total else 1


def _ths_stock_codes(item: dict[str, Any]) -> tuple[str, ...]:
  return tuple(sorted({str(stock.get('stockCode') or '').zfill(6) for stock in item.get('stock') or [] if str(stock.get('stockCode') or '').isdigit()}))


def _csrc_url(page: int) -> str:
  return (
    f'{_CSRC_BASE_URL}/searchList/{_CSRC_CHANNEL_ID}'
    f'?_isAgg=true&_isJson=true&_pageSize=50&_template=index&_rangeTimeGte=&_channelName=&page={page}'
  )


def _csrc_article(item: dict[str, Any]) -> NewsArticle | None:
  article = _article(
    'csrc', item.get('manuscriptId'), urljoin(_CSRC_BASE_URL, str(item.get('url') or '')),
    item.get('title'), item.get('memo') or item.get('content'),
    item.get('publishedTimeStr') or item.get('publishedTime'), item, article_type='regulatory',
  )
  if article is None:
    return None
  return replace(article, content=_clean_text(item.get('content') or item.get('contentHtml')))


def _cninfo_query(start: date, end: date, page: int) -> dict[str, str]:
  return {
    'pageNum': str(page), 'pageSize': '30', 'column': 'sse', 'tabName': 'fulltext',
    'plate': 'shkcp', 'stock': '', 'searchkey': '', 'secid': '', 'category': '',
    'trade': '', 'seDate': f'{start.isoformat()}~{end.isoformat()}', 'sortName': '',
    'sortType': '', 'isHLtitle': 'true',
  }


def _cninfo_article(item: dict[str, Any]) -> NewsArticle | None:
  code = str(item.get('secCode') or '').strip().zfill(6)
  path = str(item.get('adjunctUrl') or '').strip()
  url = path if path.startswith('http') else _CNINFO_STATIC_BASE + path.lstrip('/')
  return _article(
    'cninfo', item.get('announcementId') or item.get('id'), url,
    item.get('announcementTitle'), '', item.get('announcementTime'), item,
    article_type='announcement', stock_codes=(f'{code}.SH',) if code.isdigit() else (),
  )


def _exchange_articles(source: str, page_url: str, content: str) -> list[NewsArticle]:
  """Extract dated document links from the official exchange list pages."""
  articles: list[NewsArticle] = []
  seen: set[str] = set()
  for match in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', content, re.IGNORECASE | re.DOTALL):
    url = urljoin(page_url, html.unescape(match.group(1)).strip())
    title = _clean_text(match.group(2))
    if not title or url in seen or not _is_official_exchange_url(source, url):
      continue
    nearby = _clean_text(content[match.end():match.end() + 180])
    published_at = _parse_datetime(re.search(r'20\d{2}[-/]\d{1,2}[-/]\d{1,2}', nearby).group(0)) if re.search(r'20\d{2}[-/]\d{1,2}[-/]\d{1,2}', nearby) else None
    if published_at is None:
      continue
    article = _article(
      source,
      url.rsplit('/', maxsplit=1)[-1],
      url,
      title,
      '',
      published_at.strftime('%Y-%m-%d %H:%M:%S'),
      {'list_page': page_url},
      article_type='exchange',
    )
    if article is not None:
      seen.add(url)
      articles.append(article)
  return articles


def _is_official_exchange_url(source: str, url: str) -> bool:
  host = url.lower()
  return ('sse.com.cn' in host if source == 'sse' else 'szse.cn' in host)


class NewsIngestionWriter:
  """Own the write connection, advisory lock, idempotent insert and run log."""

  def __init__(self) -> None:
    self._kwargs = {
      'host': ASHARE_DB_HOST, 'port': ASHARE_DB_PORT, 'dbname': ASHARE_DB_NAME,
      'user': ASHARE_DB_USER, 'password': ASHARE_DB_PASSWORD, 'connect_timeout': 10,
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

  async def latest_published_at(self, source: str) -> datetime | None:
    rows = await self._fetchall(
      'SELECT MAX(published_at) AS published_at FROM textdata.news_article WHERE source = %s',
      (source,),
    )
    return rows[0]['published_at'] if rows and rows[0]['published_at'] else None

  async def save(self, articles: list[NewsArticle]) -> int:
    unique = _dedupe_articles(articles)
    if not unique:
      return 0
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.executemany(_ARTICLE_UPSERT_SQL, [_article_row(article) for article in unique])
        await self._upsert_links(cursor, unique)
    return len(unique)

  async def record(self, status: str, detail: dict[str, Any]) -> None:
    await self._execute(
      'INSERT INTO app.data_quality_log (run_date, check_name, status, detail) VALUES (%s, %s, %s, %s)',
      (date.today(), 'news_ingestion', status, json.dumps(detail, ensure_ascii=False, default=str, sort_keys=True)),
    )

  async def _upsert_links(self, cursor: Any, articles: list[NewsArticle]) -> None:
    linked = [article for article in articles if article.stock_codes]
    if not linked:
      return
    await cursor.execute(_ARTICLE_ID_QUERY, ([item.source for item in linked], [item.url for item in linked]))
    ids = {(row['source'], row['url']): row['article_id'] for row in await cursor.fetchall()}
    rows = [
      (ids[(article.source, article.url)], stock_code, stock_code, 1.0)
      for article in linked for stock_code in article.stock_codes
      if (article.source, article.url) in ids
    ]
    if rows:
      await cursor.executemany(_LINK_UPSERT_SQL, rows)

  async def _fetchall(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)
        return list(await cursor.fetchall())

  async def _execute(self, query: str, params: tuple[Any, ...]) -> None:
    async with await AsyncConnection.connect(**self._kwargs) as connection:
      async with connection.cursor() as cursor:
        await cursor.execute(query, params)

  async def latest_any_published_at(self) -> datetime | None:
    rows = await self._fetchall('SELECT MAX(published_at) AS published_at FROM textdata.news_article', ())
    return rows[0]['published_at'] if rows and rows[0]['published_at'] else None


def _dedupe_articles(articles: list[NewsArticle]) -> list[NewsArticle]:
  unique: dict[tuple[str, str], NewsArticle] = {}
  for article in articles:
    unique[(article.source, article.url)] = article
  return list(unique.values())


def _article_row(article: NewsArticle) -> tuple[Any, ...]:
  return (
    article.source, article.article_type, article.source_id, article.url, article.title,
    article.summary, article.content, article.published_at, article.content_hash,
    Jsonb(article.raw_payload),
  )


_ARTICLE_UPSERT_SQL = '''INSERT INTO textdata.news_article (
  source, article_type, source_id, url, title, summary, content, published_at,
  content_hash, raw_payload, parse_status, error_message
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'success', NULL)
ON CONFLICT (source, url) DO UPDATE SET
  source_id = EXCLUDED.source_id, title = EXCLUDED.title, summary = EXCLUDED.summary,
  content = EXCLUDED.content, published_at = EXCLUDED.published_at,
  content_hash = EXCLUDED.content_hash, raw_payload = EXCLUDED.raw_payload,
  parse_status = EXCLUDED.parse_status, error_message = EXCLUDED.error_message'''

_ARTICLE_ID_QUERY = '''SELECT article_id, source, url FROM textdata.news_article
WHERE (source, url) IN (SELECT source, url FROM unnest(%s::text[], %s::text[]) AS keys(source, url))'''

_LINK_UPSERT_SQL = '''INSERT INTO textdata.news_stock_link (
  article_id, stock_code, match_type, match_keyword, confidence
) VALUES (%s, %s, 'source_payload', %s, %s)
ON CONFLICT (article_id, stock_code) DO UPDATE SET
  match_type = EXCLUDED.match_type, match_keyword = EXCLUDED.match_keyword,
  confidence = EXCLUDED.confidence'''


class NewsIngestionService:
  """Run startup catch-up and continuous news ingestion without a host cron job."""

  _instance: NewsIngestionService | None = None

  @classmethod
  def get_instance(cls) -> NewsIngestionService:
    if cls._instance is None:
      cls._instance = cls()
    return cls._instance

  def __init__(self) -> None:
    self._writer = NewsIngestionWriter()
    self._shutdown_event = asyncio.Event()
    self._task: asyncio.Task[None] | None = None

  async def start(self) -> None:
    config = get_news_ingestion_config()
    if not config.enabled:
      logger.info('News ingestion is disabled by config')
      return
    if not ASHARE_DB_ENABLED:
      logger.warning('News ingestion is disabled because database credentials are missing')
      return
    self._shutdown_event.clear()
    self._task = asyncio.create_task(self._run_loop(), name='news_ingestion')
    logger.info('News ingestion service started | interval=%ss', config.interval_seconds)

  async def stop(self) -> None:
    self._shutdown_event.set()
    if self._task and not self._task.done():
      self._task.cancel()
      await asyncio.gather(self._task, return_exceptions=True)

  async def run_once(self) -> dict[str, Any]:
    if not await self._writer.acquire_lock():
      return {'status': 'skipped', 'reason': 'lock_unavailable'}
    try:
      return await self._ingest()
    finally:
      await self._writer.release_lock()

  async def _run_loop(self) -> None:
    while not self._shutdown_event.is_set():
      try:
        await self.run_once()
      except Exception:
        logger.exception('News ingestion run failed')
      try:
        await asyncio.wait_for(self._shutdown_event.wait(), timeout=get_news_ingestion_config().interval_seconds)
      except asyncio.TimeoutError:
        continue

  async def _ingest(self) -> dict[str, Any]:
    config = get_news_ingestion_config()
    now = datetime.now(_SHANGHAI_TZ)
    starts = await self._starts(now, config.bootstrap_lookback_days, config.overlap_hours)
    async with httpx.AsyncClient(timeout=config.request_timeout_seconds, follow_redirects=True) as client:
      collector = NewsCollector(client, config.cninfo_max_pages, config.csrc_max_pages)
      collected = await self._collect_with_retries(collector, starts, now, config)
    articles = [article for group in collected.values() for article in group]
    saved = await self._writer.save(articles)
    latest = await self._writer.latest_any_published_at()
    stale = latest is None or now - _as_shanghai(latest) > timedelta(hours=config.stale_after_hours)
    detail = {
      'fetched': {source: len(rows) for source, rows in collected.items()},
      'saved': saved,
      'latest_published_at': latest.isoformat() if latest else None,
      'stale': stale,
    }
    await self._writer.record('warn' if stale else 'success', detail)
    logger.info('News ingestion completed | %s', detail)
    return {'status': 'success', **detail}

  async def _starts(self, now: datetime, fallback_days: int, overlap_hours: int) -> dict[str, datetime]:
    starts: dict[str, datetime] = {}
    for source in ('cninfo', 'csrc'):
      latest = await self._writer.latest_published_at(source)
      start = latest - timedelta(hours=overlap_hours) if latest else now - timedelta(days=fallback_days)
      starts[source] = start.astimezone(_SHANGHAI_TZ) if start.tzinfo else start.replace(tzinfo=_SHANGHAI_TZ)
    return starts

  async def _collect_with_retries(
    self,
    collector: NewsCollector,
    starts: dict[str, datetime],
    now: datetime,
    config: Any,
  ) -> dict[str, list[NewsArticle]]:
    jobs = {
      'headlines': lambda: collector.headlines(),
      'exchanges': lambda: collector.exchanges(),
      'csrc': lambda: collector.csrc(starts['csrc']),
      'cninfo': lambda: collector.cninfo(starts['cninfo'].date(), now.date()),
    }
    results = await asyncio.gather(*[
      _retry(job, config.retry_attempts, config.retry_delay_seconds, name)
      for name, job in jobs.items()
    ])
    return dict(zip(jobs, results, strict=True))


async def _retry(factory: Any, attempts: int, delay: float, source: str) -> list[NewsArticle]:
  for attempt in range(1, attempts + 1):
    try:
      return await factory()
    except (httpx.HTTPError, ValueError, json.JSONDecodeError) as error:
      if attempt == attempts:
        logger.warning('News ingestion exhausted retries | source=%s error=%s', source, error)
        return []
      await asyncio.sleep(delay * attempt)
  return []


def _as_shanghai(value: datetime) -> datetime:
  return value.astimezone(_SHANGHAI_TZ) if value.tzinfo else value.replace(tzinfo=_SHANGHAI_TZ)
