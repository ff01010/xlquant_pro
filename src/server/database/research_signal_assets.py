"""Persistence for immutable research labels, predictions, policies and signals."""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Json

from src.config.env import ASHARE_DB_HOST, ASHARE_DB_NAME, ASHARE_DB_PASSWORD, ASHARE_DB_PORT, ASHARE_DB_USER


def _connect_kwargs() -> dict[str, object]:
  return {
    "host": ASHARE_DB_HOST,
    "port": ASHARE_DB_PORT,
    "dbname": ASHARE_DB_NAME,
    "user": ASHARE_DB_USER,
    "password": ASHARE_DB_PASSWORD,
    "row_factory": dict_row,
  }


async def create_label_schema(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_label_schema", "schema_key", user_id, payload["schema_key"])
      await cur.execute(
        """INSERT INTO model.research_label_schema
          (owner_user_id, visibility, schema_key, version, display_name, labels, status)
          VALUES (%s, %s, %s, %s, %s, %s, 'draft') RETURNING *""",
        (user_id, payload["visibility"], payload["schema_key"], version, payload["display_name"], Json(payload["labels"])),
      )
      return dict(await cur.fetchone())


async def publish_label_schema(user_id: str, label_schema_id: str) -> dict[str, Any] | None:
  return await _publish_owned_asset("research_label_schema", "label_schema_id", user_id, label_schema_id)


async def list_label_schemas(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT * FROM model.research_label_schema
    WHERE owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'published')
    ORDER BY created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def create_action_policy(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
  schema = await _visible_label_schema(user_id, str(payload["label_schema_id"]))
  if schema is None:
    raise ValueError("标签池不存在或无权访问")
  _validate_mapping(schema["labels"], payload["mappings"])
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_action_policy", "policy_key", user_id, payload["policy_key"])
      await cur.execute(
        """INSERT INTO model.research_action_policy
          (owner_user_id, visibility, policy_key, version, display_name, label_schema_id, mappings, status)
          VALUES (%s, %s, %s, %s, %s, %s, %s, 'draft') RETURNING *""",
        (user_id, payload["visibility"], payload["policy_key"], version, payload["display_name"], payload["label_schema_id"], Json(payload["mappings"])),
      )
      return dict(await cur.fetchone())


async def publish_action_policy(user_id: str, action_policy_id: str) -> dict[str, Any] | None:
  policy = await _owned_asset("research_action_policy", "action_policy_id", user_id, action_policy_id)
  if policy is None:
    return None
  schema = await _visible_label_schema(user_id, str(policy["label_schema_id"]))
  if schema is None or schema["status"] != "published":
    raise ValueError("动作策略只能引用已发布标签池")
  _validate_mapping(schema["labels"], policy["mappings"])
  return await _publish_owned_asset("research_action_policy", "action_policy_id", user_id, action_policy_id)


async def list_action_policies(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT * FROM model.research_action_policy
    WHERE owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'published')
    ORDER BY created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def create_model_version(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
  schema = await _visible_label_schema(user_id, str(payload["label_schema_id"]))
  if schema is None:
    raise ValueError("标签池不存在或无权访问")
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_model_version", "model_key", user_id, payload["model_key"])
      await cur.execute(
        """INSERT INTO model.research_model_version
          (owner_user_id, visibility, model_key, version, display_name, label_schema_id,
           factor_definition_id, source_code, source_hash, input_contract, status, validation_report)
          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'validated', %s) RETURNING *""",
        (
          user_id, payload["visibility"], payload["model_key"], version, payload["display_name"],
          payload["label_schema_id"], payload["factor_definition_id"], payload["source_code"],
          payload["source_hash"], Json(payload["input_contract"]), Json(payload["validation_report"]),
        ),
      )
      return dict(await cur.fetchone())


async def publish_model_version(user_id: str, model_version_id: str) -> dict[str, Any] | None:
  model = await _owned_asset("research_model_version", "model_version_id", user_id, model_version_id)
  if model is None:
    return None
  schema = await _visible_label_schema(user_id, str(model["label_schema_id"]))
  if schema is None or schema["status"] != "published":
    raise ValueError("模型只能引用已发布标签池")
  factor = await _visible_asset(
    "research_factor_definition", "factor_definition_id", user_id, str(model["factor_definition_id"]),
  )
  if factor is None or factor["status"] != "published":
    raise ValueError("模型只能引用已发布因子版本")
  return await _publish_owned_asset("research_model_version", "model_version_id", user_id, model_version_id)


async def list_model_versions(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT model_version_id, model_key, version, display_name, label_schema_id,
      factor_definition_id, visibility, source_hash, input_contract, status, validation_report,
      created_at, published_at
    FROM model.research_model_version
    WHERE owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'published')
    ORDER BY created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def create_prediction_dataset(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_prediction_dataset", "dataset_key", user_id, payload["dataset_key"])
      await cur.execute(
        """INSERT INTO model.research_prediction_dataset
          (owner_user_id, visibility, dataset_key, version, display_name, model_version_id,
           label_schema_id, factor_value_dataset_id, timeframe, status)
          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'draft') RETURNING *""",
        (
          user_id, payload["visibility"], payload["dataset_key"], version,
          payload["display_name"], payload["model_version_id"], payload["label_schema_id"],
          payload["factor_value_dataset_id"], payload["timeframe"],
        ),
      )
      return dict(await cur.fetchone())


async def get_prediction_creation_context(
  user_id: str,
  model_version_id: str,
  factor_value_dataset_id: str,
) -> dict[str, Any] | None:
  query = """SELECT model.status AS model_status, model.label_schema_id AS model_label_schema_id,
      model.factor_definition_id AS model_factor_definition_id, model.input_contract,
      factor_dataset.factor_definition_id AS dataset_factor_definition_id,
      factor_dataset.status AS factor_dataset_status,
      factor_dataset.instrument AS factor_instrument, factor_dataset.timeframe AS factor_timeframe,
      factor_dataset.start_date AS factor_start_date, factor_dataset.end_date AS factor_end_date,
      factor.factor_key, factor.version AS factor_version
    FROM model.research_model_version AS model
    CROSS JOIN model.research_factor_value_dataset AS factor_dataset
    JOIN model.research_factor_definition AS factor
      ON factor.factor_definition_id = factor_dataset.factor_definition_id
    WHERE model.model_version_id = %s AND factor_dataset.factor_value_dataset_id = %s
      AND (model.owner_user_id = %s OR (model.team_id = 'default' AND model.visibility = 'team' AND model.status = 'published'))
      AND (factor_dataset.owner_user_id = %s OR (factor_dataset.team_id = 'default' AND factor_dataset.visibility = 'team' AND factor_dataset.status = 'generated'))"""
  return await _fetch_one(query, (model_version_id, factor_value_dataset_id, user_id, user_id))


async def create_factor_definition(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_factor_definition", "factor_key", user_id, payload["factor_key"])
      await cur.execute(
        """INSERT INTO model.research_factor_definition
          (owner_user_id, visibility, factor_key, version, display_name, timeframe, formula,
           formula_hash, required_window, status, validation_report, source_type, source_code,
           source_hash, input_contract, output_contract)
          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s, %s, %s, %s, %s)
          RETURNING *""",
        (user_id, payload["visibility"], payload["factor_key"], version, payload["display_name"], payload["timeframe"],
         payload["formula"], payload["formula_hash"], payload["required_window"], Json(payload["validation_report"]),
         payload["source_type"], payload["source_code"], payload["source_hash"], Json(payload["input_contract"]),
         Json(payload["output_contract"])),
      )
      return dict(await cur.fetchone())


async def publish_factor_definition(user_id: str, factor_definition_id: str) -> dict[str, Any] | None:
  return await _publish_owned_asset("research_factor_definition", "factor_definition_id", user_id, factor_definition_id)


async def list_factor_definitions(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT * FROM model.research_factor_definition
    WHERE owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'published')
    ORDER BY created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def get_factor_definition(user_id: str, factor_definition_id: str) -> dict[str, Any] | None:
  return await _visible_asset("research_factor_definition", "factor_definition_id", user_id, factor_definition_id)


async def fetch_factor_source_rows(instrument: str, end_date: Any, row_limit: int) -> list[dict[str, Any]]:
  query = """SELECT trade_date, open, high, low, close, pre_close, pct_chg, volume, amount
    FROM market.raw_daily_price WHERE stock_code = %s AND trade_date <= %s
    ORDER BY trade_date DESC LIMIT %s"""
  rows = await _fetch_all(query, (instrument, end_date, row_limit))
  return list(reversed(rows))


async def create_factor_value_dataset(
  user_id: str,
  payload: dict[str, Any],
  values: list[dict[str, Any]],
) -> dict[str, Any]:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_factor_value_dataset", "dataset_key", user_id, payload["dataset_key"])
      await cur.execute(
        """INSERT INTO model.research_factor_value_dataset
          (owner_user_id, visibility, dataset_key, version, display_name, factor_definition_id,
           instrument, timeframe, start_date, end_date, status)
          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'draft') RETURNING *""",
        (user_id, payload["visibility"], payload["dataset_key"], version, payload["display_name"],
         payload["factor_definition_id"], payload["instrument"], payload["timeframe"], payload["start_date"], payload["end_date"]),
      )
      dataset = dict(await cur.fetchone())
      await cur.executemany(_INSERT_FACTOR_VALUE_SQL, [_factor_value_row(dataset["factor_value_dataset_id"], value) for value in values])
      await cur.execute(
        """UPDATE model.research_factor_value_dataset
          SET status = 'generated', record_count = %s, generated_at = now()
          WHERE factor_value_dataset_id = %s RETURNING *""",
        (len(values), dataset["factor_value_dataset_id"]),
      )
      return dict(await cur.fetchone())


async def get_factor_definition_by_version(
  user_id: str,
  factor_key: str,
  version: int,
) -> dict[str, Any] | None:
  query = """SELECT * FROM model.research_factor_definition
    WHERE factor_key = %s AND version = %s AND status = 'published' AND
      (owner_user_id = %s OR (team_id = 'default' AND visibility = 'team'))"""
  return await _fetch_one(query, (factor_key, version, user_id))


async def list_factor_value_datasets(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT * FROM model.research_factor_value_dataset
    WHERE owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'generated')
    ORDER BY created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def list_factor_value_records(user_id: str, factor_value_dataset_id: str, limit: int) -> list[dict[str, Any]]:
  dataset = await _visible_asset("research_factor_value_dataset", "factor_value_dataset_id", user_id, factor_value_dataset_id)
  if dataset is None:
    raise ValueError("因子值数据集不存在或无权访问")
  query = """SELECT instrument, factor_time, available_at, factor_value, quality_status
    FROM model.research_factor_value_record WHERE factor_value_dataset_id = %s
    ORDER BY factor_time LIMIT %s"""
  return await _fetch_all(query, (factor_value_dataset_id, limit))


async def list_factor_price_preview(user_id: str, factor_value_dataset_id: str, limit: int) -> list[dict[str, Any]]:
  dataset = await _visible_asset("research_factor_value_dataset", "factor_value_dataset_id", user_id, factor_value_dataset_id)
  if dataset is None:
    raise ValueError("因子值数据集不存在或无权访问")
  query = """SELECT record.factor_time, record.available_at, record.factor_value, record.quality_status,
      price.open AS open_price, price.high AS high_price, price.low AS low_price,
      price.close AS close_price, price.volume
    FROM model.research_factor_value_record AS record
    LEFT JOIN market.raw_daily_price AS price ON price.stock_code = record.instrument
      AND price.trade_date = record.factor_time::date
    WHERE record.factor_value_dataset_id = %s
    ORDER BY record.factor_time LIMIT %s"""
  return await _fetch_all(query, (factor_value_dataset_id, limit))


async def append_prediction_records(user_id: str, prediction_dataset_id: str, records: list[dict[str, Any]]) -> int:
  dataset = await _owned_asset("research_prediction_dataset", "prediction_dataset_id", user_id, prediction_dataset_id)
  if dataset is None or dataset["status"] not in {"draft", "generated"}:
    raise ValueError("预测数据集不存在或不可写入")
  schema = await _visible_label_schema(user_id, str(dataset["label_schema_id"]))
  if schema is None:
    raise ValueError("预测数据集标签池不可用")
  label_ids = {str(item["label_id"]) for item in schema["labels"]}
  _validate_prediction_labels(records, label_ids)
  rows = [_prediction_row(prediction_dataset_id, record) for record in records]
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor() as cur:
      await cur.executemany(_INSERT_PREDICTION_SQL, rows)
      await cur.execute("UPDATE model.research_prediction_dataset SET status = 'generated' WHERE prediction_dataset_id = %s", (prediction_dataset_id,))
  return len(rows)


async def get_prediction_execution_context(user_id: str, prediction_dataset_id: str) -> dict[str, Any] | None:
  query = """SELECT dataset.*, model.source_code, model.source_hash, model.input_contract,
      schema.labels AS label_definitions, factor_dataset.instrument AS factor_instrument,
      factor_dataset.status AS factor_dataset_status, factor_dataset.start_date AS factor_start_date,
      factor_dataset.end_date AS factor_end_date, factor_dataset.timeframe AS factor_timeframe,
      factor.factor_key, factor.version AS factor_version
    FROM model.research_prediction_dataset AS dataset
    JOIN model.research_model_version AS model ON model.model_version_id = dataset.model_version_id
    JOIN model.research_label_schema AS schema ON schema.label_schema_id = dataset.label_schema_id
    LEFT JOIN model.research_factor_value_dataset AS factor_dataset
      ON factor_dataset.factor_value_dataset_id = dataset.factor_value_dataset_id
    LEFT JOIN model.research_factor_definition AS factor
      ON factor.factor_definition_id = factor_dataset.factor_definition_id
    WHERE dataset.prediction_dataset_id = %s AND dataset.owner_user_id = %s"""
  return await _fetch_one(query, (prediction_dataset_id, user_id))


async def list_prediction_factor_records(
  factor_value_dataset_id: str,
  start_date: Any,
  end_date: Any,
) -> list[dict[str, Any]]:
  query = """SELECT instrument, factor_time, available_at, factor_value, quality_status
    FROM model.research_factor_value_record
    WHERE factor_value_dataset_id = %s
      AND factor_time >= %s::date
      AND factor_time < (%s::date + INTERVAL '1 day')
    ORDER BY factor_time"""
  return await _fetch_all(query, (factor_value_dataset_id, start_date, end_date))


async def fetch_next_trade_dates(start_date: Any, limit: int) -> list[Any]:
  query = """SELECT trade_date FROM market.dim_trade_calendar
    WHERE is_open = true AND trade_date > %s ORDER BY trade_date LIMIT %s"""
  rows = await _fetch_all(query, (start_date, limit))
  return [row["trade_date"] for row in rows]


async def list_prediction_datasets(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT dataset.*, COUNT(record.signal_id) AS record_count
    FROM model.research_prediction_dataset AS dataset
    LEFT JOIN model.research_prediction_record AS record ON record.prediction_dataset_id = dataset.prediction_dataset_id
    WHERE dataset.owner_user_id = %s OR (dataset.team_id = 'default' AND dataset.visibility = 'team' AND dataset.status IN ('generated', 'evaluated'))
    GROUP BY dataset.prediction_dataset_id ORDER BY dataset.created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def set_prediction_evaluations(user_id: str, prediction_dataset_id: str, records: list[dict[str, Any]]) -> int:
  dataset = await _owned_asset("research_prediction_dataset", "prediction_dataset_id", user_id, prediction_dataset_id)
  if dataset is None or dataset["status"] not in {"generated", "evaluated"}:
    raise ValueError("预测数据集不存在或不可评价")
  schema = await _visible_label_schema(user_id, str(dataset["label_schema_id"]))
  if schema is None:
    raise ValueError("预测数据集标签池不可用")
  label_ids = {str(item["label_id"]) for item in schema["labels"]}
  _validate_actual_labels(records, label_ids)
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      predictions = await _fetch_predicted_records(cur, prediction_dataset_id, records)
      rows = _evaluation_rows(prediction_dataset_id, records, predictions)
      await cur.executemany(_UPSERT_EVALUATION_SQL, rows)
      await cur.execute("UPDATE model.research_prediction_dataset SET status = 'evaluated' WHERE prediction_dataset_id = %s", (prediction_dataset_id,))
  return len(rows)


async def get_prediction_metrics(
  user_id: str,
  prediction_dataset_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
  dataset = await _visible_prediction_dataset(user_id, prediction_dataset_id)
  if dataset is None:
    raise ValueError("预测数据集不存在或无权访问")
  schema = await _visible_label_schema(user_id, str(dataset["label_schema_id"]))
  if schema is None:
    raise ValueError("预测数据集标签池不可用")
  records = await _fetch_all(_PREDICTION_EVALUATION_SQL, (prediction_dataset_id,))
  return dataset, records, [str(item["label_id"]) for item in schema["labels"]]


async def build_signal_dataset(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
  dataset = await _visible_prediction_dataset(user_id, str(payload["prediction_dataset_id"]))
  policy = await _visible_action_policy(user_id, str(payload["action_policy_id"]))
  if dataset is None or dataset["status"] not in {"generated", "evaluated"}:
    raise ValueError("预测数据集不可用于发布信号")
  if policy is None or policy["status"] != "published":
    raise ValueError("信号数据集只能引用已发布动作策略")
  if dataset["label_schema_id"] != policy["label_schema_id"]:
    raise ValueError("预测数据集与动作策略必须引用同一标签池")
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      version = await _next_version(cur, "research_signal_dataset", "dataset_key", user_id, payload["dataset_key"])
      signal_dataset = await _insert_signal_dataset(cur, user_id, payload, version)
      record_count = await _insert_signal_records(cur, signal_dataset, dataset, policy)
      manifest = _signal_manifest(signal_dataset, dataset, policy, record_count)
      await cur.execute(
        "UPDATE model.research_signal_dataset SET status = 'published', manifest = %s, published_at = now() WHERE signal_dataset_id = %s RETURNING *",
        (Json(manifest), signal_dataset["signal_dataset_id"]),
      )
      return {**dict(await cur.fetchone()), "record_count": record_count}


async def list_signal_datasets(user_id: str) -> list[dict[str, Any]]:
  query = """SELECT dataset.*, COUNT(record.signal_id) AS record_count
    FROM model.research_signal_dataset AS dataset
    LEFT JOIN model.research_signal_record AS record ON record.signal_dataset_id = dataset.signal_dataset_id
    WHERE dataset.owner_user_id = %s OR (dataset.team_id = 'default' AND dataset.visibility = 'team' AND dataset.status = 'published')
    GROUP BY dataset.signal_dataset_id ORDER BY dataset.created_at DESC"""
  return await _fetch_all(query, (user_id,))


async def get_signal_dataset(user_id: str, signal_dataset_id: str) -> dict[str, Any] | None:
  return await _visible_signal_dataset(user_id, signal_dataset_id)


async def list_signal_records(
  user_id: str,
  signal_dataset_id: str,
  limit: int,
  offset: int = 0,
  instrument: str | None = None,
  timeframe: str | None = None,
  start_date: date | None = None,
  end_date: date | None = None,
) -> tuple[list[dict[str, Any]], bool]:
  dataset = await _visible_signal_dataset(user_id, signal_dataset_id)
  if dataset is None:
    raise ValueError("信号数据集不存在或无权访问")
  clauses = ["signal_dataset_id = %s"]
  parameters: list[Any] = [signal_dataset_id]
  if instrument:
    clauses.append("instrument = %s")
    parameters.append(instrument)
  if timeframe:
    clauses.append("timeframe = %s")
    parameters.append(timeframe)
  if start_date:
    clauses.append("effective_at >= %s::date")
    parameters.append(start_date)
  if end_date:
    clauses.append("effective_at < (%s::date + INTERVAL '1 day')")
    parameters.append(end_date)
  query = f"""SELECT * FROM model.research_signal_record WHERE {' AND '.join(clauses)}
    ORDER BY instrument, effective_at, sequence, signal_id LIMIT %s OFFSET %s"""
  rows = await _fetch_all(query, tuple([*parameters, limit + 1, offset]))
  return rows[:limit], len(rows) > limit


async def upsert_backtest_link(payload: dict[str, Any]) -> dict[str, Any]:
  """幂等接收回测结果，不允许同一来源任务更换冻结信号身份。"""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        "SELECT version FROM model.research_signal_dataset WHERE signal_dataset_id = %s",
        (payload["signal_dataset_id"],),
      )
      dataset = await cur.fetchone()
      if dataset is None or int(dataset["version"]) != payload["signal_dataset_version"]:
        raise ValueError("研究信号数据集或版本不存在")
      await cur.execute(
        """INSERT INTO model.research_backtest_link
          (backtest_instance_id, backtest_run_id, signal_dataset_id,
           signal_dataset_version, snapshot_hash, status, performance_summary)
          VALUES (%s, %s, %s, %s, %s, %s, %s)
          ON CONFLICT (backtest_instance_id, backtest_run_id) DO UPDATE SET
            status = EXCLUDED.status,
            performance_summary = EXCLUDED.performance_summary,
            updated_at = now()
          WHERE model.research_backtest_link.signal_dataset_id = EXCLUDED.signal_dataset_id
            AND model.research_backtest_link.signal_dataset_version = EXCLUDED.signal_dataset_version
            AND model.research_backtest_link.snapshot_hash = EXCLUDED.snapshot_hash
          RETURNING *""",
        (
          payload["backtest_instance_id"], payload["backtest_run_id"],
          payload["signal_dataset_id"], payload["signal_dataset_version"],
          payload["snapshot_hash"], payload["status"], Json(payload["performance_summary"]),
        ),
      )
      row = await cur.fetchone()
      if row is None:
        raise ValueError("同一来源的回测任务不能更换信号版本或快照")
      return dict(row)


async def list_backtest_links(user_id: str, limit: int = 100) -> list[dict[str, Any]]:
  query = """SELECT link.*, dataset.display_name AS signal_dataset_name
    FROM model.research_backtest_link AS link
    JOIN model.research_signal_dataset AS dataset
      ON dataset.signal_dataset_id = link.signal_dataset_id
    WHERE dataset.owner_user_id = %s
      OR (dataset.team_id = 'default' AND dataset.visibility = 'team' AND dataset.status = 'published')
    ORDER BY link.updated_at DESC LIMIT %s"""
  return await _fetch_all(query, (user_id, limit))


async def _next_version(cursor: Any, table: str, key: str, user_id: str, value: str) -> int:
  await cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{table}:{user_id}:{value}",))
  await cursor.execute(f"SELECT COALESCE(MAX(version), 0) + 1 AS version FROM model.{table} WHERE owner_user_id = %s AND {key} = %s", (user_id, value))
  return int((await cursor.fetchone())["version"])


async def _publish_owned_asset(table: str, id_column: str, user_id: str, asset_id: str) -> dict[str, Any] | None:
  query = f"""UPDATE model.{table} SET status = 'published', published_at = now()
    WHERE {id_column} = %s AND owner_user_id = %s AND status IN ('draft', 'validated') RETURNING *"""
  return await _fetch_one(query, (asset_id, user_id))


async def _owned_asset(table: str, id_column: str, user_id: str, asset_id: str) -> dict[str, Any] | None:
  return await _fetch_one(f"SELECT * FROM model.{table} WHERE {id_column} = %s AND owner_user_id = %s", (asset_id, user_id))


async def _visible_label_schema(user_id: str, label_schema_id: str) -> dict[str, Any] | None:
  return await _visible_asset("research_label_schema", "label_schema_id", user_id, label_schema_id)


async def _visible_model(user_id: str, model_version_id: str) -> dict[str, Any] | None:
  return await _visible_asset("research_model_version", "model_version_id", user_id, model_version_id)


async def _visible_prediction_dataset(user_id: str, prediction_dataset_id: str) -> dict[str, Any] | None:
  query = """SELECT * FROM model.research_prediction_dataset WHERE prediction_dataset_id = %s AND
    (owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status IN ('generated', 'evaluated')))"""
  return await _fetch_one(query, (prediction_dataset_id, user_id))


async def _visible_action_policy(user_id: str, action_policy_id: str) -> dict[str, Any] | None:
  return await _visible_asset("research_action_policy", "action_policy_id", user_id, action_policy_id)


async def _visible_signal_dataset(user_id: str, signal_dataset_id: str) -> dict[str, Any] | None:
  return await _visible_asset("research_signal_dataset", "signal_dataset_id", user_id, signal_dataset_id)


async def _visible_asset(table: str, id_column: str, user_id: str, asset_id: str) -> dict[str, Any] | None:
  query = f"""SELECT * FROM model.{table} WHERE {id_column} = %s AND
    (owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'published'))"""
  return await _fetch_one(query, (asset_id, user_id))


async def _fetch_one(query: str, parameters: tuple[Any, ...]) -> dict[str, Any] | None:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, parameters)
      row = await cur.fetchone()
  return dict(row) if row else None


async def _fetch_all(query: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, parameters)
      return [dict(row) for row in await cur.fetchall()]


def _validate_mapping(labels: list[dict[str, Any]], mappings: dict[str, str]) -> None:
  label_ids = {str(item["label_id"]) for item in labels}
  if set(mappings) != label_ids:
    raise ValueError("动作策略必须且只能覆盖标签池中的全部标签")


def _validate_prediction_labels(records: list[dict[str, Any]], label_ids: set[str]) -> None:
  invalid = {str(item["predicted_label_id"]) for item in records if item.get("predicted_label_id") and item["predicted_label_id"] not in label_ids}
  if invalid:
    raise ValueError(f"预测记录包含未知标签：{', '.join(sorted(invalid))}")


def _validate_actual_labels(records: list[dict[str, Any]], label_ids: set[str]) -> None:
  invalid = {str(record["actual_label_id"]) for record in records if record["actual_label_id"] not in label_ids}
  if invalid:
    raise ValueError(f"真值标签包含未知标签：{', '.join(sorted(invalid))}")


async def _fetch_predicted_records(cursor: Any, dataset_id: str, records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
  signal_ids = [record["signal_id"] for record in records]
  await cursor.execute(
    """SELECT signal_id, predicted_label_id, quality_status FROM model.research_prediction_record
      WHERE prediction_dataset_id = %s AND signal_id = ANY(%s::uuid[])""",
    (dataset_id, signal_ids),
  )
  found = {str(row["signal_id"]): dict(row) for row in await cursor.fetchall()}
  if len(found) != len(signal_ids):
    raise ValueError("真值标签包含不属于该预测数据集的记录")
  invalid = [signal_id for signal_id, row in found.items() if row["quality_status"] != "predicted"]
  if invalid:
    raise ValueError("仅已预测记录可以参与模型评价")
  return found


def _evaluation_rows(
  dataset_id: str,
  records: list[dict[str, Any]],
  predictions: dict[str, dict[str, Any]],
) -> list[tuple[Any, ...]]:
  return [
    (
      dataset_id,
      record["signal_id"],
      record["actual_label_id"],
      predictions[str(record["signal_id"])]["predicted_label_id"] == record["actual_label_id"],
    )
    for record in records
  ]


def _prediction_row(dataset_id: str, record: dict[str, Any]) -> tuple[Any, ...]:
  return (
    dataset_id, record["signal_id"], record["instrument"], record["signal_time"], record["available_at"],
    record["effective_at"], record.get("feature_cutoff"), record.get("prediction_time"), record.get("execution_time"),
    record["sequence"], record.get("predicted_label_id"), record.get("feature_input_hash"), record["quality_status"],
    Json(record.get("diagnostic") or {}),
  )


def _factor_value_row(dataset_id: str, value: dict[str, Any]) -> tuple[Any, ...]:
  return (
    dataset_id, value["instrument"], value["factor_time"], value["available_at"],
    value["factor_value"], value["quality_status"],
  )


async def _insert_signal_dataset(cursor: Any, user_id: str, payload: dict[str, Any], version: int) -> dict[str, Any]:
  await cursor.execute(
    """INSERT INTO model.research_signal_dataset
      (owner_user_id, visibility, dataset_key, version, display_name, prediction_dataset_id, action_policy_id, status)
      VALUES (%s, %s, %s, %s, %s, %s, %s, 'draft') RETURNING *""",
    (user_id, payload["visibility"], payload["dataset_key"], version, payload["display_name"], payload["prediction_dataset_id"], payload["action_policy_id"]),
  )
  return dict(await cursor.fetchone())


async def _insert_signal_records(cursor: Any, signal_dataset: dict[str, Any], dataset: dict[str, Any], policy: dict[str, Any]) -> int:
  query = """INSERT INTO model.research_signal_record
    (signal_dataset_id, signal_id, instrument, timeframe, signal_time, available_at, effective_at, sequence,
     predicted_label_id, action, model_version_id, source_hash, diagnostic)
    SELECT %s, record.signal_id, record.instrument, dataset.timeframe, record.signal_time, record.available_at,
      record.effective_at, record.sequence, record.predicted_label_id, policy.mappings ->> record.predicted_label_id,
      dataset.model_version_id, model.source_hash, record.diagnostic
    FROM model.research_prediction_record AS record
    JOIN model.research_prediction_dataset AS dataset ON dataset.prediction_dataset_id = record.prediction_dataset_id
    JOIN model.research_model_version AS model ON model.model_version_id = dataset.model_version_id
    CROSS JOIN (SELECT %s::jsonb AS mappings) AS policy
    WHERE record.prediction_dataset_id = %s AND record.quality_status = 'predicted'
  """
  await cursor.execute(query, (signal_dataset["signal_dataset_id"], Json(policy["mappings"]), dataset["prediction_dataset_id"]))
  return cursor.rowcount


def _signal_manifest(signal_dataset: dict[str, Any], dataset: dict[str, Any], policy: dict[str, Any], record_count: int) -> dict[str, object]:
  return {
    "datasetId": str(signal_dataset["signal_dataset_id"]),
    "version": signal_dataset["version"],
    "status": "published",
    "predictionDatasetVersion": str(dataset["prediction_dataset_id"]),
    "factorValueDatasetId": (
      str(dataset["factor_value_dataset_id"]) if dataset.get("factor_value_dataset_id") else None
    ),
    "actionPolicyVersion": str(policy["action_policy_id"]),
    "labelSchemaVersion": str(dataset["label_schema_id"]),
    "timeframe": dataset["timeframe"],
    "signalTimestampPrecision": "microsecond",
    "rowCount": record_count,
  }


_INSERT_PREDICTION_SQL = """INSERT INTO model.research_prediction_record
  (prediction_dataset_id, signal_id, instrument, signal_time, available_at, effective_at, feature_cutoff,
   prediction_time, execution_time, sequence, predicted_label_id, feature_input_hash, quality_status, diagnostic)
  VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""

_UPSERT_EVALUATION_SQL = """INSERT INTO model.research_prediction_evaluation
  (prediction_dataset_id, signal_id, actual_label_id, status, is_correct, evaluated_at)
  VALUES (%s, %s, %s, 'settled', %s, now())
  ON CONFLICT (prediction_dataset_id, signal_id) DO UPDATE SET
    actual_label_id = EXCLUDED.actual_label_id,
    status = EXCLUDED.status,
    is_correct = EXCLUDED.is_correct,
    unresolved_reason = NULL,
    evaluated_at = EXCLUDED.evaluated_at"""

_PREDICTION_EVALUATION_SQL = """SELECT record.signal_id, record.instrument, record.signal_time,
    record.available_at, record.effective_at, record.predicted_label_id, record.quality_status,
    evaluation.actual_label_id, evaluation.is_correct, evaluation.unresolved_reason,
    CASE
      WHEN evaluation.status IS NOT NULL THEN evaluation.status
      WHEN record.quality_status = 'predicted' THEN 'pending'
      ELSE 'unresolved'
    END AS evaluation_status
  FROM model.research_prediction_record AS record
  LEFT JOIN model.research_prediction_evaluation AS evaluation
    ON record.prediction_dataset_id = evaluation.prediction_dataset_id
    AND record.signal_id = evaluation.signal_id
  WHERE record.prediction_dataset_id = %s
  ORDER BY record.signal_time, record.sequence, record.signal_id"""

_INSERT_FACTOR_VALUE_SQL = """INSERT INTO model.research_factor_value_record
  (factor_value_dataset_id, instrument, factor_time, available_at, factor_value, quality_status)
  VALUES (%s, %s, %s, %s, %s, %s)"""
