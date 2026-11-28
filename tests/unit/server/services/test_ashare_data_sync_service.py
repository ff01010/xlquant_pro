"""Unit tests for the system-owned A-share EOD synchronization service."""

import asyncio
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

import src.server.services.ashare_data_sync_service as sync_module

from src.server.services.ashare_data_sync_service import (
    AshareDataSyncService,
    DailyBar,
    SinaDailySource,
    StockMaster,
    _in_recovery_window,
    _next_sync_check,
    _next_run,
    _eastmoney_index_symbol,
    _eastmoney_stock_symbol,
    _derive_adjustment_factor_rows,
    _sina_index_symbol,
    _sina_stock_symbol,
    _upsert_rows,
)


def _bar(symbol: str, trade_date: date, close: float) -> DailyBar:
    return DailyBar(
        symbol=symbol,
        trade_date=trade_date,
        open=close - 0.1,
        high=close + 0.2,
        low=close - 0.3,
        close=close,
        change_amount=0.1,
        pct_chg=1.0,
        volume=100.0,
        amount=1000.0,
    )


def test_next_run_rolls_over_after_daily_time():
    before = datetime.fromisoformat('2026-08-14T15:44:00+08:00')
    after = datetime.fromisoformat('2026-08-14T15:45:00+08:00')

    assert _next_run(before, '15:45').isoformat() == '2026-08-14T15:45:00+08:00'
    assert _next_run(after, '15:45').isoformat() == '2026-08-15T15:45:00+08:00'


def test_recovery_schedule_catches_up_after_daily_time():
    after_close_trigger = datetime.fromisoformat('2026-08-14T15:45:01+08:00')
    after_cutoff = datetime.fromisoformat('2026-08-14T18:00:00+08:00')

    assert _in_recovery_window(after_close_trigger, '15:45')
    assert not _in_recovery_window(after_cutoff, '15:45')
    assert _next_sync_check(after_close_trigger, '15:45').isoformat() == '2026-08-14T15:50:00+08:00'
    assert _next_sync_check(after_cutoff, '15:45').isoformat() == '2026-08-15T15:45:00+08:00'


def test_source_normalizes_sina_stock_and_index_fields():
    stock_bars = SinaDailySource._stock_bars(
        [
            {'代码': 'sh600000', '今开': '10', '最高': '11', '最低': '9', '最新价': '10.5', '昨收': '10', '涨跌额': '0.5', '涨跌幅': '5', '成交量': '200', '成交额': '2100'},
            {'代码': 'sz000001', '今开': 10.5, '最高': 12, '最低': 10, '最新价': 11.5, '昨收': 10.5, '涨跌额': 1, '涨跌幅': 9.52, '成交量': 300, '成交额': 3300},
        ],
        date(2026, 8, 14),
        {'600000.SH'},
    )
    index_bars = SinaDailySource._index_bars(
        [{'代码': 'sh000001', '今开': 3900, '最高': 3950, '最低': 3880, '最新价': 3920, '昨收': 3910, '涨跌额': 10, '涨跌幅': 0.25, '成交量': 200, '成交额': 2000}],
        date(2026, 8, 14),
    )

    assert [bar.symbol for bar in stock_bars] == ['600000.SH']
    assert stock_bars[0].pre_close == 10.0
    assert index_bars[0].symbol == '000001.SH'
    assert index_bars[0].amount == 2000.0
    assert _sina_stock_symbol('bj920000') == '920000.BJ'
    assert _sina_index_symbol('sz399001') == '399001.SZ'


def test_eastmoney_source_normalizes_stock_and_index_codes():
    assert _eastmoney_stock_symbol('600000') == '600000.SH'
    assert _eastmoney_stock_symbol('920000') == '920000.BJ'
    assert _eastmoney_index_symbol('000300') == '000300.SH'


def test_source_discovers_beijing_stocks_and_normalizes_history():
    masters = SinaDailySource._stock_masters([
        {'代码': 'bj920000', '名称': '北交样本'},
        {'代码': 'sh600000', '名称': '沪市样本'},
    ])
    history = SinaDailySource._history_bars([
        {'date': '2026-08-25', 'open': 10, 'high': 11, 'low': 9, 'close': 10.5, 'volume': 100, 'amount': 1050},
    ], '920000.BJ')

    assert [(stock.symbol, stock.board) for stock in masters] == [
        ('600000.SH', None), ('920000.BJ', '北交所'),
    ]
    assert history[0].symbol == '920000.BJ'
    assert history[0].trade_date == date(2026, 8, 25)
    assert history[0].change_amount is None


def test_upsert_rows_derives_pre_close_and_respects_table_schema():
    bars = [_bar('600000.SH', date(2026, 8, 13), 10.0), _bar('600000.SH', date(2026, 8, 14), 11.0)]

    stock_rows = _upsert_rows(bars, {'600000.SH': 9.5}, is_stock=True)
    index_rows = _upsert_rows(bars, {'600000.SH': 9.5}, is_stock=False)

    assert [row[6] for row in stock_rows] == [9.5, 10.0]
    assert len(stock_rows[0]) == 14
    assert stock_rows[0][-3:] == (None, False, 'sina')
    assert len(index_rows[0]) == 12
    assert index_rows[0][-1] == 'sina'


def test_upsert_rows_derives_history_return_from_previous_close():
    history_bar = DailyBar(
        symbol='920000.BJ', trade_date=date(2026, 8, 25), open=10, high=11,
        low=9, close=10.5, change_amount=None, pct_chg=None, volume=100, amount=1050,
    )

    row = _upsert_rows([history_bar], {'920000.BJ': 10.0}, is_stock=True)[0]

    assert row[6] == 10.0
    assert row[7] == 0.5
    assert row[8] == 5.0


def test_derived_adjustment_factors_continue_existing_anchor_and_seed_new_listing():
    rows = [
        {
            'stock_code': '600000.SH',
            'trade_date': date(2026, 10, 8),
            'pre_close': Decimal('9.50'),
            'previous_close': Decimal('10.00'),
            'previous_factor': Decimal('1.25'),
        },
        {
            'stock_code': '001999.SZ',
            'trade_date': date(2026, 10, 8),
            'pre_close': Decimal('8.00'),
            'previous_close': None,
            'previous_factor': None,
        },
    ]

    factors = _derive_adjustment_factor_rows(rows)

    assert factors == [
        ('600000.SH', date(2026, 10, 8), Decimal('1.315789473684210526315789474'), 'exchange_pre_close_derived'),
        ('001999.SZ', date(2026, 10, 8), Decimal('1'), 'exchange_pre_close_derived'),
    ]


def test_derived_adjustment_factors_reject_missing_anchor():
    rows = [{
        'stock_code': '600000.SH',
        'trade_date': date(2026, 10, 8),
        'pre_close': Decimal('9.50'),
        'previous_close': Decimal('10.00'),
        'previous_factor': None,
    }]

    with pytest.raises(ValueError, match='missing adjustment-factor anchor'):
        _derive_adjustment_factor_rows(rows)


def test_snapshot_falls_back_to_eastmoney_after_sina_failure(monkeypatch):
    class FailingSina:
        data_source = 'sina'

        async def stock_snapshot(self, target):
            raise RuntimeError('primary unavailable')

    class WorkingEastmoney:
        data_source = 'eastmoney'

        async def stock_snapshot(self, target):
            return [StockMaster('000001.SZ', '样本', 'SZ', None)], [_bar('000001.SZ', target, 10.0)]

        async def index_bars(self, target):
            return [_bar(symbol, target, 10.0) for symbol in (
                '000001.SH', '399001.SZ', '399006.SZ', '000300.SH', '000688.SH',
            )]

    monkeypatch.setattr(
        sync_module,
        'get_ashare_data_sync_config',
        lambda: SimpleNamespace(
            retry_attempts=1,
            retry_delay_seconds=0,
            source_timeout_seconds=1,
            excluded_symbols=(),
        ),
    )
    service = AshareDataSyncService()
    service._source = FailingSina()
    service._fallback_source = WorkingEastmoney()

    snapshot, attempts = asyncio.run(service._fetch_snapshot(
        date(2026, 8, 14),
        True,
        {'000001.SZ'},
    ))

    assert snapshot.source == 'eastmoney'
    assert len(snapshot.stock_bars) == 1
    assert attempts[-1] == {'source': 'eastmoney', 'attempt': 1, 'result': 'success'}
