"""Rebuild first-entry stock-selection outcomes from immutable daily snapshots."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date

from src.server.services.stock_selection_repository import StockSelectionRepository


def _arguments() -> argparse.Namespace:
  parser = argparse.ArgumentParser()
  parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
  return parser.parse_args()


async def _rebuild(as_of: date) -> None:
  result = await StockSelectionRepository().rebuild_event_outcomes(as_of)
  print(json.dumps({"as_of": str(as_of), **result}, ensure_ascii=False))


def main() -> None:
  arguments = _arguments()
  asyncio.run(_rebuild(arguments.as_of))


if __name__ == "__main__":
  main()
