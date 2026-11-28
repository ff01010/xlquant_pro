"""InsightService — schedule-based A-share market insights via Flash Agent."""

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from src.config.env import (
    ASHARE_DB_ENABLED,
    ASHARE_DB_HOST,
    ASHARE_DB_NAME,
    ASHARE_DB_PASSWORD,
    ASHARE_DB_PORT,
    ASHARE_DB_USER,
)
from src.config.settings import get_config
from src.server.database import market_insight as insight_db

logger = logging.getLogger(__name__)

CN_TZ = ZoneInfo("Asia/Shanghai")
# 保留旧导入名，避免调用方在时区迁移期间中断。
ET = CN_TZ

# Staleness windows: skip a job if a matching insight already exists within this window
STALENESS_WINDOWS = {
    "pre_market": timedelta(hours=4),
    "market_update": timedelta(minutes=30),
    "post_market": timedelta(hours=4),
}


async def _is_ashare_open_day(target: datetime) -> bool:
    """Use the local exchange calendar so holidays never emit scheduled briefs."""
    if not ASHARE_DB_ENABLED:
        return target.weekday() < 5
    kwargs = {
        'host': ASHARE_DB_HOST,
        'port': ASHARE_DB_PORT,
        'dbname': ASHARE_DB_NAME,
        'user': ASHARE_DB_USER,
        'password': ASHARE_DB_PASSWORD,
        'connect_timeout': 10,
        'options': '-c default_transaction_read_only=on',
        'row_factory': dict_row,
    }
    try:
        async with await AsyncConnection.connect(**kwargs) as connection:
            async with connection.cursor() as cursor:
                await cursor.execute(
                    'SELECT is_open FROM market.dim_trade_calendar WHERE trade_date = %s',
                    (target.astimezone(CN_TZ).date(),),
                )
                row = await cursor.fetchone()
        return bool(row and row['is_open'])
    except Exception as exc:
        logger.warning("读取 A 股交易日历失败，降级按工作日判断：%s", exc)
        return target.weekday() < 5

# Max symbols to include in personalized prompt context
DEFAULT_MAX_SYMBOLS = 20
DEFAULT_GENERATION_TIMEOUT = 600
DEFAULT_DEDUP_WINDOW_MINUTES = 5


_TAIL = (
    "仅保留真正重要的资讯。报告事实，不给出预测或投资建议；聚焦中国资本市场。"
)

_JSON_GUIDELINES = """
你必须只返回合法 JSON 对象（不要 Markdown、解释或前言）。
JSON 必须且只能包含以下字段：
{
  "headline": "概括主导市场主题的简短标题（不超过 120 字）",
  "summary": "最重要进展的 2–3 句概述",
  "news_items": [
    {"title": "简短事实标题", "body": "2–4 句事实摘要", "url": "来源原始链接或 null"}
  ],
  "topics": [
    {"text": "主题名称（1–2 个词）", "trend": "up|down|neutral"}
  ]
}
包含 4–8 条 news_items 和 3–5 个 topics。只返回 JSON 对象。
"""


def _build_instruction(insight_type: str, now_cn: datetime) -> str:
    """Build a source-first A-share research instruction for one market phase."""
    phase = {
        'pre_market': '盘前简报：聚焦隔夜海外传导、政策监管、重要公告与开盘关注方向。',
        'market_update': '盘中洞察：聚焦指数与成交变化、强弱行业、异动个股及突发官方消息。',
        'post_market': '盘后复盘：总结市场主线、公告和监管催化、风险事项与次日关注点。',
    }[insight_type]
    return (
        f'当前北京时间：{now_cn:%Y-%m-%d %H:%M}\n\n{phase}\n'
        '先检索巨潮资讯、证监会、上交所和深交所的官方内容，再使用 A 股行情工具核验市场事实。'
        '仅覆盖中国金融市场及对 A 股有明确传导关系的海外事件；事实与研判必须分开，并为每条重点资讯保留原始链接。'
        f'{_TAIL}'
    )


def _build_personalized_instruction(
    symbols_context: str, now_et: datetime
) -> str:
    """Build a personalized insight prompt with watchlist/portfolio context."""
    time_str = now_et.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M 北京时间")
    return (
        f"Current time: {time_str}\n\n"
        f"生成面向用户持仓与自选股的 A 股市场简报。优先核验官方公告、监管资讯和行情，"
        f"再覆盖与这些标的直接相关的政策、行业及重大事件：\n\n{symbols_context}\n\n"
        f"每条相关内容都应给出短标题、事实摘要和原始链接，并明确区分事实与研判。{_TAIL}"
    )


def _extract_json_string(text: str) -> str | None:
    """Extract a JSON object string from text that may contain reasoning.

    Tries in order:
    1. Entire text as JSON (clean model output)
    2. ```json ... ``` fenced block (model wraps JSON in markdown)
    3. Outermost { ... } pair (JSON embedded in reasoning text)
    """
    stripped = text.strip()

    # 1. Entire text is JSON
    if stripped.startswith("{"):
        return stripped

    # 2. Fenced JSON block (search anywhere, not just whole-string)
    fence_match = re.search(r"```(?:json)?\s*\n?(.*?)\s*\n?```", stripped, re.DOTALL)
    if fence_match:
        block = fence_match.group(1).strip()
        start = block.find("{")
        end = block.rfind("}")
        if start != -1 and end > start:
            return block[start : end + 1]

    # 3. Outermost braces
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        return stripped[start : end + 1]

    return None


def _extract_structured_output(raw_text: str) -> dict:
    """Extract structured insight output from agent response text.

    The agent is prompted to include JSON in its response. This function
    finds and parses that JSON, validating against InsightOutputSchema.
    """
    from src.llms.content_utils import extract_json_from_content
    from src.server.models.market_insight import InsightOutputSchema

    # Strip reasoning/thinking content blocks (for structured content)
    cleaned = extract_json_from_content(raw_text)
    if not isinstance(cleaned, str) or not cleaned.strip():
        raise ValueError("No text content after stripping reasoning blocks")

    # Find and parse JSON from the text
    json_str = _extract_json_string(cleaned)
    if json_str:
        try:
            data = json.loads(json_str)
            result = InsightOutputSchema(**data)
            return result.model_dump()
        except (json.JSONDecodeError, Exception):
            pass

    raise ValueError(
        "Direct JSON parsing failed — caller should invoke LLM fallback"
    )


def _sources_from_items(items: list[dict]) -> list[dict[str, str]]:
    """Project cited item URLs into the detail view's deduplicated source list."""
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        url = str(item.get('url') or '').strip()
        if url and url not in seen:
            seen.add(url)
            sources.append({'url': url, 'title': str(item.get('title') or '')})
    return sources


async def _llm_extract_fallback(raw_text: str, user_id: str | None) -> dict:
    """Extract structured insight data via the canonical one-shot LLM wrapper.

    Routes through ``LLMService.complete`` so BYOK / OAuth credentials are
    respected (or the platform default is used when ``user_id`` is None).
    ``user_id`` is required so callers must be explicit about the platform path.
    """
    from src.server.models.market_insight import InsightOutputSchema
    from src.server.services.llm_service import LLMService
    from src.server.app import setup

    svc = LLMService(agent_config=setup.agent_config, logger=logger)
    result = await svc.complete(
        user_id=user_id,
        system_prompt=(
            "You are a structured data extractor. Extract the market insight data "
            "from the provided text into the required JSON schema. "
            "Include all news items and topics mentioned."
        ),
        user_prompt=raw_text,
        response_schema=InsightOutputSchema,
        mode="flash",
    )
    return result.model_dump() if hasattr(result, "model_dump") else dict(result)


async def _run_flash_agent(prompt: str, user_id: str | None = None) -> str:
    """Run the flash agent graph and return raw text output.

    When *user_id* is provided the LLM is resolved through the normal
    OAuth / BYOK chain so self-hosted deployments without a system API
    key can still generate insights using the user's own credentials.

    Returns:
        Raw text content from the agent's last AI message.
    """
    from langchain_core.messages import HumanMessage

    from src.ptc_agent.agent.flash.graph import build_flash_graph
    from src.server.app import setup

    agent_config = setup.agent_config
    if not agent_config:
        raise RuntimeError("Agent config not initialized")

    config = agent_config
    if user_id:
        try:
            from src.server.handlers.chat.llm_config import resolve_llm_config

            config = await resolve_llm_config(config, user_id, request_model=None, is_byok=True, mode="flash")
        except Exception as exc:
            logger.warning(f"[MARKET_INSIGHT] Could not resolve user LLM, falling back to system: {exc}")

    if config.llm is None:
        raise ValueError("No LLM configured — set a model in agent_config.yaml or select one in Settings")

    graph = build_flash_graph(config=config, tool_profile='ashare_market_insight')
    input_state = {"messages": [HumanMessage(content=prompt)]}
    result = await graph.ainvoke(input_state)

    # Extract text from the last AI message
    messages = result.get("messages", [])
    for msg in reversed(messages):
        if hasattr(msg, "type") and msg.type == "ai" and msg.content:
            content = msg.content
            if isinstance(content, list):
                text_parts = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text_parts.append(block["text"])
                    elif isinstance(block, str):
                        text_parts.append(block)
                return "\n".join(text_parts)
            return str(content)

    raise ValueError("Flash agent returned no AI message")


class InsightService:
    """Singleton background service that generates market insights on a schedule."""

    _instance: Optional["InsightService"] = None

    @classmethod
    def get_instance(cls) -> "InsightService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._task: Optional[asyncio.Task] = None
        self._shutdown_event = asyncio.Event()
        # Defaults (overridden by config in start())
        self._enabled = True
        self._tz = CN_TZ
        self._generation_timeout = DEFAULT_GENERATION_TIMEOUT
        self._max_symbols = DEFAULT_MAX_SYMBOLS
        self._dedup_window_minutes = DEFAULT_DEDUP_WINDOW_MINUTES
        # Schedule times (overridden by config)
        self._pre_market = datetime.strptime("08:45", "%H:%M").time()
        self._post_market = datetime.strptime("15:30", "%H:%M").time()
        self._update_start = datetime.strptime("10:30", "%H:%M").time()
        self._update_end = datetime.strptime("14:00", "%H:%M").time()
        self._update_interval_min = 210

    async def start(self) -> None:
        """Load config and start the schedule loop."""
        config = get_config("market_insight") or {}
        self._enabled = config.get("enabled", True)
        self._generation_timeout = config.get(
            "generation_timeout", DEFAULT_GENERATION_TIMEOUT
        )
        self._max_symbols = config.get("max_symbols_context", DEFAULT_MAX_SYMBOLS)
        self._dedup_window_minutes = config.get(
            "dedup_window_minutes", DEFAULT_DEDUP_WINDOW_MINUTES
        )

        tz_name = config.get("timezone", "Asia/Shanghai")
        self._tz = ZoneInfo(tz_name)

        schedule = config.get("schedule", {})
        if schedule:
            self._pre_market = datetime.strptime(
                schedule.get("pre_market", "08:45"), "%H:%M"
            ).time()
            self._post_market = datetime.strptime(
                schedule.get("post_market", "15:30"), "%H:%M"
            ).time()
            self._update_start = datetime.strptime(
                schedule.get("market_update_start", "10:30"), "%H:%M"
            ).time()
            self._update_end = datetime.strptime(
                schedule.get("market_update_end", "14:00"), "%H:%M"
            ).time()
            self._update_interval_min = schedule.get(
                "market_update_interval", 210
            )

        if not self._enabled:
            logger.info("[MARKET_INSIGHT] Disabled by config")
            return

        # Check that agent config is available (replaces TAVILY_API_KEY check)
        from src.server.app import setup

        if not setup.agent_config:
            logger.warning(
                "[MARKET_INSIGHT] Agent config not initialized — service disabled"
            )
            return

        self._shutdown_event.clear()

        self._task = asyncio.create_task(
            self._schedule_loop(), name="market_insight_loop"
        )

        now_et = datetime.now(self._tz)
        next_job = self._next_job(now_et)
        if next_job:
            run_at, job_type = next_job
            logger.info(
                f"[MARKET_INSIGHT] Service started (flash agent), "
                f"next job: {job_type} at {run_at.strftime('%H:%M')} ET"
            )
        else:
            logger.info(
                "[MARKET_INSIGHT] Service started (flash agent), "
                "no more jobs today"
            )

    async def shutdown(self) -> None:
        """Gracefully stop the schedule loop."""
        logger.info("[MARKET_INSIGHT] Shutting down...")
        self._shutdown_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("[MARKET_INSIGHT] Shutdown complete")

    # ------------------------------------------------------------------
    # Per-user on-demand generation
    # ------------------------------------------------------------------

    async def generate_for_user(self, user_id: str) -> dict:
        """Request personalized insight generation for a user.

        Returns the DB row immediately (status='generating').
        The actual agent work runs in a background task.
        """
        # Dedup: check for recently completed personalized insight
        recent = await insight_db.get_user_recent_completed_insight(
            user_id, within_minutes=self._dedup_window_minutes
        )
        if recent:
            logger.info(
                f"[MARKET_INSIGHT] Returning recent insight for user {user_id}: "
                f"{recent['market_insight_id']}"
            )
            return recent

        # Fetch context
        symbols_context = await self._build_user_context(user_id)
        now_et = datetime.now(self._tz)

        if symbols_context:
            prompt = _build_personalized_instruction(symbols_context, now_et)
        else:
            # Empty watchlist/portfolio — fall back to generic brief
            prompt = _build_instruction("market_update", now_et)

        # Atomic idempotency: try to insert, handle conflict from partial unique index
        row = await insight_db.create_market_insight_if_not_generating(
            model="flash",
            type="personalized",
            user_id=user_id,
            metadata={"schema_version": 3, "has_context": bool(symbols_context)},
        )
        if row is None:
            # Another request already created a generating row
            existing = await insight_db.get_user_generating_insight(user_id)
            if existing:
                raise InsightAlreadyGeneratingError(existing)
            # Edge case: generating row completed between our conflict and here.
            # Check for the just-completed insight instead of returning None.
            recent = await insight_db.get_user_recent_completed_insight(
                user_id, within_minutes=1
            )
            if recent:
                return recent
            # Truly unknown state — ask caller to retry
            raise InsightAlreadyGeneratingError({"retry": True})

        insight_id = row["market_insight_id"]

        # Fire background task and return immediately
        asyncio.create_task(
            self._run_personalized_generation(user_id, insight_id, prompt),
            name=f"insight_gen_{insight_id}",
        )

        logger.info(
            f"[MARKET_INSIGHT] Started personalized generation for user {user_id}: "
            f"id={insight_id}"
        )
        return row

    async def _run_personalized_generation(
        self, user_id: str, insight_id: str, prompt: str
    ) -> None:
        """Background task: run flash agent and persist result."""
        start_time = time.monotonic()
        try:
            raw_text = await asyncio.wait_for(
                _run_flash_agent(prompt + "\n\n" + _JSON_GUIDELINES, user_id=user_id),
                timeout=self._generation_timeout,
            )
            parsed = await self._extract_with_fallback(raw_text, user_id=user_id)
            elapsed_ms = int((time.monotonic() - start_time) * 1000)

            await insight_db.complete_market_insight(
                market_insight_id=insight_id,
                headline=parsed["headline"],
                summary=parsed["summary"],
                content=parsed["news_items"],
                topics=parsed["topics"],
                sources=_sources_from_items(parsed['news_items']),
                generation_time_ms=elapsed_ms,
            )

            logger.info(
                f"[MARKET_INSIGHT] Personalized insight completed for user {user_id}: "
                f"id={insight_id}, time={elapsed_ms}ms"
            )

        except (asyncio.TimeoutError, asyncio.CancelledError):
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(
                f"[MARKET_INSIGHT] Personalized insight timed out for {user_id}: "
                f"id={insight_id}, time={elapsed_ms}ms"
            )
            try:
                await asyncio.shield(
                    insight_db.fail_market_insight(insight_id, f"Timeout after {elapsed_ms}ms")
                )
            except Exception:
                logger.warning(f"[MARKET_INSIGHT] Failed to mark {insight_id} as failed")
        except Exception as e:
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(
                f"[MARKET_INSIGHT] Personalized insight failed for {user_id}: "
                f"id={insight_id}, error={e}",
                exc_info=True,
            )
            try:
                await asyncio.shield(
                    insight_db.fail_market_insight(insight_id, str(e))
                )
            except Exception:
                logger.warning(f"[MARKET_INSIGHT] Failed to mark {insight_id} as failed")

    async def _build_user_context(self, user_id: str) -> str:
        """Build symbols context from user's watchlists and portfolio, capped."""
        from src.server.database.portfolio import get_user_portfolio
        from src.server.database.watchlist import (
            get_user_watchlists,
            get_watchlist_items,
        )

        seen_symbols: set[str] = set()
        lines: list[str] = []

        # Watchlist items (concurrent fetch to avoid N+1)
        try:
            watchlists = await get_user_watchlists(user_id)
            items_lists = await asyncio.gather(*[
                get_watchlist_items(wl["watchlist_id"], user_id) for wl in watchlists
            ])
            for items in items_lists:
                for item in items:
                    sym = item.get("symbol", "").upper()
                    if sym and sym not in seen_symbols and len(seen_symbols) < self._max_symbols:
                        seen_symbols.add(sym)
                        name = item.get("name", "")
                        itype = item.get("instrument_type", "")
                        lines.append(f"- {sym} ({name}) [{itype}] [watchlist]")
        except Exception as e:
            logger.warning(f"[MARKET_INSIGHT] Failed to fetch watchlists for {user_id}: {e}")

        # Portfolio holdings
        try:
            holdings = await get_user_portfolio(user_id)
            for h in holdings:
                sym = h.get("symbol", "").upper()
                if sym and sym not in seen_symbols and len(seen_symbols) < self._max_symbols:
                    seen_symbols.add(sym)
                    name = h.get("name", "")
                    qty = h.get("quantity", "")
                    avg_cost = h.get("average_cost", "")
                    lines.append(
                        f"- {sym} ({name}) [portfolio: {qty} shares @ ${avg_cost}]"
                    )
                elif sym in seen_symbols:
                    # Symbol already from watchlist — add portfolio info
                    qty = h.get("quantity", "")
                    avg_cost = h.get("average_cost", "")
                    lines.append(
                        f"  ^ also in portfolio: {qty} shares @ ${avg_cost}"
                    )
        except Exception as e:
            logger.warning(f"[MARKET_INSIGHT] Failed to fetch portfolio for {user_id}: {e}")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Schedule computation
    # ------------------------------------------------------------------

    def _todays_schedule(self, now_et: datetime) -> list[tuple[datetime, str]]:
        """Compute all scheduled jobs for today (full day), sorted by time."""
        date = now_et.date()
        is_weekday = date.weekday() < 5  # Mon=0 .. Fri=4
        jobs: list[tuple[datetime, str]] = []

        # pre_market — every day
        jobs.append((
            datetime.combine(date, self._pre_market, tzinfo=self._tz),
            "pre_market",
        ))

        # market_update — weekdays only
        if is_weekday:
            t = datetime.combine(date, self._update_start, tzinfo=self._tz)
            end = datetime.combine(date, self._update_end, tzinfo=self._tz)
            while t <= end:
                jobs.append((t, "market_update"))
                t += timedelta(minutes=self._update_interval_min)

        # post_market — every day
        jobs.append((
            datetime.combine(date, self._post_market, tzinfo=self._tz),
            "post_market",
        ))

        jobs.sort(key=lambda x: x[0])
        return jobs

    def _remaining_jobs(
        self, now_et: datetime
    ) -> list[tuple[datetime, str]]:
        """Return today's jobs that are still in the future (>= now)."""
        return [
            (t, jtype) for t, jtype in self._todays_schedule(now_et) if t >= now_et
        ]

    def _next_job(
        self, now_et: datetime
    ) -> Optional[tuple[datetime, str]]:
        """Return the next job to run (today or tomorrow)."""
        remaining = self._remaining_jobs(now_et)
        if remaining:
            return remaining[0]

        # No more jobs today — return first job tomorrow
        tomorrow = now_et.date() + timedelta(days=1)
        tomorrow_start = datetime.combine(
            tomorrow, datetime.min.time(), tzinfo=self._tz
        )
        tomorrow_jobs = self._todays_schedule(tomorrow_start)
        return tomorrow_jobs[0] if tomorrow_jobs else None

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def _catchup_if_needed(self) -> None:
        """Generate an insight if nothing recent exists. Single attempt, no retry.

        On failure, the schedule loop will naturally retry at the next
        scheduled time — no tight retry loop for broken infrastructure.
        """
        try:
            now_et = datetime.now(self._tz)
            hour = now_et.hour
            if hour < 10:
                catchup_type = "pre_market"
            elif hour < 15:
                catchup_type = "market_update"
            else:
                catchup_type = "post_market"

            if await self._is_duplicate(catchup_type):
                logger.info(
                    f"[MARKET_INSIGHT] Recent {catchup_type} insight exists "
                    f"— skipping catch-up"
                )
                return

            logger.info(
                f"[MARKET_INSIGHT] No recent {catchup_type} insight "
                f"— generating now"
            )
            await self._generate_insight(catchup_type, now_et)
        except Exception as e:
            logger.warning(
                f"[MARKET_INSIGHT] Catch-up failed (non-fatal): {e} — "
                f"schedule loop will retry at next scheduled time"
            )

    async def _schedule_loop(self) -> None:
        """Main loop: sleep until next scheduled job, execute, repeat."""
        await self._catchup_if_needed()

        while not self._shutdown_event.is_set():
            now_et = datetime.now(self._tz)
            next_job = self._next_job(now_et)

            if not next_job:
                logger.warning(
                    "[MARKET_INSIGHT] No scheduled jobs found, retrying in 1h"
                )
                if await self._sleep_until_or_shutdown(
                    datetime.now(self._tz) + timedelta(hours=1)
                ):
                    return
                continue

            run_at, job_type = next_job
            wait_seconds = (run_at - datetime.now(self._tz)).total_seconds()

            if wait_seconds > 0:
                logger.info(
                    f"[MARKET_INSIGHT] Next: {job_type} at "
                    f"{run_at.strftime('%H:%M')} ET "
                    f"(in {wait_seconds:.0f}s)"
                )
                if await self._sleep_until_or_shutdown(run_at):
                    return  # Shutdown requested

            # Check deduplication
            now_et = datetime.now(self._tz)
            if await self._is_duplicate(job_type):
                logger.info(
                    f"[MARKET_INSIGHT] Skipping {job_type} — "
                    f"recent insight already exists"
                )
                continue

            # Execute the job
            try:
                await self._generate_insight(job_type, now_et)
            except Exception as e:
                logger.error(
                    f"[MARKET_INSIGHT] {job_type} generation failed: {e}",
                    exc_info=True,
                )

    async def _sleep_until_or_shutdown(self, target: datetime) -> bool:
        """Sleep until target time. Returns True if shutdown was requested."""
        now = datetime.now(self._tz)
        wait = max((target - now).total_seconds(), 0)
        if wait <= 0:
            return False
        try:
            await asyncio.wait_for(self._shutdown_event.wait(), timeout=wait)
            return True  # Shutdown requested
        except asyncio.TimeoutError:
            return False  # Timer elapsed normally

    async def _is_duplicate(self, job_type: str) -> bool:
        """Check if a completed insight of this type exists within the staleness window."""
        latest_at = await insight_db.get_latest_completed_at(type=job_type)
        if not latest_at:
            return False

        age = datetime.now(timezone.utc) - latest_at
        window = STALENESS_WINDOWS.get(job_type, timedelta(minutes=30))
        return age < window

    # ------------------------------------------------------------------
    # Insight generation (system scheduled)
    # ------------------------------------------------------------------

    async def _generate_insight(
        self, job_type: str, now_et: datetime
    ) -> None:
        """Generate a single market insight via flash agent."""
        if not await _is_ashare_open_day(now_et):
            logger.info('[MARKET_INSIGHT] %s skipped: A-share market closed', job_type)
            return
        instruction = _build_instruction(job_type, now_et)

        logger.info(f"[MARKET_INSIGHT] Starting {job_type} (flash agent)")
        start_time = time.monotonic()

        # When auth is off (local dev / self-hosted), use the local dev user's
        # credentials so insights work without a system API key.
        from src.config.settings import HOST_MODE, LOCAL_DEV_USER_ID
        system_user_id = None if HOST_MODE == "platform" else LOCAL_DEV_USER_ID

        row = await insight_db.create_market_insight(
            model="flash",
            type=job_type,
            metadata={"instruction": instruction, "schema_version": 3},
        )
        insight_id = row["market_insight_id"]

        try:
            raw_text = await asyncio.wait_for(
                _run_flash_agent(instruction + "\n\n" + _JSON_GUIDELINES, user_id=system_user_id),
                timeout=self._generation_timeout,
            )
            parsed = await self._extract_with_fallback(raw_text, user_id=system_user_id)
            elapsed_ms = int((time.monotonic() - start_time) * 1000)

            await insight_db.complete_market_insight(
                market_insight_id=insight_id,
                headline=parsed["headline"],
                summary=parsed["summary"],
                content=parsed["news_items"],
                topics=parsed["topics"],
                sources=_sources_from_items(parsed['news_items']),
                generation_time_ms=elapsed_ms,
            )

            logger.info(
                f"[MARKET_INSIGHT] {job_type} completed: "
                f"id={insight_id}, time={elapsed_ms}ms"
            )

        except (asyncio.TimeoutError, asyncio.CancelledError):
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(
                f"[MARKET_INSIGHT] {job_type} timed out: "
                f"id={insight_id}, time={elapsed_ms}ms"
            )
            try:
                await asyncio.shield(
                    insight_db.fail_market_insight(
                        insight_id, f"Timeout after {elapsed_ms}ms"
                    )
                )
            except Exception:
                logger.warning(f"[MARKET_INSIGHT] Failed to mark {insight_id} as failed")
        except Exception as e:
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            logger.error(
                f"[MARKET_INSIGHT] {job_type} failed for {insight_id}: {e}",
                exc_info=True,
            )
            try:
                await asyncio.shield(
                    insight_db.fail_market_insight(insight_id, str(e))
                )
            except Exception:
                logger.warning(f"[MARKET_INSIGHT] Failed to mark {insight_id} as failed")

    async def _extract_with_fallback(self, raw_text: str, user_id: str | None) -> dict:
        """Extract structured output from raw text, falling back to LLM if direct parse fails."""
        try:
            return _extract_structured_output(raw_text)
        except ValueError:
            logger.info("[MARKET_INSIGHT] Direct JSON parse failed, trying LLM fallback")
            return await _llm_extract_fallback(raw_text, user_id=user_id)


class InsightAlreadyGeneratingError(Exception):
    """Raised when user already has an in-progress insight generation."""

    def __init__(self, existing_insight: dict):
        self.existing_insight = existing_insight
        super().__init__("Insight generation already in progress")
