from src.server.services.global_market_debate_service import (
  GlobalMarketDebateService,
  _snapshot_context,
  _snapshot_hash,
)


def test_snapshot_hash_is_stable_for_equivalent_payloads() -> None:
  first = {
    "analysis_date": "2026-07-30",
    "items": [{"index_code": "SOXX", "price": 200.0}],
    "missing": ["^HSI"],
  }
  second = {
    "missing": ["^HSI"],
    "items": [{"price": 200.0, "index_code": "SOXX"}],
    "analysis_date": "2026-07-30",
  }

  assert _snapshot_hash(first) == _snapshot_hash(second)


def test_snapshot_context_retains_missing_data() -> None:
  payload = {
    "analysis_date": "2026-07-30",
    "items": [
      {
        "name": "日经 225",
        "index_code": "^N225",
        "price": 41000.0,
        "pct_chg": 0.2,
        "captured_at": "2026-07-30T08:30:00+08:00",
        "market_phase": "asia_open",
      }
    ],
    "missing": ["SOXX"],
  }

  context = _snapshot_context(payload)

  assert "日经 225" in context
  assert "缺失：SOXX" in context


def test_service_accepts_injected_llm() -> None:
  llm = object()

  assert GlobalMarketDebateService(llm_service=llm)._get_llm_service() is llm
