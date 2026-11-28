"""
Environment variable constants.

These are resolved once at import time from .env / process environment.
No YAML dependency — pure os.getenv.
"""

import os

# Deployment mode: "oss" (self-hosted, no auth) or "platform" (Supabase auth + quota service)
HOST_MODE: str = os.getenv("HOST_MODE", "oss")

# Auth / Login Service (Supabase) — credential, not a mode flag
SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
LOCAL_DEV_USER_ID: str = os.getenv("AUTH_USER_ID", "local-dev-user")

# Quota / auth enforcement service URL
AUTH_SERVICE_URL: str = os.getenv("AUTH_SERVICE_URL", "")

# Minimum platform access tier required to customize the web-search provider.
# Only enforced in platform mode; OSS deployments are ungated.
SEARCH_PROVIDER_MIN_TIER: int = int(os.getenv("SEARCH_PROVIDER_MIN_TIER", "1"))

# ginlix-data (real-time market data proxy)
GINLIX_DATA_URL: str = os.getenv("GINLIX_DATA_URL", "")
GINLIX_DATA_WS_URL: str = os.getenv("GINLIX_DATA_WS_URL", "") or (
    GINLIX_DATA_URL.replace("http://", "ws://").replace("https://", "wss://")
    if GINLIX_DATA_URL
    else ""
)
GINLIX_DATA_ENABLED: bool = bool(GINLIX_DATA_URL)

# Public base URL of this server (used in agent-generated URLs like preview links)
SERVER_BASE_URL: str = os.getenv("SERVER_BASE_URL", "http://localhost:8000")

# Internal base URL the server-side PDF renderer (headless Chromium) loads
# workspace HTML from. Must be the server's own loopback listen address so
# Chromium fetches bytes from this process, not the public ingress.
PDF_RENDER_INTERNAL_BASE: str = os.getenv("PDF_RENDER_INTERNAL_BASE", "http://127.0.0.1:8000")

# Credit conversion rate (USD → credits).  Override with USD_TO_CREDITS_RATE env var.
USD_TO_CREDITS_RATE: int = int(os.getenv("USD_TO_CREDITS_RATE", "1000"))

# Automation webhook delivery (channel gateway)
AUTOMATION_WEBHOOK_URL: str = os.getenv("AUTOMATION_WEBHOOK_URL", "")
AUTOMATION_WEBHOOK_SECRET: str = os.getenv("AUTOMATION_WEBHOOK_SECRET", "")

# WeCom group-bot webhook for pushing batched forecast results
WECOM_WEBHOOK_URL: str = os.getenv("WECOM_WEBHOOK_URL", "")

# Feishu application credentials and group bot for forecast image delivery.
FEISHU_APP_ID: str = os.getenv("FEISHU_APP_ID", "")
FEISHU_APP_SECRET: str = os.getenv("FEISHU_APP_SECRET", "")
FEISHU_WEBHOOK_URL: str = os.getenv("FEISHU_WEBHOOK_URL", "")

# Host IP for local LLM providers (Ollama, LM Studio, vLLM).
# In Docker, "localhost" means the container — use host.docker.internal to reach the host.
_IN_DOCKER: bool = os.path.exists("/.dockerenv")
HOST_IP: str = os.getenv("HOST_IP", "host.docker.internal" if _IN_DOCKER else "localhost")

# Local A-share business database. It is intentionally independent from
# DB_*: DB_* belongs to LangAlpha's own application/checkpoint database.
ASHARE_DB_HOST: str = os.getenv("ASHARE_DB_HOST", HOST_IP)
ASHARE_DB_PORT: int = int(os.getenv("ASHARE_DB_PORT", "5432"))
ASHARE_DB_NAME: str = os.getenv("ASHARE_DB_NAME", "ashare_agent")
ASHARE_DB_USER: str = os.getenv("ASHARE_DB_USER", "")
ASHARE_DB_PASSWORD: str = os.getenv("ASHARE_DB_PASSWORD", "")
ASHARE_DB_ENABLED: bool = bool(ASHARE_DB_USER and ASHARE_DB_PASSWORD)

# Historical label generation uses a separate, bounded model-call pool.
HISTORICAL_LABEL_CONCURRENCY: int = int(os.getenv("HISTORICAL_LABEL_CONCURRENCY", "2"))
HISTORICAL_LABEL_LLM_TIMEOUT_SECONDS: float = float(
  os.getenv("HISTORICAL_LABEL_LLM_TIMEOUT_SECONDS", "120")
)
HISTORICAL_LABEL_MAX_ATTEMPTS: int = int(
  os.getenv("HISTORICAL_LABEL_MAX_ATTEMPTS", "3")
)
HISTORICAL_LABEL_RETRY_DELAYS_SECONDS: tuple[int, ...] = (15, 45)
HISTORICAL_LABEL_REASONING_EFFORT: str = os.getenv(
  "HISTORICAL_LABEL_REASONING_EFFORT", "low"
)
HISTORICAL_ATTRIBUTION_CONCURRENCY: int = int(
  os.getenv("HISTORICAL_ATTRIBUTION_CONCURRENCY", "2")
)
HISTORICAL_ATTRIBUTION_LLM_TIMEOUT_SECONDS: float = float(
  os.getenv("HISTORICAL_ATTRIBUTION_LLM_TIMEOUT_SECONDS", "120")
)
HISTORICAL_ATTRIBUTION_STALE_SECONDS: int = int(
  os.getenv("HISTORICAL_ATTRIBUTION_STALE_SECONDS", "900")
)

# Remote A-share predictor. LangAlpha only consumes its prediction HTTP API;
# models, task storage, and prediction ledgers remain owned by that service.
PREDICTOR_API_BASE_URL: str = os.getenv("PREDICTOR_API_BASE_URL", "").rstrip("/")
PREDICTOR_SERVICE_TOKEN: str = os.getenv("PREDICTOR_SERVICE_TOKEN", "")
PREDICTOR_API_TIMEOUT_SECONDS: float = float(
  os.getenv("PREDICTOR_API_TIMEOUT_SECONDS", "15")
)
PREDICTOR_API_ENABLED: bool = bool(
  PREDICTOR_API_BASE_URL and PREDICTOR_SERVICE_TOKEN
)
