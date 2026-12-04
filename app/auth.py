"""OAuth 2.0 Authorization Code + PKCE client for the DA3 web application."""
import asyncio
import base64
import hashlib
import hmac
import os
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

IDP_URL = os.getenv("AUTH_SERVICE_URL", "https://shared-auth-1cvp.onrender.com").rstrip("/")
IDENTITY_ISSUER = os.getenv("IDP_ISSUER", IDP_URL).rstrip("/")
CLIENT_ID = os.getenv("OAUTH_CLIENT_ID", "da3-web")
CLIENT_SECRET = os.getenv("OAUTH_CLIENT_SECRET", "")
REQUIRED_SCOPE = os.getenv("OAUTH_REQUIRED_SCOPE", "da3:access")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://da3-air-quality-forecast.onrender.com").rstrip("/")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "1").strip().lower() in {"1", "true", "yes"}

ACCESS_COOKIE = "da3_access"
STATE_COOKIE = "da3_oauth_state"
VERIFIER_COOKIE = "da3_oauth_verifier"
LOGOUT_STATE_COOKIE = "da3_logout_state"
router = APIRouter()


def _check_config():
    if not IDP_URL or not CLIENT_ID or not CLIENT_SECRET or not REQUIRED_SCOPE or not PUBLIC_BASE_URL:
        raise HTTPException(503, "Shared Auth chưa được cấu hình đầy đủ cho DA3.")


def _cookie_options():
    return {
        "httponly": True,
        "secure": COOKIE_SECURE,
        "samesite": "lax",
        "path": "/",
    }


@router.get("/login")
def login():
    return RedirectResponse("/oauth/login", status_code=303, headers={"Cache-Control": "no-store"})


@router.get("/oauth/login")
def oauth_login():
    _check_config()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("utf-8")).digest()
    ).rstrip(b"=").decode("ascii")
    redirect_uri = PUBLIC_BASE_URL + "/oauth/callback"
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "scope": REQUIRED_SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    response = RedirectResponse(
        IDP_URL + "/oauth/authorize?" + urlencode(params),
        status_code=303,
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(STATE_COOKIE, state, max_age=300, **_cookie_options())
    response.set_cookie(VERIFIER_COOKIE, verifier, max_age=300, **_cookie_options())
    return response


def login_restart(request: Request):
    headers = {"Cache-Control": "no-store"}
    if request.cookies.get(ACCESS_COOKIE):
        # The dashboard still verifies the session before showing any data.
        return RedirectResponse("/", status_code=303, headers=headers)
    return HTMLResponse(
        """<!doctype html>
<html lang="vi">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Đăng nhập lại · DA3</title><link rel="stylesheet" href="/static/styles.css"></head>
<body><main><section class="panel">
<h1>Phiên đăng nhập không còn hiệu lực</h1>
<p>Mở một lượt đăng nhập mới để tiếp tục sử dụng DA3.</p>
<a href="/login">Đăng nhập lại</a>
</section></main></body></html>""",
        status_code=400,
        headers=headers,
    )


@router.get("/oauth/callback")
async def oauth_callback(request: Request):
    _check_config()
    code = request.query_params.get("code", "")
    state = request.query_params.get("state", "")
    if not code and request.cookies.get(LOGOUT_STATE_COOKIE):
        return oauth_logout_callback(request)
    expected_state = request.cookies.get(STATE_COOKIE, "")
    verifier = request.cookies.get(VERIFIER_COOKIE, "")
    if not code or not expected_state or not state or not hmac.compare_digest(state, expected_state) or not verifier:
        return login_restart(request)
    redirect_uri = PUBLIC_BASE_URL + "/oauth/callback"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4)) as client:
            upstream = await client.post(
                IDP_URL + "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                },
                auth=(CLIENT_ID, CLIENT_SECRET),
            )
    except httpx.RequestError:
        raise HTTPException(503, "Không thể kết nối Shared Auth để đổi authorization code.") from None
    if upstream.status_code == 400:
        return login_restart(request)
    if not upstream.is_success:
        raise HTTPException(502, "Shared Auth từ chối authorization code.")
    try:
        token_data = upstream.json()
        access_token = token_data["access_token"]
        expires_in = max(60, min(int(token_data.get("expires_in", 3600)), 86400))
    except (ValueError, KeyError, TypeError):
        raise HTTPException(502, "Shared Auth trả về token response không hợp lệ.") from None
    response = RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"})
    response.set_cookie(ACCESS_COOKIE, access_token, max_age=expires_in, **_cookie_options())
    response.delete_cookie(STATE_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    response.delete_cookie(VERIFIER_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return response


@router.get("/oauth/logout")
def oauth_logout(request: Request):
    if not request.cookies.get(ACCESS_COOKIE):
        return RedirectResponse("/login", status_code=303)
    _check_config()
    state = secrets.token_urlsafe(32)
    post_logout_uri = PUBLIC_BASE_URL + "/oauth/callback"
    params = {
        "client_id": CLIENT_ID,
        "post_logout_redirect_uri": post_logout_uri,
        "state": state,
    }
    response = RedirectResponse(
        IDP_URL + "/oauth/logout?" + urlencode(params),
        status_code=303,
    )
    response.set_cookie(LOGOUT_STATE_COOKIE, state, max_age=300, **_cookie_options())
    response.delete_cookie(STATE_COOKIE, **_cookie_options())
    response.delete_cookie(VERIFIER_COOKIE, **_cookie_options())
    response.delete_cookie(ACCESS_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return response


@router.get("/oauth/logout/callback")
def oauth_logout_callback(request: Request):
    state = request.query_params.get("state", "")
    expected = request.cookies.get(LOGOUT_STATE_COOKIE, "")
    if not state or not expected or not hmac.compare_digest(state, expected):
        raise HTTPException(400, "Logout state không hợp lệ.")
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(LOGOUT_STATE_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    response.delete_cookie(ACCESS_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return response


async def current_user(request: Request, response: Response):
    _check_config()
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise HTTPException(401, "Bạn cần đăng nhập bằng Shared Auth.")
    headers = {"X-Client-ID": CLIENT_ID, "X-Client-Secret": CLIENT_SECRET}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8, connect=3)) as client:
            upstream = await client.post(
                IDP_URL + "/api/auth/introspect",
                json={"token": token},
                headers=headers,
            )
    except httpx.RequestError:
        raise HTTPException(503, "Không thể xác minh phiên đăng nhập với Shared Auth.") from None
    if not upstream.is_success:
        raise HTTPException(503, "Shared Auth không thể xác minh phiên đăng nhập.")
    try:
        result = upstream.json()
    except ValueError:
        raise HTTPException(502, "Shared Auth trả về dữ liệu phiên không hợp lệ.") from None
    if not result.get("active"):
        response.delete_cookie(ACCESS_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
        raise HTTPException(401, "Phiên đăng nhập đã hết hạn hoặc bị thu hồi.")
    if result.get("client_id") != CLIENT_ID:
        raise HTTPException(403, "Phiên đăng nhập không thuộc ứng dụng DA3.")
    subject = result.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255:
        raise HTTPException(502, "Shared Auth không trả về danh tính hợp lệ.")
    scopes = result.get("scope", [])
    if isinstance(scopes, str):
        scopes = scopes.split()
    if not isinstance(scopes, list):
        raise HTTPException(502, "Shared Auth trả về phạm vi quyền không hợp lệ.")
    if REQUIRED_SCOPE not in scopes:
        raise HTTPException(403, "Tài khoản không có quyền truy cập DA3.")
    users = getattr(request.app.state, "users", None)
    if users is None:
        raise HTTPException(503, "CSDL người dùng DA3 chưa sẵn sàng.")
    try:
        user_id = await asyncio.to_thread(
            users.resolve, IDENTITY_ISSUER, subject, result.get("username"), result.get("name")
        )
    except Exception:
        raise HTTPException(503, "Không thể truy cập CSDL người dùng DA3.") from None
    return {
        "id": user_id,
        "identity_subject": subject,
        "identity_issuer": IDENTITY_ISSUER,
        "username": result.get("username"),
        "name": result.get("name"),
        "is_admin": result.get("is_admin") is True,
        "client_id": result.get("client_id"),
        "scope": scopes,
    }


@router.get("/api/auth/me")
async def me(user: dict = Depends(current_user)):
    return {"user": user}
