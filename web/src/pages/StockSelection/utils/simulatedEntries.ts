import type { SimulatedEntry, SimulatedSignalEvent } from './api';

export type SimulatedTrade = SimulatedEntry & {
  entry_ids: string[];
  entry_rules: SimulatedEntry['entry_rule'][];
  signal_events: SimulatedSignalEvent[];
};

export function groupSimulatedEntries(entries: SimulatedEntry[]): SimulatedTrade[] {
  const trades: SimulatedTrade[] = [];
  const activeByStock = new Map<string, SimulatedTrade>();
  const ordered = [...entries].sort((left, right) => (
    left.stock_code.localeCompare(right.stock_code)
    || effectiveDate(left).localeCompare(effectiveDate(right))
    || left.trigger_date.localeCompare(right.trigger_date)
  ));
  for (const entry of ordered) {
    const active = activeByStock.get(entry.stock_code);
    if (active === undefined || !belongsToCycle(active, entry)) {
      const trade = createTrade(entry);
      trades.push(trade);
      activeByStock.set(entry.stock_code, trade);
    } else {
      mergeEntry(active, entry);
    }
  }
  for (const trade of trades) {
    trade.signal_events.sort((left, right) => left.trigger_date.localeCompare(right.trigger_date));
  }
  return trades.sort(compareByNetReturn);
}

function compareByNetReturn(left: SimulatedTrade, right: SimulatedTrade): number {
  const leftReturn = displayedNetReturn(left);
  const rightReturn = displayedNetReturn(right);
  if (leftReturn === null && rightReturn === null) {
    return effectiveDate(right).localeCompare(effectiveDate(left));
  }
  if (leftReturn === null) return 1;
  if (rightReturn === null) return -1;
  return rightReturn - leftReturn
    || effectiveDate(right).localeCompare(effectiveDate(left));
}

function displayedNetReturn(entry: SimulatedEntry): number | null {
  const value = entry.net_return ?? entry.current_net_return;
  if (value === null) return null;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

function belongsToCycle(trade: SimulatedTrade, entry: SimulatedEntry): boolean {
  if (trade.outcome_exit_date !== null) {
    return entry.trigger_date < trade.outcome_exit_date;
  }
  if (trade.status === 'triggered') return true;
  if (trade.status === 'entered' && trade.outcome_status !== 'completed' && trade.outcome_status !== 'skipped') {
    return true;
  }
  return trade.trigger_date === entry.trigger_date
    && trade.planned_entry_date === entry.planned_entry_date;
}

function createTrade(entry: SimulatedEntry): SimulatedTrade {
  return {
    ...entry,
    entry_ids: [entry.entry_id],
    entry_rules: rulesForEntry(entry),
    signal_events: eventsForEntry(entry),
  };
}

function mergeEntry(trade: SimulatedTrade, entry: SimulatedEntry): void {
  trade.entry_ids.push(entry.entry_id);
  trade.entry_rules = Array.from(new Set([
    ...trade.entry_rules,
    ...rulesForEntry(entry),
  ]));
  for (const event of eventsForEntry(entry)) {
    const existing = trade.signal_events.find(
      (current) => current.trigger_date === event.trigger_date,
    );
    if (existing === undefined) {
      trade.signal_events.push(event);
    } else {
      existing.entry_rules = Array.from(new Set([
        ...existing.entry_rules,
        ...event.entry_rules,
      ]));
    }
  }
  trade.risk_warning_statuses = Array.from(new Set([
    ...trade.risk_warning_statuses,
    ...entry.risk_warning_statuses,
  ]));
}

function rulesForEntry(entry: SimulatedEntry): SimulatedEntry['entry_rule'][] {
  return Array.from(new Set([
    entry.entry_rule,
    ...(entry.source_context.entry_rules ?? []),
    ...(entry.source_context.signal_events ?? []).flatMap((event) => event.entry_rules),
  ]));
}

function eventsForEntry(entry: SimulatedEntry): SimulatedSignalEvent[] {
  const events: SimulatedSignalEvent[] = [{
    trigger_date: entry.trigger_date,
    entry_rules: [entry.entry_rule],
    signal_status: null,
  }];
  for (const event of entry.source_context.signal_events ?? []) {
    const existing = events.find((current) => current.trigger_date === event.trigger_date);
    if (existing === undefined) {
      events.push({
        ...event,
        entry_rules: [...event.entry_rules],
      });
    } else {
      existing.entry_rules = Array.from(new Set([
        ...existing.entry_rules,
        ...event.entry_rules,
      ]));
      existing.signal_status = event.signal_status;
    }
  }
  return events;
}

function effectiveDate(entry: SimulatedEntry): string {
  return entry.entry_date ?? entry.planned_entry_date ?? entry.trigger_date;
}
