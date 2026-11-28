import { describe, expect, it } from 'vitest';
import type { SimulatedEntry } from '../api';
import { groupSimulatedEntries } from '../simulatedEntries';

function entry(overrides: Partial<SimulatedEntry>): SimulatedEntry {
  return {
    entry_id: 'entry-1',
    stock_code: '002827.SZ',
    stock_name: '高争民爆',
    industry: '化工',
    risk_warning_statuses: [],
    entry_rule: 'breakout_same_close',
    entry_price_basis: 'same_close',
    trigger_date: '2026-09-07',
    planned_entry_date: '2026-09-08',
    entry_date: '2026-09-08',
    entry_price: '32.100000',
    status: 'entered',
    unavailable_reason: null,
    horizon_days: 20,
    net_return: null,
    excess_return: null,
    outcome_status: 'pending',
    current_return_date: '2026-09-09',
    holding_days: 2,
    current_close_price: '33.000000',
    current_net_return: '0.025000',
    current_excess_return: '0.015000',
    current_return_status: 'available',
    current_return_unavailable_reason: null,
    outcome_exit_date: null,
    source_context: {},
    daily_returns: [],
    ...overrides,
  };
}

describe('groupSimulatedEntries', () => {
  it('merges rule samples that represent the same simulated trade', () => {
    const grouped = groupSimulatedEntries([
      entry({ entry_id: 'breakout', entry_rule: 'breakout_same_close' }),
      entry({ entry_id: 'retest', entry_rule: 'breakout_retest_same_close' }),
    ]);

    expect(grouped).toHaveLength(1);
    expect(grouped[0].entry_ids).toEqual(['breakout', 'retest']);
    expect(grouped[0].entry_rule).toBe('breakout_same_close');
    expect(grouped[0].entry_rules).toEqual([
      'breakout_same_close',
      'breakout_retest_same_close',
    ]);
    expect(grouped[0].signal_events).toEqual([{
      trigger_date: '2026-09-07',
      entry_rules: ['breakout_same_close', 'breakout_retest_same_close'],
      signal_status: null,
    }]);
  });

  it('merges repeated signals while the first position is still active', () => {
    const grouped = groupSimulatedEntries([
      entry({ entry_id: 'first' }),
      entry({
        entry_id: 'second',
        entry_rule: 'breakout_retest_same_close',
        trigger_date: '2026-09-08',
        planned_entry_date: '2026-09-09',
      }),
    ]);

    expect(grouped).toHaveLength(1);
    expect(grouped[0].entry_ids).toEqual(['first', 'second']);
    expect(grouped[0].entry_rules).toEqual([
      'breakout_same_close',
      'breakout_retest_same_close',
    ]);
  });

  it('starts a new row after the first twenty-day cycle ends', () => {
    const grouped = groupSimulatedEntries([
      entry({
        entry_id: 'first',
        outcome_status: 'completed',
        outcome_exit_date: '2026-09-26',
      }),
      entry({
        entry_id: 'second',
        trigger_date: '2026-09-26',
        planned_entry_date: '2026-09-27',
        entry_date: '2026-09-27',
      }),
    ]);

    expect(grouped).toHaveLength(2);
  });

  it('sorts positions by displayed net return from positive to negative', () => {
    const grouped = groupSimulatedEntries([
      entry({
        entry_id: 'negative',
        stock_code: '000001.SZ',
        current_net_return: '-0.030000',
      }),
      entry({
        entry_id: 'pending',
        stock_code: '000002.SZ',
        current_net_return: null,
        current_return_status: null,
      }),
      entry({
        entry_id: 'positive',
        stock_code: '000003.SZ',
        current_net_return: '0.080000',
      }),
    ]);

    expect(grouped.map((item) => item.entry_id)).toEqual([
      'positive',
      'negative',
      'pending',
    ]);
  });
});
