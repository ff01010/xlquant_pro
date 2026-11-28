"""Calculate observational historical trend scores, score buckets, and Rank IC."""

from __future__ import annotations

import argparse
import json
from uuid import UUID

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


def _clear_run(connection: Connection, run_id: UUID) -> None:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_factor_observation WHERE research_run_id=%s", (run_id,))
    cursor.execute("DELETE FROM model.stock_selection_factor_result WHERE research_run_id=%s", (run_id,))
    cursor.execute("DELETE FROM model.stock_selection_rank_ic_summary WHERE research_run_id=%s", (run_id,))
    cursor.execute("DELETE FROM model.stock_selection_rank_ic_daily WHERE research_run_id=%s", (run_id,))
    cursor.execute("DELETE FROM model.stock_selection_score_observation WHERE research_run_id=%s", (run_id,))
  connection.commit()


def _build(connection: Connection, run_id: UUID, source_run_id: UUID) -> dict[str, int]:
  _clear_run(connection, run_id)
  with connection.cursor() as cursor:
    cursor.execute(_SCORE_INSERT_SQL, (source_run_id, run_id, source_run_id))
    scores = cursor.rowcount
    cursor.execute(_BUCKET_OBSERVATION_SQL, (run_id, source_run_id, run_id))
    observations = cursor.rowcount
    cursor.execute(_FACTOR_RESULT_SQL, (run_id, source_run_id, run_id, run_id))
    results = cursor.rowcount
    cursor.execute(_RANK_IC_DAILY_SQL, (source_run_id, run_id, run_id))
    daily_ics = cursor.rowcount
    cursor.execute(_RANK_IC_SUMMARY_SQL, (run_id, run_id))
    summaries = cursor.rowcount
    cursor.execute(
      """UPDATE model.stock_selection_research_run
        SET status='completed',completed_at=now(),failure_reason=NULL,
          methodology=methodology || %s::jsonb
        WHERE research_run_id=%s""",
      (json.dumps({
        "data_stage": "B_point_in_time",
        "universe_coverage": "exchange_delist_covered_instrument_period_a_share_only",
        "source_signal_run": str(source_run_id),
        "industry_definition": "QMT_SW1_point_in_time; accepted_gap_industry_score_zero",
        "price_basis": "raw_price_times_qmt_cumulative_dr",
        "rank_ic_return_metric": "excess_return",
        "score_bucket": "daily_decile_by_total_score",
      }, ensure_ascii=False), run_id),
    )
  connection.commit()
  return {
    "scores": scores,
    "factor_observations": observations,
    "factor_results": results,
    "daily_rank_ics": daily_ics,
    "rank_ic_summaries": summaries,
  }


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  parser.add_argument("--source-run-id", type=UUID, required=True)
  args = parser.parse_args()
  connection = _connect()
  try:
    result = _build(connection, args.run_id, args.source_run_id)
    print(json.dumps(result, ensure_ascii=False))
  finally:
    connection.close()


_SCORE_INSERT_SQL = """
WITH valid_prices AS (
  SELECT p.stock_code,p.trade_date,p.high*factor.cumulative_dr AS high,p.low*factor.cumulative_dr AS low,
    p.close*factor.cumulative_dr AS close,p.pre_close,p.volume,p.amount,board.board,
    industry.industry_name AS industry,(st.stock_code IS NOT NULL) AS is_st,
    ROW_NUMBER() OVER (PARTITION BY p.stock_code ORDER BY p.trade_date) AS history_days,
    CASE WHEN p.pre_close>0 AND ROUND((p.close/p.pre_close-1)::numeric,4) >=
      CASE WHEN board.board='北交所' THEN .30 WHEN board.board IN ('创业板','科创板') THEN .20 ELSE .10 END
      THEN 1 ELSE 0 END AS is_limit_up
  FROM market.raw_daily_price p
  JOIN market.stock_instrument_period instrument ON instrument.stock_code=p.stock_code
    AND instrument.listing_date<=p.trade_date
    AND (instrument.delist_date IS NULL OR instrument.delist_date>p.trade_date)
    AND (instrument.suspension_date IS NULL OR instrument.suspension_date>p.trade_date)
  JOIN market.stock_board_period board ON board.stock_code=p.stock_code
    AND board.effective_start<=p.trade_date
    AND (board.effective_end IS NULL OR board.effective_end>p.trade_date)
  JOIN market.stock_adjustment_factor_daily factor ON factor.stock_code=p.stock_code
    AND factor.trade_date=p.trade_date AND factor.data_source='qmt'
  LEFT JOIN market.stock_industry_period industry ON industry.stock_code=p.stock_code
    AND industry.industry_standard='SW1' AND industry.data_source='qmt_history'
    AND industry.effective_start<=p.trade_date
    AND (industry.effective_end IS NULL OR industry.effective_end>p.trade_date)
  LEFT JOIN market.stock_st_daily st ON st.stock_code=p.stock_code AND st.trade_date=p.trade_date AND st.data_source='qmt'
  WHERE NOT COALESCE(p.is_suspended,false)
    AND p.stock_code NOT LIKE '200%%.SZ' AND p.stock_code NOT LIKE '900%%.SH'
    AND p.open>0 AND p.high>0 AND p.low>0 AND p.close>0
    AND p.volume IS NOT NULL AND p.amount IS NOT NULL
), ma_base AS (
  SELECT *,
    AVG(close) OVER w20 AS ma20,AVG(close) OVER w60 AS ma60,AVG(close) OVER w120 AS ma120,
    MAX(high) OVER w60 AS high60,MAX(high) OVER w120 AS high120,
    AVG(amount) OVER w20 AS amount20,AVG(volume) OVER w5 AS volume5,
    close/(LAG(close,5) OVER w)-1 AS return5,
    close/(LAG(close,20) OVER w)-1 AS return20,
    close/(LAG(close,60) OVER w)-1 AS return60,
    AVG(volume) OVER w5/NULLIF(AVG(volume) OVER w20_prior,0) AS wait_volume_ratio
  FROM valid_prices
  WINDOW w AS (PARTITION BY stock_code ORDER BY trade_date),
    w20 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW),
    w60 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 59 PRECEDING AND CURRENT ROW),
    w120 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 119 PRECEDING AND CURRENT ROW),
    w5 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW),
    w20_prior AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 24 PRECEDING AND 5 PRECEDING)
), features AS (
  SELECT *,ma20/(LAG(ma20,5) OVER w)-1 AS slope20_5,
    ma60/(LAG(ma60,20) OVER w)-1 AS slope60_20,
    ma120/(LAG(ma120,20) OVER w)-1 AS slope120_20,
    close/high60 AS near60,close/high120 AS near120,
    SUM(is_limit_up) OVER w3 AS limit_up_days3
  FROM ma_base
  WINDOW w AS (PARTITION BY stock_code ORDER BY trade_date),
    w3 AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
), industry_base AS (
  SELECT * FROM features
  WHERE history_days>=250 AND NOT is_st AND return5<=.35 AND amount20>1e8
    AND COALESCE(limit_up_days3,0)<3 AND industry IS NOT NULL
), industry_summary AS (
  SELECT trade_date,industry,COUNT(*) AS member_count,
    PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY return60) AS median_return60,
    PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY return20) AS median_return20,
    AVG((close>ma20)::int) AS above_ma20_ratio,
    AVG((near60>=.95)::int) AS near_high60_ratio
  FROM industry_base
  GROUP BY trade_date,industry HAVING COUNT(*)>=5
), industry_strength AS (
  SELECT *,
    CUME_DIST() OVER (PARTITION BY trade_date ORDER BY median_return60) AS return60_percentile,
    CUME_DIST() OVER (PARTITION BY trade_date ORDER BY median_return20) AS return20_percentile
  FROM industry_summary
), raw_scores AS (
  SELECT signal.stock_code,signal.signal_date,signal.rs_percentile,signal.slope20_5,signal.slope60_20,
    signal.slope120_20,signal.near60,signal.near120,signal.atr_ratio,signal.max_drawdown60,
    signal.amount20,signal.breakout_volume_ratio,signal.pullback_volume_ratio,signal.signal_status,
    feature.close/NULLIF(feature.ma20,0)-1 AS close_ma20_gap,feature.wait_volume_ratio,
    strength.return60_percentile*.45+strength.return20_percentile*.25
      +strength.above_ma20_ratio*.20+strength.near_high60_ratio*.10 AS industry_strength
  FROM model.stock_selection_signal_observation signal
  JOIN features feature ON feature.stock_code=signal.stock_code AND feature.trade_date=signal.signal_date
  LEFT JOIN industry_strength strength ON strength.trade_date=signal.signal_date AND strength.industry=feature.industry
  WHERE signal.research_run_id=%s AND NOT feature.is_st
), component_scores AS (
  SELECT *,
    5*LEAST(GREATEST(slope20_5/.03,0),1)
      +8*LEAST(GREATEST((slope60_20-.03)/.05,0),1)
      +7*LEAST(GREATEST((slope120_20-.01)/.03,0),1)
      +5*CASE WHEN close_ma20_gap<=-.000001 OR close_ma20_gap>=.15 THEN 0
        WHEN close_ma20_gap<=.08 THEN LEAST(GREATEST((close_ma20_gap+.000001)/.000001,0),1)
        ELSE LEAST(GREATEST((.15-close_ma20_gap)/.07,0),1) END AS trend_score,
    20*LEAST(GREATEST((rs_percentile-.80)/.20,0),1) AS relative_strength_score,
    8*LEAST(GREATEST((near60-.95)/.05,0),1)
      +7*LEAST(GREATEST((near120-.90)/.10,0),1) AS near_high_score,
    3*LEAST(GREATEST(LOG(10,amount20/1e8),0),1)
      +12*CASE WHEN signal_status='BREAKOUT' THEN
        CASE WHEN breakout_volume_ratio<=1.2 OR breakout_volume_ratio>=4 THEN 0
          WHEN breakout_volume_ratio<=2.5 THEN LEAST(GREATEST((breakout_volume_ratio-1.2)/.3,0),1)
          ELSE LEAST(GREATEST((4-breakout_volume_ratio)/1.5,0),1) END
        WHEN signal_status='PULLBACK' THEN
        CASE WHEN pullback_volume_ratio<=.3 OR pullback_volume_ratio>=1.1 THEN 0
          WHEN pullback_volume_ratio<=.9 THEN LEAST(GREATEST((pullback_volume_ratio-.3)/.2,0),1)
          ELSE LEAST(GREATEST((1.1-pullback_volume_ratio)/.2,0),1) END
        ELSE CASE WHEN wait_volume_ratio<=.4 OR wait_volume_ratio>=3 THEN 0
          WHEN wait_volume_ratio<=1.8 THEN LEAST(GREATEST((wait_volume_ratio-.4)/.4,0),1)
          ELSE LEAST(GREATEST((3-wait_volume_ratio)/1.2,0),1) END END AS volume_score,
    15*COALESCE(industry_strength,0) AS industry_score,
    6*(1-LEAST(GREATEST((max_drawdown60-.05)/.15,0),1))
      +4*CASE WHEN atr_ratio<=.005 OR atr_ratio>=.08 THEN 0
        WHEN atr_ratio<=.05 THEN LEAST(GREATEST((atr_ratio-.005)/.015,0),1)
        ELSE LEAST(GREATEST((.08-atr_ratio)/.03,0),1) END AS stability_score
  FROM raw_scores
), scored AS (
  SELECT *,ROUND((trend_score+relative_strength_score+near_high_score+volume_score+industry_score+stability_score)::numeric,1) AS total_score
  FROM component_scores
), ranked AS (
  SELECT *,ROW_NUMBER() OVER (PARTITION BY signal_date ORDER BY total_score DESC,rs_percentile DESC,amount20 DESC,stock_code) AS score_rank
  FROM scored
)
INSERT INTO model.stock_selection_score_observation
  (research_run_id,source_research_run_id,stock_code,signal_date,total_score,score_rank,
   trend_score,relative_strength_score,near_high_score,volume_score,industry_score,stability_score,industry_strength)
SELECT %s,%s,stock_code,signal_date,total_score,score_rank,
  trend_score,relative_strength_score,near_high_score,volume_score,industry_score,stability_score,industry_strength
FROM ranked
"""


_BUCKET_OBSERVATION_SQL = """
WITH scored AS (
  SELECT stock_code,signal_date,
    NTILE(10) OVER (PARTITION BY signal_date ORDER BY total_score DESC,score_rank) AS score_decile
  FROM model.stock_selection_score_observation WHERE research_run_id=%s
), completed AS (
  SELECT scored.stock_code,scored.signal_date,scored.score_decile,outcome.horizon_days,
    outcome.excess_return,outcome.mfe,outcome.mae,outcome.stock_return,outcome.benchmark_return
  FROM scored JOIN model.stock_selection_signal_outcome outcome
    ON outcome.research_run_id=%s AND outcome.stock_code=scored.stock_code
    AND outcome.signal_date=scored.signal_date AND outcome.status='completed'
)
INSERT INTO model.stock_selection_factor_observation
  (research_run_id,stock_code,signal_date,factor_key,bucket_label,horizon_days,
   excess_return,mfe,mae,stock_return,benchmark_return)
SELECT %s,stock_code,signal_date,'total_score_decile',
  CASE score_decile WHEN 1 THEN '前10%%' WHEN 2 THEN '10%%至20%%' WHEN 3 THEN '20%%至30%%'
    WHEN 4 THEN '30%%至40%%' WHEN 5 THEN '40%%至50%%' WHEN 6 THEN '50%%至60%%'
    WHEN 7 THEN '60%%至70%%' WHEN 8 THEN '70%%至80%%' WHEN 9 THEN '80%%至90%%' ELSE '后10%%' END,
  horizon_days,excess_return,mfe,mae,stock_return,benchmark_return
FROM completed
"""


_FACTOR_RESULT_SQL = """
WITH scored AS (
  SELECT stock_code,signal_date,
    NTILE(10) OVER (PARTITION BY signal_date ORDER BY total_score DESC,score_rank) AS score_decile
  FROM model.stock_selection_score_observation WHERE research_run_id=%s
), all_outcomes AS (
  SELECT scored.score_decile,outcome.horizon_days,outcome.status
  FROM scored JOIN model.stock_selection_signal_outcome outcome
    ON outcome.research_run_id=%s AND outcome.stock_code=scored.stock_code AND outcome.signal_date=scored.signal_date
), status_counts AS (
  SELECT score_decile,horizon_days,COUNT(*) FILTER (WHERE status='pending') AS pending_count,
    COUNT(*) FILTER (WHERE status='skipped') AS skipped_count
  FROM all_outcomes GROUP BY score_decile,horizon_days
), completed AS (
  SELECT observation.bucket_label,observation.horizon_days,observation.stock_return,
    observation.excess_return,observation.mfe,observation.mae
  FROM model.stock_selection_factor_observation observation
  WHERE observation.research_run_id=%s AND observation.factor_key='total_score_decile'
), thresholds AS (
  SELECT bucket_label,horizon_days,PERCENTILE_CONT(.1) WITHIN GROUP (ORDER BY excess_return) AS p10
  FROM completed GROUP BY bucket_label,horizon_days
), summary AS (
  SELECT c.bucket_label,c.horizon_days,COUNT(*) AS sample_count,
    AVG(c.stock_return) AS average_stock_return,
    PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY c.stock_return) AS median_stock_return,
    AVG((c.stock_return>0)::int) AS stock_win_rate,
    AVG(c.excess_return) AS average_excess_return,
    PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY c.excess_return) AS median_excess_return,
    AVG((c.excess_return>0)::int) AS excess_win_rate,
    AVG(c.mfe) AS average_mfe,AVG(c.mae) AS average_mae,
    AVG(c.excess_return) FILTER (WHERE c.excess_return<=t.p10) AS worst_decile_excess_return
  FROM completed c JOIN thresholds t USING (bucket_label,horizon_days)
  GROUP BY c.bucket_label,c.horizon_days,t.p10
), labels AS (
  SELECT 1 AS score_decile,'前10%%' AS bucket_label UNION ALL SELECT 2,'10%%至20%%' UNION ALL SELECT 3,'20%%至30%%'
  UNION ALL SELECT 4,'30%%至40%%' UNION ALL SELECT 5,'40%%至50%%' UNION ALL SELECT 6,'50%%至60%%'
  UNION ALL SELECT 7,'60%%至70%%' UNION ALL SELECT 8,'70%%至80%%' UNION ALL SELECT 9,'80%%至90%%' UNION ALL SELECT 10,'后10%%'
)
INSERT INTO model.stock_selection_factor_result
  (research_run_id,factor_key,bucket_label,horizon_days,sample_count,
   average_excess_return,median_excess_return,excess_win_rate,average_mfe,average_mae,
   worst_decile_excess_return,average_stock_return,median_stock_return,stock_win_rate,pending_count,skipped_count)
SELECT %s,'total_score_decile',s.bucket_label,s.horizon_days,s.sample_count,
  s.average_excess_return,s.median_excess_return,s.excess_win_rate,s.average_mfe,s.average_mae,
  s.worst_decile_excess_return,s.average_stock_return,s.median_stock_return,s.stock_win_rate,
  COALESCE(sc.pending_count,0),COALESCE(sc.skipped_count,0)
FROM summary s JOIN labels label USING (bucket_label)
LEFT JOIN status_counts sc ON sc.score_decile=label.score_decile AND sc.horizon_days=s.horizon_days
"""


_RANK_IC_DAILY_SQL = """
WITH joined AS (
  SELECT score.signal_date,score.stock_code,score.score_rank,outcome.horizon_days,outcome.excess_return,
    RANK() OVER (PARTITION BY score.signal_date,outcome.horizon_days ORDER BY outcome.excess_return DESC) AS outcome_rank
  FROM model.stock_selection_score_observation score
  JOIN model.stock_selection_signal_outcome outcome
    ON outcome.research_run_id=%s AND outcome.stock_code=score.stock_code
    AND outcome.signal_date=score.signal_date AND outcome.status='completed'
  WHERE score.research_run_id=%s
), daily AS (
  SELECT signal_date,horizon_days,COUNT(*) AS sample_count,
    CORR(score_rank::double precision,outcome_rank::double precision) AS rank_ic
  FROM joined GROUP BY signal_date,horizon_days HAVING COUNT(*)>=2
)
INSERT INTO model.stock_selection_rank_ic_daily (research_run_id,trade_date,horizon_days,sample_count,rank_ic)
SELECT %s,signal_date,horizon_days,sample_count,rank_ic FROM daily
"""


_RANK_IC_SUMMARY_SQL = """
INSERT INTO model.stock_selection_rank_ic_summary
  (research_run_id,horizon_days,sample_days,average_daily_sample,average_rank_ic,median_rank_ic,positive_rank_ic_rate)
SELECT %s,horizon_days,COUNT(*),AVG(sample_count),AVG(rank_ic),
  PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY rank_ic),AVG((rank_ic>0)::int)
FROM model.stock_selection_rank_ic_daily
WHERE research_run_id=%s AND rank_ic IS NOT NULL
GROUP BY horizon_days
"""


if __name__ == "__main__":
  main()
