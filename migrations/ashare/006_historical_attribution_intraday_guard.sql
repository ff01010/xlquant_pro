WITH corrected AS (
  UPDATE model.historical_direction_label_attributions AS attribution
  SET primary_category = CASE
        WHEN attribution.primary_category = 'INTRADAY_REVERSAL' THEN 'NO_CLEAR_CAUSE'
        ELSE attribution.primary_category
      END,
      secondary_categories = COALESCE((
        SELECT jsonb_agg(category)
        FROM jsonb_array_elements_text(attribution.secondary_categories) AS category
        WHERE category <> 'INTRADAY_REVERSAL'
      ), '[]'::jsonb),
      status = CASE
        WHEN attribution.primary_category = 'INTRADAY_REVERSAL' THEN 'unresolved'
        ELSE attribution.status
      END,
      updated_at = now()
  WHERE COALESCE(
      attribution.analysis_snapshot #>> '{deterministic_facts,intraday_path_available}',
      'false'
    ) <> 'true'
    AND (
      attribution.primary_category = 'INTRADAY_REVERSAL'
      OR attribution.secondary_categories @> '["INTRADAY_REVERSAL"]'::jsonb
    )
  RETURNING attribution.attribution_id
)
SELECT count(*) FROM corrected;
