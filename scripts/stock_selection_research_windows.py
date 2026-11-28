"""Build reproducible half-year walk-forward windows from available daily bars."""

from __future__ import annotations

from datetime import date, timedelta

from psycopg import Connection


Fold = tuple[str, tuple[str, str], tuple[str, str], tuple[str, str]]
TestWindow = tuple[str, str, str]


def latest_completed_test_end(connection: Connection, as_of: date) -> date:
  """Require 20 later index bars so every signal in a test segment can settle."""
  candidate = _latest_half_year_end(as_of)
  while True:
    with connection.cursor() as cursor:
      cursor.execute(
        """SELECT COUNT(*) FROM market.raw_daily_index
          WHERE index_code='000300.SH' AND trade_date>%s AND trade_date<=%s""",
        (candidate, as_of),
      )
      settled_days = int(cursor.fetchone()[0])
    if settled_days >= 20:
      return candidate
    candidate = _shift_months(candidate, -6)


def rolling_folds(connection: Connection, as_of: date, count: int = 5) -> tuple[Fold, ...]:
  latest_end = latest_completed_test_end(connection, as_of)
  ends = [_shift_months(latest_end, -6 * offset) for offset in range(count - 1, -1, -1)]
  return tuple(_fold_from_test_end(test_end) for test_end in ends)


def rolling_test_windows(connection: Connection, as_of: date, count: int = 5) -> tuple[TestWindow, ...]:
  return tuple((fold_key, test[0], test[1]) for fold_key, _, _, test in rolling_folds(connection, as_of, count))


def _fold_from_test_end(test_end: date) -> Fold:
  test_start = _month_start(_shift_months(test_end, -5))
  validation_end = test_start - timedelta(days=1)
  validation_start = _month_start(_shift_months(validation_end, -5))
  train_end = validation_start - timedelta(days=1)
  train_start = _month_start(_shift_months(train_end, -17))
  half = 1 if test_start.month == 2 else 2
  return (
    f"WF{test_start.year}H{half}",
    (train_start.isoformat(), train_end.isoformat()),
    (validation_start.isoformat(), validation_end.isoformat()),
    (test_start.isoformat(), test_end.isoformat()),
  )


def _latest_half_year_end(value: date) -> date:
  if value.month >= 8:
    return date(value.year, 7, 31)
  if value.month >= 2:
    return date(value.year, 1, 31)
  return date(value.year - 1, 7, 31)


def _month_start(value: date) -> date:
  return value.replace(day=1)


def _shift_months(value: date, months: int) -> date:
  month_index = value.year * 12 + value.month - 1 + months
  year, month_zero = divmod(month_index, 12)
  month = month_zero + 1
  month_end = _month_start(date(year, month, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
  return date(year, month, min(value.day, month_end.day))
