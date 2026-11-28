"""Persistence adapter for factor import batches and immutable versions."""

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


async def persist_import_batch(
  user_id: str,
  filename: str,
  archive_hash: str,
  items: list[Any],
) -> dict[str, Any]:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      existing = await _find_batch(cur, user_id, archive_hash)
      if existing is not None:
        return await _batch_with_items(cur, existing)
      await cur.execute(
        """INSERT INTO model.research_factor_import_batch
          (owner_user_id, filename, archive_hash, status, item_count)
          VALUES (%s, %s, %s, 'processing', %s) RETURNING *""",
        (user_id, filename, archive_hash, len(items)),
      )
      batch = dict(await cur.fetchone())
      counts = {"imported": 0, "duplicate": 0, "failed": 0}
      for item in items:
        result = await _persist_item(cur, user_id, str(batch["import_batch_id"]), item)
        if result["status"] == "imported":
          counts["imported"] += 1
        elif result["status"] == "duplicate":
          counts["duplicate"] += 1
        else:
          counts["failed"] += 1
      status = _batch_status(counts)
      await cur.execute(
        """UPDATE model.research_factor_import_batch
          SET status = %s, imported_count = %s, duplicate_count = %s, failed_count = %s,
              completed_at = now()
          WHERE import_batch_id = %s RETURNING *""",
        (status, counts["imported"], counts["duplicate"], counts["failed"], batch["import_batch_id"]),
      )
      completed = dict(await cur.fetchone())
      return await _batch_with_items(cur, completed)


async def list_import_batches(user_id: str, limit: int) -> list[dict[str, Any]]:
  query = """SELECT * FROM model.research_factor_import_batch
    WHERE owner_user_id = %s ORDER BY created_at DESC LIMIT %s"""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (user_id, limit))
      batches = [dict(row) for row in await cur.fetchall()]
      return [await _batch_with_items(cur, batch) for batch in batches]


async def get_import_batch(user_id: str, import_batch_id: str) -> dict[str, Any] | None:
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(
        """SELECT * FROM model.research_factor_import_batch
          WHERE import_batch_id = %s AND owner_user_id = %s""",
        (import_batch_id, user_id),
      )
      batch = await cur.fetchone()
      return None if batch is None else await _batch_with_items(cur, dict(batch))


async def get_factor_definition(user_id: str, factor_definition_id: str) -> dict[str, Any] | None:
  query = """SELECT * FROM model.research_factor_definition
    WHERE factor_definition_id = %s AND
      (owner_user_id = %s OR (team_id = 'default' AND visibility = 'team' AND status = 'published'))"""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (factor_definition_id, user_id))
      row = await cur.fetchone()
      return None if row is None else dict(row)


async def archive_factor_definition(user_id: str, factor_definition_id: str) -> dict[str, Any] | None:
  query = """UPDATE model.research_factor_definition
    SET status = 'archived', archived_at = now()
    WHERE factor_definition_id = %s AND owner_user_id = %s AND status IN ('draft', 'published')
    RETURNING *"""
  async with await AsyncConnection.connect(**_connect_kwargs()) as conn:
    async with conn.cursor(row_factory=dict_row) as cur:
      await cur.execute(query, (factor_definition_id, user_id))
      row = await cur.fetchone()
      return None if row is None else dict(row)


async def _find_batch(cur: Any, user_id: str, archive_hash: str) -> dict[str, Any] | None:
  await cur.execute(
    """SELECT * FROM model.research_factor_import_batch
      WHERE owner_user_id = %s AND archive_hash = %s""",
    (user_id, archive_hash),
  )
  row = await cur.fetchone()
  return None if row is None else dict(row)


async def _batch_with_items(cur: Any, batch: dict[str, Any]) -> dict[str, Any]:
  await cur.execute(
    """SELECT * FROM model.research_factor_import_item
      WHERE import_batch_id = %s ORDER BY item_index""",
    (batch["import_batch_id"],),
  )
  return {**batch, "items": [dict(row) for row in await cur.fetchall()]}


async def _persist_item(cur: Any, user_id: str, import_batch_id: str, item: Any) -> dict[str, Any]:
  if item.request is None:
    status = "conflict" if item.error_code == "duplicate_key" else "failed"
    return await _insert_import_item(cur, import_batch_id, item, status, None, None)
  request = item.request
  source_hash = item.source_hash
  await cur.execute(
    """SELECT factor_definition_id FROM model.research_factor_definition
      WHERE owner_user_id = %s AND factor_key = %s AND source_hash = %s
      ORDER BY version DESC LIMIT 1""",
    (user_id, request.factor_key, source_hash),
  )
  duplicate = await cur.fetchone()
  if duplicate is not None:
    return await _insert_import_item(
      cur, import_batch_id, item, "duplicate", duplicate["factor_definition_id"], source_hash,
    )
  await cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{user_id}:{request.factor_key}",))
  await cur.execute(
    """SELECT COALESCE(MAX(version), 0) + 1 AS version
      FROM model.research_factor_definition
      WHERE owner_user_id = %s AND factor_key = %s""",
    (user_id, request.factor_key),
  )
  version = int((await cur.fetchone())["version"])
  await cur.execute(
    """INSERT INTO model.research_factor_definition
      (owner_user_id, visibility, factor_key, version, display_name, timeframe, formula,
       formula_hash, required_window, status, validation_report, source_type, source_code,
       source_hash, description, tags, entrypoint, input_contract, parameter_schema,
       output_contract, runtime_id, import_batch_id)
      VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s, %s, %s,
        %s, %s, %s, %s, %s, %s, %s, %s)
      RETURNING factor_definition_id""",
    (
      user_id, request.visibility, request.factor_key, version, request.display_name,
      request.timeframe, request.source_code if request.source_type == "formula" else None,
      source_hash, request.required_window, Json(item.validation_report or {}), request.source_type,
      request.source_code, source_hash, request.description, Json(request.tags), request.entrypoint,
      Json(request.input_contract), Json(request.parameter_schema), Json(request.output_contract),
      request.runtime_id, import_batch_id,
    ),
  )
  factor_definition_id = (await cur.fetchone())["factor_definition_id"]
  return await _insert_import_item(
    cur, import_batch_id, item, "imported", factor_definition_id, source_hash,
  )


async def _insert_import_item(
  cur: Any,
  import_batch_id: str,
  item: Any,
  status: str,
  factor_definition_id: Any,
  source_hash: str | None,
) -> dict[str, Any]:
  await cur.execute(
    """INSERT INTO model.research_factor_import_item
      (import_batch_id, item_index, factor_key, display_name, source_type, source_path,
       source_hash, status, factor_definition_id, error_code, error_message)
      VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
    (
      import_batch_id, item.item_index, item.factor_key, item.display_name, item.source_type,
      item.source_path, source_hash, status, factor_definition_id, item.error_code,
      item.error_message,
    ),
  )
  return dict(await cur.fetchone())


def _batch_status(counts: dict[str, int]) -> str:
  if counts["failed"] == 0:
    return "completed"
  if counts["imported"] + counts["duplicate"] > 0:
    return "partial_failed"
  return "failed"
