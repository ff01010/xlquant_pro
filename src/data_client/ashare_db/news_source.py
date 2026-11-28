"""Read-only A-share news adapter backed by ``ashare_agent``."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row


def _ticker_code(ticker: str) -> str:
  return ticker.strip().upper().split(".", maxsplit=1)[0]


class AshareDatabaseNewsSource:
  """Map persisted news articles to LangAlpha's normalized news contract."""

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

  def _normalize(self, row: dict[str, Any]) -> dict[str, Any]:
    published_at = row["published_at"]
    return {
      "id": str(row["article_id"]),
      "title": row["title"] or "",
      "author": None,
      "description": row["summary"] or "",
      "published_at": published_at.isoformat() if isinstance(published_at, datetime) else published_at,
      "article_url": row["url"] or "",
      "image_url": None,
      "source": {
        "name": row["source"] or "本地资讯库",
        "logo_url": None,
        "homepage_url": None,
        "favicon_url": None,
      },
      "tickers": row.get("tickers") or [],
      "keywords": [],
      "sentiments": None,
    }

  async def get_news(
    self,
    tickers: list[str] | None = None,
    limit: int = 20,
    published_after: str | None = None,
    published_before: str | None = None,
    cursor: str | None = None,
    order: str | None = None,
    sort: str | None = None,
    user_id: str | None = None,
  ) -> dict[str, Any]:
    offset = int(cursor) if cursor and cursor.isdigit() else 0
    ticker_codes = [_ticker_code(ticker) for ticker in tickers or []]
    rows = await self._fetchall(
      """
      SELECT
        article.article_id, article.source, article.url, article.title,
        article.summary, article.published_at,
        COALESCE(array_agg(link.stock_code) FILTER (WHERE link.stock_code IS NOT NULL), '{}') AS tickers
      FROM textdata.news_article AS article
      LEFT JOIN textdata.news_stock_link AS link ON link.article_id = article.article_id
      WHERE (%s::timestamptz IS NULL OR article.published_at >= %s::timestamptz)
        AND (%s::timestamptz IS NULL OR article.published_at <= %s::timestamptz)
        AND (
          cardinality(%s::text[]) = 0
          OR EXISTS (
            SELECT 1 FROM textdata.news_stock_link AS ticker_link
            WHERE ticker_link.article_id = article.article_id
              AND ticker_link.stock_code = ANY(%s::text[])
          )
        )
      GROUP BY article.article_id
      ORDER BY article.published_at DESC NULLS LAST, article.article_id DESC
      LIMIT %s OFFSET %s
      """,
      (
        published_after, published_after, published_before, published_before,
        ticker_codes, ticker_codes, limit, offset,
      ),
    )
    results = [self._normalize(row) for row in rows]
    return {
      "results": results,
      "count": len(results),
      "next_cursor": str(offset + len(results)) if len(results) == limit else None,
    }

  async def get_news_article(
    self, article_id: str, user_id: str | None = None,
  ) -> dict[str, Any] | None:
    rows = await self._fetchall(
      """
      SELECT
        article.article_id, article.source, article.url, article.title,
        article.summary, article.published_at,
        COALESCE(array_agg(link.stock_code) FILTER (WHERE link.stock_code IS NOT NULL), '{}') AS tickers
      FROM textdata.news_article AS article
      LEFT JOIN textdata.news_stock_link AS link ON link.article_id = article.article_id
      WHERE article.article_id = %s
      GROUP BY article.article_id
      """,
      (article_id,),
    )
    return self._normalize(rows[0]) if rows else None

  async def close(self) -> None:
    return None
