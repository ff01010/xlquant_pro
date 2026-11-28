"""LangChain tool for querying the normalized official A-share news warehouse."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from langchain_core.tools import tool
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

_OFFICIAL_SOURCES = ('cninfo', 'csrc', 'sse', 'szse')


async def _search(
  keywords: str | None,
  sources: list[str] | None,
  symbols: list[str] | None,
  hours: int,
  limit: int,
) -> list[dict[str, Any]]:
  if not ASHARE_DB_ENABLED:
    raise RuntimeError('A-share news warehouse is not configured')
  allowed_sources = [source for source in sources or _OFFICIAL_SOURCES if source in _OFFICIAL_SOURCES]
  if not allowed_sources:
    return []
  stock_codes = [symbol.strip().upper() for symbol in symbols or [] if symbol.strip()]
  pattern = f'%{keywords.strip()}%' if keywords and keywords.strip() else None
  query = '''SELECT
      article.article_id, article.source, article.article_type, article.title,
      article.summary, article.url, article.published_at,
      COALESCE(array_agg(link.stock_code) FILTER (WHERE link.stock_code IS NOT NULL), '{}') AS stock_codes
    FROM textdata.news_article AS article
    LEFT JOIN textdata.news_stock_link AS link ON link.article_id = article.article_id
    WHERE article.source = ANY(%s)
      AND article.published_at >= %s
      AND (%s::text IS NULL OR article.title ILIKE %s OR article.summary ILIKE %s)
      AND (
        cardinality(%s::text[]) = 0 OR EXISTS (
          SELECT 1 FROM textdata.news_stock_link AS related
          WHERE related.article_id = article.article_id AND related.stock_code = ANY(%s::text[])
        )
      )
    GROUP BY article.article_id
    ORDER BY article.published_at DESC, article.article_id DESC
    LIMIT %s'''
  kwargs = {
    'host': ASHARE_DB_HOST, 'port': ASHARE_DB_PORT, 'dbname': ASHARE_DB_NAME,
    'user': ASHARE_DB_USER, 'password': ASHARE_DB_PASSWORD,
    'options': '-c default_transaction_read_only=on', 'row_factory': dict_row,
  }
  async with await AsyncConnection.connect(**kwargs) as connection:
    async with connection.cursor() as cursor:
      await cursor.execute(
        query,
        (allowed_sources, datetime.now() - timedelta(hours=hours), pattern, pattern, pattern, stock_codes, stock_codes, limit),
      )
      return list(await cursor.fetchall())


@tool(response_format='content_and_artifact')
async def search_official_ashare_news(
  keywords: str | None = None,
  sources: list[str] | None = None,
  symbols: list[str] | None = None,
  hours: int = 72,
  limit: int = 20,
) -> tuple[str, dict[str, Any]]:
  """Search official Chinese market disclosures and regulation news.

  Use for A-share company announcements, regulatory actions, exchange notices,
  policy changes and disclosure verification. Results only come from CNINFO,
  CSRC, Shanghai Stock Exchange and Shenzhen Stock Exchange; every result
  includes the original URL and publication time.

  Args:
    keywords: Optional Chinese keyword, company name or event term.
    sources: Optional subset of cninfo, csrc, sse, szse.
    symbols: Optional A-share symbols, such as 600519.SH or 000001.SZ.
    hours: Lookback window in hours, from 1 to 720.
    limit: Maximum result count, from 1 to 50.
  """
  normalized_hours = max(1, min(hours, 720))
  normalized_limit = max(1, min(limit, 50))
  rows = await _search(keywords, sources, symbols, normalized_hours, normalized_limit)
  articles = [
    {
      'id': str(row['article_id']),
      'source': row['source'],
      'type': row['article_type'],
      'title': row['title'],
      'summary': row['summary'],
      'url': row['url'],
      'published_at': row['published_at'].isoformat() if row['published_at'] else None,
      'symbols': row['stock_codes'] or [],
    }
    for row in rows
  ]
  return json.dumps({'articles': articles}, ensure_ascii=False), {'type': 'official_ashare_news', 'articles': articles}
