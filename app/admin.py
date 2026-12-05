"""Administration routes gated by the current Shared Auth admin session."""
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Literal
import logging
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool
from psycopg.errors import InsufficientPrivilege, UndefinedTable

from . import auth

AdminDate = Annotated[date | None, BeforeValidator(lambda value: None if value == '' else value)]

router = APIRouter(tags=["Quản trị"])
NO_STORE = {"Cache-Control": "private, no-store"}
PAGE = Path(__file__).resolve().with_name("admin.html")


async def require_admin(request: Request, user=Depends(auth.current_user)):
    if user.get("is_admin") is not True or not request.cookies.get(COOKIE_NAME):
        raise HTTPException(403, "Chỉ tài khoản quản trị được truy cập.")
    return user


@router.get("/admin", include_in_schema=False)
async def page(request: Request):
    if not request.cookies.get(COOKIE_NAME):
        return RedirectResponse("/login", status_code=303, headers=NO_STORE)
    await require_admin(request, await auth.current_user(request, JSONResponse(None)))
    return FileResponse(PAGE, headers=NO_STORE)


@router.get("/api/admin/users")
async def users(request: Request, search: str = Query("", max_length=80),
                page: int = Query(1, ge=1, le=100000), size: int = Query(20, ge=1, le=100),
                admin=Depends(require_admin)):
    idp, client_id, client_secret = identity_service()
    headers = {"X-Client-ID": client_id, "X-Client-Secret": client_secret,
               "X-Session-Token": request.cookies[COOKIE_NAME]}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=4)) as client:
            upstream = await client.get(idp + "/api/admin/users", headers=headers,
                                        params={"search": search.strip(), "page": page, "size": size})
    except httpx.RequestError:
        raise HTTPException(503, "Shared Auth chưa phản hồi.") from None
    if upstream.status_code in (401, 403):
        raise HTTPException(upstream.status_code, "Shared Auth từ chối quyền quản trị.")
    if not upstream.is_success:
        raise HTTPException(502, "Shared Auth chưa trả được danh sách tài khoản.")
    try:
        payload = upstream.json()
        if not isinstance(payload, dict):
            raise ValueError
        items = payload.get("items", payload.get("users"))
        if not isinstance(items, list):
            raise ValueError
        fields = ("id", "username", "name", "created_at", "is_admin", "active")
        items = [{key: item[key] for key in fields if key in item}
                 for item in items if isinstance(item, dict)]
        total = int(payload.get("total", len(items)))
    except (ValueError, TypeError):
        raise HTTPException(502, "Danh sách tài khoản từ Shared Auth không hợp lệ.") from None
    return JSONResponse({"items": items, "total": total, "page": page, "size": size}, headers=NO_STORE)


def date_bounds(start, end):
    if start and end and start > end:
        raise HTTPException(422, "Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.")
    vietnam = timezone(timedelta(hours=7))
    lower = datetime.combine(start, time.min, vietnam) if start else None
    upper = datetime.combine(end, time.max, vietnam) if end else None
    return lower, upper


def browser_write(request):
    if (request.headers.get("X-DA-Admin-Request") != "1"
            or request.headers.get("sec-fetch-site") == "cross-site"):
        raise HTTPException(403, "Yêu cầu thay đổi không hợp lệ.")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != public_url():
        raise HTTPException(403, "Origin không được phép.")


COOKIE_NAME = auth.ACCESS_COOKIE


def identity_service():
    auth._check_config()
    return auth.IDP_URL, auth.CLIENT_ID, auth.CLIENT_SECRET


def public_url():
    return auth.PUBLIC_BASE_URL


def connect(request):
    database = getattr(request.app.state, "database", None)
    if database is None or database.pool is None:
        raise HTTPException(503, "CSDL DA3 chưa sẵn sàng.")
    return database.connect()


def can_delete(db):
    return db.execute("SELECT has_table_privilege('public.da3_forecasts', 'DELETE') AS ok").fetchone()["ok"]


@router.get("/api/admin/logs")
def logs(request: Request, station: str = Query("", max_length=100), model: str = Query("", max_length=120),
         source: Literal["system", "account"] = "system",
         user_id: str = Query("", max_length=255),
         start: AdminDate = None, end: AdminDate = None, page: int = Query(1, ge=1, le=100000),
         size: int = Query(20, ge=1, le=100), admin=Depends(require_admin)):
    lower, upper = date_bounds(start, end)
    if source == "account":
        try:
            return account_logs(request, user_id, station, model, lower, upper, page, size)
        except (UndefinedTable, InsufficientPrivilege):
            raise HTTPException(503, "CSDL chưa được cấp bảng lịch sử dự báo theo tài khoản.") from None
    source_zone = timezone(timedelta(hours=8))
    lower = lower.astimezone(source_zone).replace(tzinfo=None) if lower else None
    upper = upper.astimezone(source_zone).replace(tzinfo=None) if upper else None
    params = (station.strip() or None, model.strip() or None, lower, upper)
    filters = """
        WHERE (%s::text IS NULL OR station = %s)
          AND (%s::text IS NULL OR model_version ILIKE %s)
          AND (%s::timestamp IS NULL OR forecast_time >= %s)
          AND (%s::timestamp IS NULL OR forecast_time <= %s)
    """
    station, model, lower, upper = params
    params = (station, station, model, f"%{model}%" if model else None, lower, lower, upper, upper)
    with connect(request) as db:
        total = db.execute("SELECT count(*) AS count FROM da3_forecasts " + filters, params).fetchone()["count"]
        rows = db.execute("""
            SELECT station, forecast_time, observation_time, model_version, predicted_pm25, observed_pm25
            FROM da3_forecasts
        """ + filters + " ORDER BY forecast_time DESC, station, model_version LIMIT %s OFFSET %s",
            (*params, size, (page - 1) * size)).fetchall()
        allowed = can_delete(db)
    return JSONResponse(jsonable_encoder({"items": rows, "total": total, "page": page,
                         "size": size, "can_delete": allowed}), headers=NO_STORE)


class LogReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    station: str = Field(min_length=1, max_length=100)
    forecast_time: datetime
    model_version: str = Field(min_length=1, max_length=120)

    def key(self):
        return self.station, self.forecast_time, self.model_version


def delete_selected(db, keys):
    columns = [list(values) for values in zip(*keys)]
    return db.execute("""
        DELETE FROM da3_forecasts
        USING unnest(%s::text[], %s::timestamp[], %s::text[]) AS pick(station, forecast_time, version)
        WHERE da3_forecasts.station = pick.station AND da3_forecasts.forecast_time = pick.forecast_time
          AND da3_forecasts.model_version = pick.version
    """, columns).rowcount


class DeleteSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[LogReference] = Field(min_length=1, max_length=100)
    confirm: StrictBool


@router.delete("/api/admin/logs")
def delete_logs(data: DeleteSelection, request: Request, admin=Depends(require_admin)):
    browser_write(request)
    if not data.confirm:
        raise HTTPException(400, "Cần xác nhận xóa lịch sử đã chọn.")
    keys = {item.key() for item in data.items}
    try:
        with connect(request) as db:
            if not can_delete(db):
                raise HTTPException(503, "Role PostgreSQL hiện chỉ có quyền xem lịch sử.")
            deleted = delete_selected(db, keys)
            if deleted != len(keys):
                raise HTTPException(409, "Có bản ghi đã thay đổi. Chưa xóa bản ghi nào.")
    except (InsufficientPrivilege, UndefinedTable):
        raise HTTPException(503, "Role PostgreSQL chưa có quyền xóa lịch sử.") from None
    logging.getLogger(__name__).info("Admin %s deleted %s history rows", admin["id"], deleted)
    return JSONResponse({"deleted": deleted}, headers=NO_STORE)


def account_logs(request, user_id, station, model, lower, upper, page, size):
    subject = user_id.strip() or None
    station = station.strip() or None
    model = f"%{model.strip()}%" if model.strip() else None
    filters = """
        FROM da3_forecast_activity AS a JOIN da3_app_users AS u ON a.user_id = u.id
        WHERE (%s::text IS NULL OR u.identity_subject = %s)
          AND (%s::text IS NULL OR a.station = %s)
          AND (%s::text IS NULL OR a.model_version ILIKE %s)
          AND (%s::timestamptz IS NULL OR a.created_at >= %s)
          AND (%s::timestamptz IS NULL OR a.created_at <= %s)
    """
    params = (subject, subject, station, station, model, model, lower, lower, upper, upper)
    with connect(request) as db:
        total = db.execute("SELECT count(*) AS count " + filters, params).fetchone()["count"]
        rows = db.execute("""
            SELECT a.id::text AS event_id, u.identity_subject AS user_id, a.created_at,
                   a.station, a.forecast_time, a.model_version, a.hours, a.predicted_pm25
        """ + filters + " ORDER BY a.created_at DESC, a.id DESC LIMIT %s OFFSET %s",
            (*params, size, (page - 1) * size)).fetchall()
        allowed = db.execute(
            "SELECT has_table_privilege('public.da3_forecast_activity', 'DELETE') AS ok"
        ).fetchone()["ok"]
    return JSONResponse(jsonable_encoder({"items": rows, "total": total, "page": page,
                         "size": size, "can_delete": allowed}), headers=NO_STORE)


class AccountLogReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: int = Field(gt=0, le=9223372036854775807)


class AccountDeleteSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[AccountLogReference] = Field(min_length=1, max_length=100)
    confirm: StrictBool


@router.delete("/api/admin/account-logs")
def delete_account_logs(data: AccountDeleteSelection, request: Request, admin=Depends(require_admin)):
    browser_write(request)
    if not data.confirm:
        raise HTTPException(400, "Cần xác nhận xóa lịch sử đã chọn.")
    keys = {item.event_id for item in data.items}
    try:
        with connect(request) as db:
            deleted = db.execute("DELETE FROM da3_forecast_activity WHERE id = ANY(%s::bigint[])",
                                 (list(keys),)).rowcount
            if deleted != len(keys):
                raise HTTPException(409, "Có bản ghi đã thay đổi. Chưa xóa bản ghi nào.")
    except (InsufficientPrivilege, UndefinedTable):
        raise HTTPException(503, "Role PostgreSQL chưa có quyền xóa lịch sử.") from None
    logging.getLogger(__name__).info("Admin %s deleted %s account forecast rows", admin["id"], deleted)
    return JSONResponse({"deleted": deleted}, headers=NO_STORE)


class DeleteAllHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool


@router.delete("/api/admin/logs/all")
def delete_all_history(data: DeleteAllHistory, request: Request, source: Literal["account", "system"] = "account",
                       admin=Depends(require_admin)):
    browser_write(request)
    if not data.confirm:
        raise HTTPException(400, "Cần xác nhận xóa toàn bộ lịch sử.")
    try:
        with connect(request) as db:
            if source == "system":
                if not can_delete(db):
                    raise HTTPException(503, "Role PostgreSQL hiện chỉ có quyền xem dự báo toàn hệ thống.")
                deleted = db.execute("DELETE FROM da3_forecasts").rowcount
            else:
                deleted = db.execute("DELETE FROM da3_forecast_activity").rowcount
    except (InsufficientPrivilege, UndefinedTable):
        raise HTTPException(503, "CSDL chưa sẵn sàng hoặc chưa có quyền xóa lịch sử.") from None
    logging.getLogger(__name__).info("Admin %s cleared %s rows from %s forecast history",
                                     admin["id"], deleted, source)
    return JSONResponse({"deleted": deleted}, headers=NO_STORE)
