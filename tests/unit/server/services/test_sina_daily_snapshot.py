from datetime import date

import httpx
import pytest

from src.server.services import ashare_data_sync_service as sync_module


@pytest.mark.asyncio
async def test_stock_snapshot_rejects_incomplete_pages(monkeypatch: pytest.MonkeyPatch) -> None:
  def transport(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith('Market_Center.getHQNodeStockCount'):
      return httpx.Response(200, text='2', request=request)
    return httpx.Response(200, json=[{'symbol': 'sh600000'}], request=request)

  real_client = httpx.AsyncClient
  monkeypatch.setattr(
    sync_module.httpx, 'AsyncClient',
    lambda **kwargs: real_client(transport=httpx.MockTransport(transport), **kwargs),
  )
  with pytest.raises(ValueError, match='incomplete'):
    await sync_module.SinaDailySource().stock_snapshot(date(2026, 11, 9))


@pytest.mark.asyncio
async def test_index_snapshot_excludes_stale_market_dates(monkeypatch: pytest.MonkeyPatch) -> None:
  fields = ['示例', '100', '99', '101', '102', '98', '0', '0', '1000', '2000']
  fields.extend(['0'] * 20)
  valid = ','.join([*fields, '2026-11-09', '15:00:00'])
  stale = ','.join([*fields, '2026-11-06', '15:00:00'])
  payload = f'var hq_str_sh000001="{valid}";\nvar hq_str_sz399001="{stale}";'

  def transport(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=payload.encode('gbk'), request=request)

  real_client = httpx.AsyncClient
  monkeypatch.setattr(
    sync_module.httpx, 'AsyncClient',
    lambda **kwargs: real_client(transport=httpx.MockTransport(transport), **kwargs),
  )
  bars = await sync_module.SinaDailySource().index_bars(date(2026, 11, 9))

  assert [bar.symbol for bar in bars] == ['000001.SH']
  assert bars[0].trade_date == date(2026, 11, 9)
  assert bars[0].close == 101
  assert bars[0].pre_close == 99
