"""Synchronize net-profit-gap earnings events from AKShare and QMT."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from typing import Any


_QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--backend-container", default="xlquant_pro-backend-1")
  parser.add_argument("--start-period", type=date.fromisoformat, default=date(2020, 12, 31))
  parser.add_argument("--end-period", type=date.fromisoformat, default=_current_quarter_end())
  return parser.parse_args(argv)


def _current_quarter_end(today: date | None = None) -> date:
  current = today or date.today()
  quarter = (current.month - 1) // 3
  month, day = _QUARTER_ENDS[quarter]
  return date(current.year, month, day)


def _report_periods(start: date, end: date) -> list[date]:
  if end < start:
    raise ValueError("end period must not be before start period")
  return [
    date(year, month, day)
    for year in range(start.year, end.year + 1)
    for month, day in _QUARTER_ENDS
    if start <= date(year, month, day) <= end
  ]


def _docker_python(container: str, code: str, payload: Any) -> str:
  completed = subprocess.run(
    ["docker", "exec", "-i", container, "/app/.venv/bin/python", "-c", code],
    input=json.dumps(payload, ensure_ascii=False),
    text=True,
    encoding="utf-8",
    capture_output=True,
    check=False,
  )
  if completed.returncode != 0:
    detail = completed.stderr.strip() or completed.stdout.strip()
    raise RuntimeError(f"Warehouse operation failed: {detail}")
  return completed.stdout.strip()


def _load_stock_map(container: str) -> dict[str, str]:
  code = r'''
import json, os, psycopg
with psycopg.connect(host=os.environ["ASHARE_DB_HOST"], port=os.environ["ASHARE_DB_PORT"],
  dbname=os.environ["ASHARE_DB_NAME"], user=os.environ["ASHARE_DB_USER"],
  password=os.environ["ASHARE_DB_PASSWORD"]) as connection:
  with connection.cursor() as cursor:
    cursor.execute("""SELECT stock_code FROM market.dim_stock
      WHERE stock_code NOT LIKE '200%%.SZ' AND stock_code NOT LIKE '900%%.SH'""")
    rows = [row[0] for row in cursor.fetchall()]
print(json.dumps(rows))
'''
  rows = json.loads(_docker_python(container, code, {}))
  result: dict[str, str] = {}
  for stock_code in rows:
    raw_code = str(stock_code).split(".", 1)[0]
    result.setdefault(raw_code, str(stock_code))
  return result


def _number(value: Any) -> float | None:
  if value is None:
    return None
  try:
    result = float(value)
  except (TypeError, ValueError):
    return None
  return None if math.isnan(result) or math.isinf(result) else result


def _iso_date(value: Any) -> str | None:
  if value is None or str(value) in {"", "NaT", "nan", "None"}:
    return None
  if isinstance(value, date):
    return value.isoformat()
  parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
  return parsed.date().isoformat()


def _clean_text(value: Any) -> str:
  return "".join(
    "�" if 0xD800 <= ord(character) <= 0xDFFF else character
    for character in str(value).replace("\x00", "")
  )


def _json_value(value: Any) -> Any:
  if value is None:
    return None
  if isinstance(value, (date, datetime)):
    return value.isoformat()
  numeric = _number(value)
  if numeric is not None and not isinstance(value, str):
    return numeric
  text = _clean_text(value)
  return None if text in {"nan", "NaT", "None"} else text


def _payload(row: dict[str, Any]) -> dict[str, Any]:
  return {str(key): _json_value(value) for key, value in row.items() if str(key) != "序号"}


def _forecast_records(
  frame: Any,
  report_date: date,
  stock_map: dict[str, str],
) -> list[tuple[Any, ...]]:
  records: list[tuple[Any, ...]] = []
  for row in frame.to_dict(orient="records"):
    raw_code = str(row.get("股票代码", "")).zfill(6)
    stock_code = stock_map.get(raw_code)
    announcement_date = _iso_date(row.get("公告日期"))
    growth_percent = _number(row.get("业绩变动幅度"))
    metric = str(row.get("预测指标") or "")
    if stock_code is None or announcement_date is None or growth_percent is None:
      continue
    if "净利润" not in metric:
      continue
    records.append((
      stock_code,
      report_date.isoformat(),
      announcement_date,
      "forecast",
      _number(row.get("预测数值")),
      _number(row.get("上年同期值")),
      growth_percent / 100.0,
      _json_value(row.get("预告类型")),
      _json_value(row.get("业绩变动原因")) or _json_value(row.get("业绩变动")),
      None,
      "akshare",
      _payload(row),
    ))
  return records


def _express_records(
  frame: Any,
  report_date: date,
  stock_map: dict[str, str],
) -> list[tuple[Any, ...]]:
  records: list[tuple[Any, ...]] = []
  for row in frame.to_dict(orient="records"):
    raw_code = str(row.get("股票代码", "")).zfill(6)
    stock_code = stock_map.get(raw_code)
    announcement_date = _iso_date(row.get("公告日期"))
    growth_percent = _number(row.get("净利润-同比增长"))
    if stock_code is None or announcement_date is None or growth_percent is None:
      continue
    records.append((
      stock_code,
      report_date.isoformat(),
      announcement_date,
      "express",
      _number(row.get("净利润-净利润")),
      _number(row.get("净利润-去年同期")),
      growth_percent / 100.0,
      None,
      None,
      _json_value(row.get("所处行业")),
      "akshare",
      _payload(row),
    ))
  return records


def _persist_akshare(
  container: str,
  records: list[tuple[Any, ...]],
  statuses: list[tuple[Any, ...]],
) -> dict[str, int]:
  code = r'''
import json, os, sys, psycopg
payload = json.load(sys.stdin)
with psycopg.connect(host=os.environ["ASHARE_DB_HOST"], port=os.environ["ASHARE_DB_PORT"],
  dbname=os.environ["ASHARE_DB_NAME"], user=os.environ["ASHARE_DB_USER"],
  password=os.environ["ASHARE_DB_PASSWORD"]) as connection:
  with connection.cursor() as cursor:
    if payload["records"]:
      cursor.executemany("""
        INSERT INTO market.stock_earnings_event (
          stock_code,report_date,announcement_date,event_type,net_profit,
          net_profit_previous,net_profit_growth_yoy,forecast_type,event_summary,
          source_industry,data_source,source_payload
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (stock_code,report_date,announcement_date,event_type,data_source)
        DO UPDATE SET net_profit=EXCLUDED.net_profit,
          net_profit_previous=EXCLUDED.net_profit_previous,
          net_profit_growth_yoy=EXCLUDED.net_profit_growth_yoy,
          forecast_type=EXCLUDED.forecast_type,event_summary=EXCLUDED.event_summary,
          source_industry=EXCLUDED.source_industry,source_payload=EXCLUDED.source_payload,
          fetched_at=CURRENT_TIMESTAMP
      """, [(*row[:-1], json.dumps(row[-1], ensure_ascii=False)) for row in payload["records"]])
    cursor.executemany("""
      INSERT INTO market.stock_earnings_event_sync_status (
        report_date,event_type,data_source,status,record_count,failure_reason
      ) VALUES (%s,%s,'akshare',%s,%s,%s)
      ON CONFLICT (report_date,event_type,data_source) DO UPDATE SET
        status=EXCLUDED.status,record_count=EXCLUDED.record_count,
        failure_reason=EXCLUDED.failure_reason,synced_at=CURRENT_TIMESTAMP
    """, payload["statuses"])
print(json.dumps({"records": len(payload["records"]), "statuses": len(payload["statuses"])}))
'''
  return json.loads(_docker_python(container, code, {"records": records, "statuses": statuses}))


def _persist_qmt_reports(container: str, start: date, end: date) -> dict[str, int]:
  code = r'''
import json, os, sys, psycopg
request = json.load(sys.stdin)
with psycopg.connect(host=os.environ["ASHARE_DB_HOST"], port=os.environ["ASHARE_DB_PORT"],
  dbname=os.environ["ASHARE_DB_NAME"], user=os.environ["ASHARE_DB_USER"],
  password=os.environ["ASHARE_DB_PASSWORD"]) as connection:
  with connection.cursor() as cursor:
    cursor.execute("""
      INSERT INTO market.stock_earnings_event (
        stock_code,report_date,announcement_date,event_type,net_profit,
        net_profit_previous,net_profit_growth_yoy,data_source,source_payload
      )
      SELECT current.stock_code,current.report_date,current.announcement_date,'report',
        current.net_profit_parent,previous.net_profit_parent,
        CASE WHEN current.net_profit_parent IS NOT NULL
          AND previous.net_profit_parent>0
          THEN current.net_profit_parent/previous.net_profit_parent-1 END,
        'qmt',jsonb_build_object('calculation','current/prior_same_period-1')
      FROM market.stock_financial_report AS current
      LEFT JOIN market.stock_financial_report AS previous
        ON previous.stock_code=current.stock_code
        AND previous.data_source='qmt'
        AND previous.report_date=(current.report_date-INTERVAL '1 year')::date
      WHERE current.data_source='qmt' AND current.report_date BETWEEN %s AND %s
      ON CONFLICT (stock_code,report_date,announcement_date,event_type,data_source)
      DO UPDATE SET net_profit=EXCLUDED.net_profit,
        net_profit_previous=EXCLUDED.net_profit_previous,
        net_profit_growth_yoy=EXCLUDED.net_profit_growth_yoy,
        source_payload=EXCLUDED.source_payload,fetched_at=CURRENT_TIMESTAMP
    """, (request["start"], request["end"]))
    inserted = cursor.rowcount
    cursor.execute("""
      INSERT INTO market.stock_earnings_event_sync_status (
        report_date,event_type,data_source,status,record_count
      )
      SELECT report_date,'report','qmt','completed',COUNT(*)
      FROM market.stock_earnings_event
      WHERE event_type='report' AND data_source='qmt' AND report_date BETWEEN %s AND %s
      GROUP BY report_date
      ON CONFLICT (report_date,event_type,data_source) DO UPDATE SET
        status='completed',record_count=EXCLUDED.record_count,
        failure_reason=NULL,synced_at=CURRENT_TIMESTAMP
    """, (request["start"], request["end"]))
    cursor.execute("""SELECT COUNT(*) FROM market.stock_earnings_event
      WHERE event_type='report' AND data_source='qmt' AND report_date BETWEEN %s AND %s""",
      (request["start"], request["end"]))
    total = cursor.fetchone()[0]
print(json.dumps({"upserted": inserted, "total": total}))
'''
  return json.loads(_docker_python(
    container,
    code,
    {"start": start.isoformat(), "end": end.isoformat()},
  ))


def _fetch_akshare_events(
  periods: Iterable[date],
  stock_map: dict[str, str],
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[str]]:
  import akshare as ak

  records: list[tuple[Any, ...]] = []
  statuses: list[tuple[Any, ...]] = []
  failures: list[str] = []
  for report_date in periods:
    period_text = report_date.strftime("%Y%m%d")
    for event_type, fetch, normalize in (
      ("forecast", ak.stock_yjyg_em, _forecast_records),
      ("express", ak.stock_yjkb_em, _express_records),
    ):
      try:
        frame = fetch(date=period_text)
        current = normalize(frame, report_date, stock_map)
        records.extend(current)
        statuses.append((report_date.isoformat(), event_type, "completed", len(current), None))
        print(json.dumps({
          "report_date": report_date.isoformat(),
          "event_type": event_type,
          "records": len(current),
        }, ensure_ascii=False), flush=True)
      except Exception as error:
        reason = f"{type(error).__name__}: {error}"
        if report_date >= _current_quarter_end() and event_type == "express":
          statuses.append((report_date.isoformat(), event_type, "completed", 0, None))
          print(json.dumps({
            "report_date": report_date.isoformat(),
            "event_type": event_type,
            "records": 0,
            "reason": "current_period_not_published",
          }, ensure_ascii=False), flush=True)
          continue
        statuses.append((report_date.isoformat(), event_type, "failed", 0, reason))
        failures.append(f"{report_date}:{event_type}:{reason}")
  return records, statuses, failures


def main(argv: Sequence[str] | None = None) -> int:
  args = _parse_args(list(argv) if argv is not None else sys.argv[1:])
  periods = _report_periods(args.start_period, args.end_period)
  stock_map = _load_stock_map(args.backend_container)
  records, statuses, failures = _fetch_akshare_events(periods, stock_map)
  akshare_result = _persist_akshare(args.backend_container, records, statuses)
  qmt_result = _persist_qmt_reports(args.backend_container, args.start_period, args.end_period)
  result = {
    "status": "completed" if not failures else "failed",
    "period_count": len(periods),
    "stock_map_count": len(stock_map),
    "akshare": akshare_result,
    "qmt": qmt_result,
    "failure_count": len(failures),
    "failures": failures,
  }
  print(json.dumps(result, ensure_ascii=False))
  return 0 if not failures else 1


if __name__ == "__main__":
  raise SystemExit(main())
