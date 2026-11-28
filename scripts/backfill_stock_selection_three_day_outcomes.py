"""Backfill D3 outcomes without deleting retained D40 audit rows."""

from __future__ import annotations

import argparse
import asyncio
from datetime import date
import json

from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.stock_selection_review_service import StockSelectionReviewService


def _arguments() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
  return parser.parse_args()


async def _backfill(as_of: date) -> None:
  repository = StockSelectionRepository()
  formal_processed = await repository.settle_event_outcomes(as_of)
  simulated_completed_evaluations = await StockSelectionReviewService(
    repository
  ).settle_due(as_of)
  print(json.dumps({
    "as_of": str(as_of),
    "formal_rows_processed": formal_processed,
    "simulated_completed_evaluations": simulated_completed_evaluations,
  }, ensure_ascii=False))


def main() -> None:
  arguments = _arguments()
  asyncio.run(_backfill(arguments.as_of))


if __name__ == "__main__":
  main()
