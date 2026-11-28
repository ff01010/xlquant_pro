from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from src.server.services.news_ingestion_service import (
  NewsArticle,
  NewsCollector,
  _cninfo_article,
  _csrc_article,
  _dedupe_articles,
  _exchange_articles,
)


@pytest.mark.asyncio
async def test_headline_collector_normalizes_three_live_sources() -> None:
  async def handler(request: httpx.Request) -> httpx.Response:
    if 'cls.cn' in request.url.host:
      return httpx.Response(200, json={'data': {'roll_data': [{
        'id': 1, 'brief': 'CLS headline', 'content': 'CLS summary', 'ctime': 1786500000,
      }]}})
    if 'eastmoney.com' in request.url.host:
      return httpx.Response(200, text='var ajaxResult={"LivesList":[{"newsid":"2","title":"EM headline","digest":"EM summary","showtime":"2026-08-21 09:00:00"}]};')
    return httpx.Response(200, json={'data': {'list': [{
      'seq': '3', 'title': 'THS headline', 'digest': 'THS summary', 'ctime': '1786500000',
      'stock': [{'stockCode': '600519'}],
    }]}})

  transport = httpx.MockTransport(handler)
  async with httpx.AsyncClient(transport=transport) as client:
    articles = await NewsCollector(client, cninfo_max_pages=1, csrc_max_pages=1).headlines()

  assert [article.source for article in articles] == ['cls', 'eastmoney', 'ths']
  assert articles[-1].stock_codes == ('600519',)


@pytest.mark.asyncio
async def test_csrc_collector_stops_after_reaching_incremental_watermark() -> None:
  payload = {'data': {'total': 2, 'results': [
    {'manuscriptId': 'new', 'title': '新资讯', 'url': '/new', 'memo': '摘要', 'publishedTimeStr': '2026-08-21 10:00:00'},
    {'manuscriptId': 'old', 'title': '旧资讯', 'url': '/old', 'memo': '摘要', 'publishedTimeStr': '2026-08-01 10:00:00'},
  ]}}

  transport = httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
  async with httpx.AsyncClient(transport=transport) as client:
    articles = await NewsCollector(client, cninfo_max_pages=1, csrc_max_pages=5).csrc(
      datetime.fromisoformat('2026-08-20T00:00:00+08:00'),
    )

  assert [article.source_id for article in articles] == ['new']


def test_official_source_converters_keep_metadata() -> None:
  csrc = _csrc_article({
    'manuscriptId': 'csrc-1', 'title': '<em>监管</em>资讯', 'url': '/article',
    'memo': '摘要', 'content': '<p>正文</p>', 'publishedTimeStr': '2026-08-21 10:00:00',
  })
  cninfo = _cninfo_article({
    'announcementId': 'cninfo-1', 'secCode': '688001', 'announcementTitle': '公告',
    'adjunctUrl': 'finalpage/2026-08-21/1.PDF', 'announcementTime': 1787277600000,
  })

  assert csrc is not None
  assert csrc.content == '正文'
  assert cninfo is not None
  assert cninfo.stock_codes == ('688001.SH',)
  assert cninfo.url == 'https://static.cninfo.com.cn/finalpage/2026-08-21/1.PDF'


def test_exchange_converter_keeps_official_link_and_publication_date() -> None:
  content = '''
    <a href="/disclosure/listedinfo/announcement/c/new/2026-08-21/123.pdf">测试公告</a>
    <span>2026-08-21</span>
  '''

  articles = _exchange_articles(
    'sse',
    'https://www.sse.com.cn/disclosure/listedinfo/announcement/?page=1',
    content,
  )

  assert len(articles) == 1
  assert articles[0].source == 'sse'
  assert articles[0].url == 'https://www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2026-08-21/123.pdf'
  assert articles[0].published_at.date().isoformat() == '2026-08-21'


def test_dedupe_uses_source_and_original_url() -> None:
  article = NewsArticle(
    source='cls', article_type='news', source_id='1', url='https://example.test/1',
    title='title', summary='first', content='',
    published_at=datetime.fromisoformat('2026-08-21T10:00:00+08:00'), raw_payload={},
  )
  replacement = NewsArticle(
    source='cls', article_type='news', source_id='1', url='https://example.test/1',
    title='title', summary='updated', content='',
    published_at=datetime.fromisoformat('2026-08-21T10:01:00+08:00'), raw_payload={},
  )

  deduped = _dedupe_articles([article, replacement])

  assert deduped == [replacement]
