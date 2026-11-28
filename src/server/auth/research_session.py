"""研究中心的跨项目会话和一次性授权码兑换。"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from typing import Annotated, Any, Literal

import httpx
from fastapi import Depends, HTTPException, Request


SESSION_COOKIE = "xlquant_research_session"
_SESSION_SECRET = os.getenv("RESEARCH_SESSION_SECRET", "")
_BACKTEST_BASE_URL = os.getenv("BACKTEST_AUTH_API_URL", "").rstrip("/")
_SERVICE_TOKEN = os.getenv("BACKTEST_AUTH_SERVICE_TOKEN", "")
_BACKTEST_SOURCES = {
    "local": (
        os.getenv("BACKTEST_AUTH_LOCAL_API_URL", "").rstrip("/"),
        os.getenv("BACKTEST_AUTH_LOCAL_SERVICE_TOKEN", ""),
    ),
    "server": (
        os.getenv("BACKTEST_AUTH_SERVER_API_URL", "").rstrip("/"),
        os.getenv("BACKTEST_AUTH_SERVER_SERVICE_TOKEN", ""),
    ),
}
_SESSION_LIFETIME = timedelta(hours=12)
_COOKIE_SECURE = os.getenv("RESEARCH_SESSION_COOKIE_SECURE", "false").lower() == "true"
BacktestSource = Literal["local", "server"]


@dataclass(frozen=True)
class ResearchPrincipal:
    """由回测系统确认过的研究资产归属主体。"""

    user_id: str
    role: str
    jti: str
    backtest_source: str = "legacy"


def validate_research_auth_configuration() -> None:
    """拒绝只配置地址或只配置令牌的半成品来源。"""
    configured_sources = {"legacy": (_BACKTEST_BASE_URL, _SERVICE_TOKEN), **_BACKTEST_SOURCES}
    for source, (base_url, token) in configured_sources.items():
        if bool(base_url) != bool(token):
            raise ValueError(f"回测身份来源 {source} 的地址和服务令牌必须同时配置")


def _backtest_credentials(source: BacktestSource | None) -> tuple[str, str, str]:
    if source is None:
        base_url, token = _BACKTEST_BASE_URL, _SERVICE_TOKEN
        resolved_source = "legacy"
    else:
        base_url, token = _BACKTEST_SOURCES[source]
        resolved_source = source
    if not base_url or not token:
        raise HTTPException(status_code=503, detail=f"回测身份来源 {resolved_source} 尚未配置")
    return base_url, token, resolved_source


def session_cookie_secure() -> bool:
    """返回部署环境配置的 Cookie Secure 标志。"""
    return _COOKIE_SECURE


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(payload: str) -> str:
    return _b64encode(hmac.new(
        _SESSION_SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256,
    ).digest())


def create_session(principal: ResearchPrincipal) -> str:
    """创建由研究服务签名、仅保存最小身份信息的短时会话。"""
    if len(_SESSION_SECRET) < 32:
        raise ValueError("研究会话密钥未配置或长度不足")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": principal.user_id,
        "role": principal.role,
        "jti": principal.jti,
        "source": principal.backtest_source,
        "iat": int(now.timestamp()),
        "exp": int((now + _SESSION_LIFETIME).timestamp()),
    }
    encoded = _b64encode(json.dumps(
        payload, separators=(",", ":"), sort_keys=True,
    ).encode("utf-8"))
    return f"{encoded}.{_sign(encoded)}"


def parse_session(value: str | None) -> ResearchPrincipal | None:
    """验证会话签名、结构和过期时间，失败时不暴露具体原因。"""
    if not value or len(_SESSION_SECRET) < 32:
        return None
    encoded, separator, signature = value.partition(".")
    if not separator or not hmac.compare_digest(_sign(encoded), signature):
        return None
    try:
        payload = json.loads(_b64decode(encoded))
        user_id = payload["sub"]
        role = payload["role"]
        jti = payload["jti"]
        backtest_source = payload.get("source", "legacy")
        expires_at = int(payload["exp"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if not all(isinstance(value, str) and value for value in (user_id, role, jti, backtest_source)):
        return None
    if role not in {"admin", "user"} or expires_at <= int(datetime.now(timezone.utc).timestamp()):
        return None
    return ResearchPrincipal(
        user_id=user_id, role=role, jti=jti, backtest_source=backtest_source,
    )


async def exchange_authorization_code(
    authorization_code: str,
    state: str,
    source: BacktestSource | None = None,
) -> ResearchPrincipal:
    """通过专用内网接口兑换一次性授权码，浏览器不接触服务凭据。"""
    base_url, service_token, resolved_source = _backtest_credentials(source)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{base_url}/internal/v1/research-identity/exchange",
                headers={"X-Service-Token": service_token},
                json={"authorizationCode": authorization_code, "state": state},
            )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="回测身份兑换服务不可用") from error
    if response.status_code == 401:
        raise HTTPException(status_code=401, detail="授权码无效、已使用或已过期")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="回测身份兑换服务返回异常")
    try:
        identity: dict[str, Any] = response.json()
        user_id = identity["backtestUserId"]
        role = identity["role"]
        jti = identity["jti"]
        active = identity["active"]
        expires_at = identity["expiresAt"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=502, detail="回测身份兑换结果格式无效") from error
    if (
        not isinstance(user_id, str)
        or not isinstance(jti, str)
        or role not in {"admin", "user"}
        or active is not True
        or not isinstance(expires_at, str)
    ):
        raise HTTPException(status_code=403, detail="回测用户当前不可访问研究中心")
    return ResearchPrincipal(
        user_id=user_id, role=role, jti=jti, backtest_source=resolved_source,
    )


async def get_research_user_id(request: Request) -> str:
    """只接受研究侧 HttpOnly 会话，避免浏览器伪造资产创建者。"""
    principal = parse_session(request.cookies.get(SESSION_COOKIE))
    if principal is None:
        raise HTTPException(status_code=401, detail="请从回测系统进入研究中心")
    return principal.user_id


async def get_research_principal(request: Request) -> ResearchPrincipal:
  """Return the complete verified research identity for portal-level decisions."""
  principal = parse_session(request.cookies.get(SESSION_COOKIE))
  if principal is None:
    raise HTTPException(status_code=401, detail="请从回测系统进入研究中心")
  return principal


ResearchUserId = Annotated[str, Depends(get_research_user_id)]
ResearchPrincipalDependency = Annotated[ResearchPrincipal, Depends(get_research_principal)]
