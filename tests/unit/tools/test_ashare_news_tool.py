"""Tests for the official A-share news retrieval tool."""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from src.tools.ashare_news import tool as tool_module


@pytest.mark.asyncio
async def test_official_news_tool_limits_range_and_preserves_source_url(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  mock_search = AsyncMock(return_value=[{
    'article_id': 42,
    'source': 'sse',
    'article_type': 'exchange',
    'title': '测试公告',
    'summary': '',
    'url': 'https://www.sse.com.cn/example',
    'published_at': datetime(2026, 8, 21, 10, 0),
    'stock_codes': ['600519.SH'],
  }])
  monkeypatch.setattr(tool_module, '_search', mock_search)

  content, artifact = await tool_module.search_official_ashare_news.coroutine(
    keywords='公告',
    sources=['sse', 'invalid'],
    symbols=['600519.SH'],
    hours=999,
    limit=99,
  )

  mock_search.assert_awaited_once_with(
    '公告', ['sse', 'invalid'], ['600519.SH'], 720, 50,
  )
  assert 'https://www.sse.com.cn/example' in content
  assert artifact['type'] == 'official_ashare_news'
  assert artifact['articles'][0]['source'] == 'sse'
