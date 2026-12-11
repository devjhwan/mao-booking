import json
import re
import secrets
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from booking.availability import SLOT_MINUTES, booking_error, free_intervals
from booking.clock import Clock
from booking.store import Store
from booking.validation import (
    bad,
    format_datetime,
    parse_date,
    parse_datetime,
    parse_resource_id,
    parse_settings,
    parse_slot_datetime,
    require_object,
    require_str,
)

# Ids SQLite can hold; anything else cannot be a booking.
BOOKING_ID_RE = re.compile(r"[0-9]{1,18}")


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")


async def read_json(request: Request) -> object:
    try:
        body = json.loads(await request.body())
        # Rejects text that cannot be stored, such as lone UTF-16 surrogates ("\ud800").
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise bad("request body must be valid JSON")
    return body


def create_app(db_path: str, admin_token: str, test_mode: bool) -> FastAPI:
    app = FastAPI()
    store = Store(db_path)
    clock = Clock()
    app.state.store = store
    app.state.clock = clock

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse({"detail": str(exc.detail)}, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": "invalid request"}, status_code=400)

    def admin(request: Request) -> None:
        if not is_admin(request):
            raise HTTPException(status_code=401, detail="admin token required", headers={"WWW-Authenticate": "Bearer"})

    def is_admin(request: Request) -> bool:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        return scheme.lower() == "bearer" and secrets.compare_digest(value.strip().encode(), admin_token.encode())

    def user(request: Request) -> str:
        user_id = request.headers.get("x-user-id", "")
        if not user_id:
            raise HTTPException(status_code=401, detail="X-User-Id header required")
        return user_id

    def now() -> datetime:
        return clock.now(store.get_settings()["timezone"])

    def existing_resource(resource_id: str) -> dict:
        resource = store.get_resource(resource_id)
        if resource is None:
            raise not_found("resource")
        return resource

    if test_mode:

        @app.put("/test/clock", dependencies=[Depends(admin)])
        async def set_clock(request: Request) -> dict:
            body = require_object(await read_json(request))
            clock.fixed = parse_datetime(body.get("now"), "now")
            return {"now": format_datetime(clock.fixed)}

        @app.post("/test/reset", dependencies=[Depends(admin)])
        async def reset() -> dict:
            store.reset()
            return {}

    # resources
    @app.post("/resources", status_code=201, dependencies=[Depends(admin)])
    async def create_resource(request: Request) -> dict:
        body = require_object(await read_json(request))
        resource_id = parse_resource_id(require_str(body, "id"))
        name = require_str(body, "name")
        if not store.create_resource(resource_id, name):
            raise HTTPException(status_code=409, detail="resource already exists")
        return {"id": resource_id, "name": name}

    @app.get("/resources")
    async def list_resources() -> list:
        return store.list_resources()

    @app.patch("/resources/{resource_id}", dependencies=[Depends(admin)])
    async def rename_resource(resource_id: str, request: Request) -> dict:
        existing_resource(resource_id)
        name = require_str(require_object(await read_json(request)), "name")
        store.rename_resource(resource_id, name)
        return {"id": resource_id, "name": name}

    @app.delete("/resources/{resource_id}", dependencies=[Depends(admin)])
    async def delete_resource(resource_id: str) -> dict:
        existing_resource(resource_id)
        store.delete_resource(resource_id)
        return {"affected": []}

    # settings
    @app.get("/settings")
    async def get_settings() -> dict:
        return store.get_settings()

    @app.put("/settings", dependencies=[Depends(admin)])
    async def put_settings(request: Request) -> dict:
        settings = parse_settings(await read_json(request))
        store.put_settings(settings)
        return {"settings": settings, "affected": []}

    # holidays
    @app.get("/holidays")
    async def list_holidays() -> list:
        return store.list_holidays()

    @app.post("/holidays", status_code=201, dependencies=[Depends(admin)])
    async def create_holiday(request: Request) -> dict:
        body = require_object(await read_json(request))
        day = parse_date(require_str(body, "date"))
        name = require_str(body, "name")
        if not store.create_holiday(day, name):
            raise HTTPException(status_code=409, detail="holiday already exists")
        return {"holiday": {"date": day, "name": name}, "affected": []}

    @app.delete("/holidays/{day}", status_code=204, dependencies=[Depends(admin)])
    async def delete_holiday(day: str) -> Response:
        if not store.delete_holiday(parse_date(day)):
            raise not_found("holiday")
        return Response(status_code=204)

    # closures
    @app.post("/resources/{resource_id}/closures", status_code=201, dependencies=[Depends(admin)])
    async def create_closure(resource_id: str, request: Request) -> dict:
        existing_resource(resource_id)
        body = require_object(await read_json(request))
        start = parse_slot_datetime(require_str(body, "start"), "start")
        end = parse_slot_datetime(require_str(body, "end"), "end")
        if start >= end:
            raise bad("start must be before end")
        reason = require_str(body, "reason") if "reason" in body else ""
        closure = store.create_closure(resource_id, format_datetime(start), format_datetime(end), reason)
        return {"closure": closure, "affected": []}

    @app.get("/resources/{resource_id}/closures")
    async def list_closures(resource_id: str) -> list:
        existing_resource(resource_id)
        return store.list_closures(resource_id)

    @app.delete("/resources/{resource_id}/closures/{closure_id}", status_code=204, dependencies=[Depends(admin)])
    async def delete_closure(resource_id: str, closure_id: str) -> Response:
        if not closure_id.isdigit() or not store.delete_closure(resource_id, int(closure_id)):
            raise not_found("closure")
        return Response(status_code=204)

    # bookings
    @app.post("/bookings", status_code=201)
    async def create_booking(request: Request) -> dict:
        user_id = user(request)
        body = require_object(await read_json(request))
        resource_id = require_str(body, "resource_id")
        start = parse_slot_datetime(require_str(body, "start"), "start")
        end = parse_slot_datetime(require_str(body, "end"), "end")
        if start >= end:
            raise bad("start must be before end")
        if start.date() != end.date():
            raise bad("start and end must be on the same date")
        existing_resource(resource_id)
        settings = store.get_settings()
        error = booking_error(
            start, end, clock.now(settings["timezone"]), settings, store.is_holiday(start.date().isoformat())
        )
        if error:
            raise bad(error)
        booking = store.create_booking(resource_id, user_id, format_datetime(start), format_datetime(end))
        if booking is None:
            raise HTTPException(status_code=409, detail="time overlaps a booking or closure of the resource")
        return booking

    @app.get("/bookings", dependencies=[Depends(admin)])
    async def list_bookings(request: Request) -> list:
        where, params = "", ()
        if "resource_id" in request.query_params:
            where, params = " AND resource_id = ?", (request.query_params["resource_id"],)
        if "from" in request.query_params:
            where += " AND substr(start, 1, 10) >= ?"
            params += (parse_date(request.query_params["from"], "from"),)
        if "to" in request.query_params:
            where += " AND substr(start, 1, 10) <= ?"
            params += (parse_date(request.query_params["to"], "to"),)
        return store.list_bookings(where, params)

    @app.get("/me/bookings")
    async def my_bookings(request: Request) -> list:
        return store.list_bookings(
            " AND user_id = ? AND status = 'active' AND end > ?", (user(request), format_datetime(now()))
        )

    @app.delete("/bookings/{booking_id}")
    async def cancel_booking(booking_id: str, request: Request) -> dict:
        by_admin = is_admin(request)
        user_id = "" if by_admin else user(request)
        booking = store.get_booking(int(booking_id)) if BOOKING_ID_RE.fullmatch(booking_id) else None
        if booking is None or not (by_admin or booking["user_id"] == user_id):
            raise not_found("booking")
        current = now()
        # The nearest slot boundary at or after now; the store keeps it within the booking.
        new_end = current + timedelta(minutes=-current.minute % SLOT_MINUTES)
        result = store.cancel_or_shorten(
            booking["id"], format_datetime(current), format_datetime(new_end), "admin" if by_admin else "user"
        )
        if result is None:
            raise HTTPException(status_code=409, detail="booking has already ended or been cancelled")
        return result

    # availability
    @app.get("/resources/{resource_id}/availability")
    async def availability(resource_id: str, request: Request) -> dict:
        existing_resource(resource_id)
        day_text = parse_date(request.query_params.get("date"))
        day = date.fromisoformat(day_text)
        settings = store.get_settings()
        busy = [
            (datetime.fromisoformat(c["start"]), datetime.fromisoformat(c["end"]))
            for c in store.busy_between(resource_id, f"{day_text}T00:00", f"{day_text}T24:00")
        ]
        free = free_intervals(day, clock.now(settings["timezone"]), settings, store.is_holiday(day_text), busy)
        return {"date": day_text, "free": free}

    return app
