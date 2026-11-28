"""研究中心跨项目登录回调。"""

import os
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import JSONResponse, RedirectResponse

from src.server.auth.research_session import (
    BacktestSource,
    ResearchPrincipalDependency,
    SESSION_COOKIE,
    _SESSION_LIFETIME,
    create_session,
    exchange_authorization_code,
    session_cookie_secure,
)


router = APIRouter(tags=["Research Authentication"])
_RESEARCH_CENTER_WEB_URL = os.getenv("RESEARCH_CENTER_WEB_URL", "").rstrip("/")
_BACKTEST_WEB_URLS = {
    "legacy": os.getenv("BACKTEST_WEB_URL", os.getenv("VITE_BACKTEST_WEB_URL", "")).rstrip("/"),
    "local": os.getenv("BACKTEST_LOCAL_WEB_URL", os.getenv("VITE_LOCAL_BACKTEST_WEB_URL", "http://localhost:28601")).rstrip("/"),
    "server": os.getenv("BACKTEST_SERVER_WEB_URL", os.getenv("VITE_SERVER_BACKTEST_WEB_URL", "")).rstrip("/"),
}


@router.get("/research/auth/callback", include_in_schema=False)
async def research_auth_callback(
    authorization_code: str = Query(alias="authorizationCode", min_length=32, max_length=512),
    state: str = Query(min_length=16, max_length=512),
    source: BacktestSource | None = Query(default=None),
) -> RedirectResponse:
    """兑换授权码后建立研究侧会话，随后移除地址栏中的敏感查询参数。"""
    try:
        principal = await exchange_authorization_code(authorization_code, state, source)
        session = create_session(principal)
    except ValueError as error:
        raise HTTPException(status_code=503, detail="研究会话服务尚未配置") from error
    response = RedirectResponse(url=_RESEARCH_CENTER_WEB_URL, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        session,
        max_age=int(_SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=session_cookie_secure(),
        path="/",
    )
    return response


@router.get("/api/v1/research/session")
async def get_research_session(principal: ResearchPrincipalDependency) -> dict[str, str]:
    """Expose the minimum portal identity; the signed cookie remains HttpOnly."""
    return {
        "userId": principal.user_id,
        "role": principal.role,
        "source": principal.backtest_source,
        "returnUrl": _return_url(principal.backtest_source),
    }


@router.post("/api/v1/research/session/exit")
async def exit_research_session(principal: ResearchPrincipalDependency) -> Response:
    """End research mode before the browser returns to the originating backtest system."""
    response = JSONResponse({"returnUrl": _return_url(principal.backtest_source)})
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=session_cookie_secure(),
        path="/",
    )
    return response


def _return_url(source: str) -> str:
    url = _BACKTEST_WEB_URLS.get(source, "")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=503, detail=f"回测来源 {source} 的返回地址尚未配置")
    return url
