"""Persist exchange-code-derived board periods for the A-share research universe."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
  )


def _board_for(stock_code: str) -> str | None:
  code, market = stock_code.split(".", maxsplit=1)
  if (market == "SZ" and code.startswith("200")) or (market == "SH" and code.startswith("900")):
    return "B股"
  if market == "BJ":
    return "北交所"
  if market == "SZ" and code.startswith(("300", "301")):
    return "创业板"
  if market == "SH" and code.startswith(("688", "689")):
    return "科创板"
  if market in {"SH", "SZ"}:
    return "主板"
  return None


def _load_rows(connection: Connection) -> list[tuple[str, date, date | None, str]]:
  with connection.cursor() as cursor:
    cursor.execute("SELECT stock_code,listing_date,delist_date FROM market.stock_lifecycle_period ORDER BY stock_code")
    rows = cursor.fetchall()
  return [
    (stock_code, listing_date, delist_date, board)
    for stock_code, listing_date, delist_date in rows
    if (board := _board_for(stock_code)) is not None
  ]


def _persist(connection: Connection, rows: list[tuple[str, date, date | None, str]]) -> dict[str, Any]:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM market.stock_board_period WHERE data_source='exchange_code_rule'")
    with cursor.copy(
      "COPY market.stock_board_period (stock_code,effective_start,effective_end,board,data_source) FROM STDIN"
    ) as copy:
      for stock_code, start, end, board in rows:
        copy.write_row((stock_code, start, end, board, "exchange_code_rule"))
    cursor.execute(
      """UPDATE market.dim_stock AS stock SET board=period.board
        FROM market.stock_board_period AS period
        WHERE period.stock_code=stock.stock_code AND period.data_source='exchange_code_rule'
          AND (stock.board IS NULL OR btrim(stock.board)='')"""
    )
    filled_master_rows = cursor.rowcount
    detail = {"period_count": len(rows), "filled_master_rows": filled_master_rows, "data_source": "exchange_code_rule"}
    cursor.execute(
      """INSERT INTO app.data_quality_log (run_date,check_name,status,detail)
        VALUES (%s,'stock_board_period_sync','pass',%s)""",
      (date.today(), json.dumps(detail, ensure_ascii=False, sort_keys=True)),
    )
  connection.commit()
  return detail


def main() -> None:
  connection = _connect()
  try:
    print(json.dumps(_persist(connection, _load_rows(connection)), ensure_ascii=False))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
