import asyncio
import json
import math
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from booking import demo
from booking.availability import booking_error, free_intervals
from booking.clock import Clock
from booking.store import Store
from booking.validation import (
    bad,
    format_datetime,
    format_instant,
    parse_booking_span,
    parse_date,
    parse_datetime,
    parse_page,
    parse_resource_id,
    parse_settings,
    parse_slot_datetime,
    parse_uuid,
    require_object,
    require_str,
)

LOG_TYPES = (
    "booking.created",
    "booking.cancelled",
    "booking.ended",
    "booking.shortened",
    "booking.split",
    "settings.updated",
    "holiday.added",
    "holiday.deleted",
    "closure.added",
    "closure.deleted",
    "resource.added",
    "resource.deleted",
    "resource.renamed",
)


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")


async def read_json(request: Request) -> object:
    try:
        body = json.loads(await request.body())
        # Rejects text that cannot be stored, such as lone UTF-16 surrogates ("\ud800").
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise bad("request body must be valid JSON")
    if request.app.state.demo_mode and demo.longest_string(body) > demo.MAX_INPUT_LENGTH:
        raise too_long()
    return body


def too_long() -> HTTPException:
    return bad(f"input strings must be at most {demo.MAX_INPUT_LENGTH} characters")


def demo_limit(count: int, what: str) -> HTTPException:
    return HTTPException(status_code=409, detail=f"demo limit reached: at most {count} {what}")


def paginated(request: Request, fetch) -> dict:
    """The page of a list that the query string asks for; fetch(page, size) returns its rows and total."""
    page, size = parse_page(request.query_params)
    contents, total = fetch(page, size)
    return {
        "contents": contents,
        "page": page,
        "size": size,
        "content_length": len(contents),
        "total_length": total,
        "total_pages": math.ceil(total / size),
    }


def date_filters(request: Request, column: str) -> tuple[str, tuple]:
    """SQL conditions for the from and to dates of the query string, compared with the date of `column`."""
    where, params = "", ()
    for field, op in (("from", ">="), ("to", "<=")):
        if field in request.query_params:
            where += f" AND substr({column}, 1, 10) {op} ?"
            params += (parse_date(request.query_params[field], field),)
    return where, params


def query_params(**descriptions: str) -> dict:
    """OpenAPI extras declaring optional string query parameters. Handlers read and check them themselves."""
    return {
        "parameters": [
            {"name": name, "in": "query", "required": False, "schema": {"type": "string"}, "description": text}
            for name, text in descriptions.items()
        ]
    }


PAGE_PARAMS = {"page": "Page number, from 1 (default 1).", "size": "Page size, 1 to 100 (default 20)."}
NAME_FILTER = "Only resources whose name contains this text, ignoring case."

# The longest date range, in days, that one multi-day availability request may cover.
MAX_AVAILABILITY_DAYS = 31

# How often demo mode checks whether the daily reset time has come.
DAILY_RESET_CHECK_SECONDS = 30


def create_app(db_path: str, admin_token: str, test_mode: bool, demo_mode: bool = False) -> FastAPI:
    store = Store(db_path, max_logs=demo.MAX_LOGS if demo_mode else None)
    clock = Clock()
    daily_reset = demo.DailyReset(store, clock) if demo_mode else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async def check() -> None:
            while True:
                await asyncio.sleep(DAILY_RESET_CHECK_SECONDS)
                daily_reset.tick()

        task = asyncio.create_task(check())
        yield
        task.cancel()

    app = FastAPI(lifespan=lifespan if demo_mode else None)
    app.state.store = store
    app.state.clock = clock
    app.state.demo_mode = demo_mode
    app.state.daily_reset = daily_reset
    if demo_mode:
        daily_reset.run()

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

    def at() -> str:
        """The current time as a log entry's at."""
        return format_instant(now())

    @app.middleware("http")
    async def end_bookings(request: Request, call_next):
        if demo_mode:
            inputs = [text for item in request.query_params.multi_items() for text in item]
            if demo.longest_string([*inputs, request.headers.get("x-user-id", "")]) > demo.MAX_INPUT_LENGTH:
                return JSONResponse({"detail": too_long().detail}, status_code=400)
        store.end_bookings(format_datetime(now()))
        return await call_next(request)

    def existing_resource(resource_id: str) -> dict:
        resource = store.get_resource(resource_id)
        if resource is None:
            raise not_found("resource")
        return resource

    if test_mode:

        @app.put("/test/clock", dependencies=[Depends(admin)])
        async def set_clock(request: Request) -> dict:
            body = require_object(await read_json(request))
            local = parse_datetime(body.get("now"), "now")
            clock.fix(local, store.get_settings()["timezone"])
            return {"now": format_datetime(local)}

        @app.post("/test/reset", dependencies=[Depends(admin)])
        async def reset() -> dict:
            store.reset()
            return {}

    if demo_mode:

        @app.post("/demo/reset")
        async def demo_reset() -> dict:
            daily_reset.run()
            return {}

    # resources
    @app.post("/resources", status_code=201, dependencies=[Depends(admin)])
    async def create_resource(request: Request) -> dict:
        body = require_object(await read_json(request))
        resource_id = parse_resource_id(require_str(body, "id"))
        name = require_str(body, "name")
        if demo_mode and store.count("resources") >= demo.MAX_RESOURCES:
            raise demo_limit(demo.MAX_RESOURCES, "resources")
        if not store.create_resource(resource_id, name, at()):
            raise HTTPException(status_code=409, detail="resource already exists")
        return {"id": resource_id, "name": name}

    @app.get("/resources", openapi_extra=query_params(q=NAME_FILTER, **PAGE_PARAMS))
    async def list_resources(request: Request) -> dict:
        q = request.query_params.get("q")
        return paginated(request, lambda page, size: store.resource_page(q, page, size))

    @app.patch("/resources/{resource_id}", dependencies=[Depends(admin)])
    async def rename_resource(resource_id: str, request: Request) -> dict:
        existing_resource(resource_id)
        name = require_str(require_object(await read_json(request)), "name")
        store.rename_resource(resource_id, name, at())
        return {"id": resource_id, "name": name}

    @app.delete("/resources/{resource_id}", dependencies=[Depends(admin)])
    async def delete_resource(resource_id: str) -> dict:
        existing_resource(resource_id)
        return {"affected": store.delete_resource(resource_id, at())}

    # settings
    @app.get("/settings")
    async def get_settings() -> dict:
        return store.get_settings()

    @app.put("/settings", dependencies=[Depends(admin)])
    async def put_settings(request: Request) -> dict:
        settings = parse_settings(await read_json(request))
        # The clock keeps its instant; from now on it is read in the new timezone.
        try:
            current = clock.now(settings["timezone"])
        except OverflowError:
            raise bad("the current time is outside the calendar in this timezone")
        affected = store.put_settings(settings, format_instant(current), format_datetime(current))
        return {"settings": settings, "affected": affected}

    # holidays
    @app.get("/holidays")
    async def list_holidays(request: Request) -> dict:
        return paginated(request, store.holiday_page)

    @app.post("/holidays", status_code=201, dependencies=[Depends(admin)])
    async def create_holiday(request: Request) -> dict:
        body = require_object(await read_json(request))
        day = parse_date(require_str(body, "date"))
        name = require_str(body, "name")
        current = now()
        affected = store.create_holiday(day, name, format_instant(current), current.date())
        if affected is None:
            raise HTTPException(status_code=409, detail="holiday already exists")
        return {"holiday": {"date": day, "name": name}, "affected": affected}

    @app.delete("/holidays/{day}", status_code=204, dependencies=[Depends(admin)])
    async def delete_holiday(day: str) -> Response:
        if not store.delete_holiday(parse_date(day), at()):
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
        current = now()
        closure, affected = store.create_closure(
            resource_id, format_datetime(start), format_datetime(end), reason, format_instant(current), current.date()
        )
        return {"closure": closure, "affected": affected}

    @app.get("/resources/{resource_id}/closures")
    async def list_closures(resource_id: str) -> list:
        existing_resource(resource_id)
        return store.list_closures(resource_id)

    @app.delete("/resources/{resource_id}/closures/{closure_id}", status_code=204, dependencies=[Depends(admin)])
    async def delete_closure(resource_id: str, closure_id: str) -> Response:
        if not store.delete_closure(resource_id, closure_id, at()):
            raise not_found("closure")
        return Response(status_code=204)

    # bookings
    @app.post("/bookings", status_code=201)
    async def create_booking(request: Request) -> dict:
        user_id = user(request)
        body = require_object(await read_json(request))
        resource_id = require_str(body, "resource_id")
        start, end = parse_booking_span(require_str(body, "start"), require_str(body, "end"))
        existing_resource(resource_id)
        current = now()
        error = booking_error(start, end, current, store.get_settings(), store.is_holiday(start.date().isoformat()))
        if error:
            raise bad(error)
        if demo_mode and store.count("bookings") >= demo.MAX_BOOKINGS:
            raise demo_limit(demo.MAX_BOOKINGS, "bookings")
        booking = store.create_booking(
            resource_id, user_id, format_datetime(start), format_datetime(end), format_instant(current)
        )
        if booking is None:
            raise HTTPException(status_code=409, detail="time overlaps a booking or closure of the resource")
        return booking

    @app.get("/bookings", dependencies=[Depends(admin)])
    async def list_bookings(request: Request) -> dict:
        where, params = date_filters(request, "start")
        if "resource_id" in request.query_params:
            where, params = where + " AND resource_id = ?", params + (request.query_params["resource_id"],)
        return paginated(request, lambda page, size: store.booking_page(where, params, page, size))

    @app.get("/me/bookings")
    async def my_bookings(request: Request) -> list:
        return store.list_bookings(" AND user_id = ?", (user(request),))

    @app.delete("/bookings/{booking_id}", status_code=204)
    async def cancel_booking(booking_id: str, request: Request) -> Response:
        user_id = None if is_admin(request) else user(request)
        if not store.cancel_booking(booking_id, user_id, at()):
            raise not_found("booking")
        return Response(status_code=204)

    # log
    @app.get("/logs", dependencies=[Depends(admin)])
    async def list_logs(request: Request) -> dict:
        query = request.query_params
        where, params = date_filters(request, "at")
        if "type" in query:
            if query["type"] not in LOG_TYPES:
                raise bad(f"type must be one of: {', '.join(LOG_TYPES)}")
            where, params = where + " AND type = ?", params + (query["type"],)
        if "booking_id" in query:
            where, params = where + " AND booking_id = ?", params + (parse_uuid(query["booking_id"], "booking_id"),)
        if "resource_id" in query:
            where, params = where + " AND resource_id = ?", params + (query["resource_id"],)
        return paginated(request, lambda page, size: store.log_page(where, params, page, size))

    # availability
    @app.get(
        "/availability",
        openapi_extra=query_params(
            start="Span start, YYYY-MM-DDTHH:MM on a 15-minute boundary. Required.",
            end="Span end, YYYY-MM-DDTHH:MM on a 15-minute boundary, on the date of start and after it. Required.",
            q=NAME_FILTER,
            **PAGE_PARAMS,
        ),
    )
    async def free_resources(request: Request) -> dict:
        """Resources free for the whole span [start, end); `reason` says why none can be booked then."""
        query = request.query_params
        start, end = parse_booking_span(query.get("start"), query.get("end"))
        reason = booking_error(start, end, now(), store.get_settings(), store.is_holiday(start.date().isoformat()))
        q = query.get("q")
        span = format_datetime(start), format_datetime(end)
        page = paginated(request, lambda p, size: ([], 0) if reason else store.free_resource_page(*span, q, p, size))
        return {**page, "reason": reason}

    @app.get(
        "/resources/{resource_id}/availability",
        openapi_extra=query_params(
            date="One date, YYYY-MM-DD. Give either date or both from and to.",
            **{"from": "First date of the range, YYYY-MM-DD.", "to": "Last date of the range, YYYY-MM-DD."},
        ),
    )
    async def availability(resource_id: str, request: Request) -> dict:
        """Free time of the resource on `date`, or on each day from `from` to `to` (at most 31 days)."""
        existing_resource(resource_id)
        query = request.query_params
        if "from" in query or "to" in query:
            if "date" in query:
                raise bad("give either date or from and to, not both")
            first = date.fromisoformat(parse_date(query.get("from"), "from"))
            last = date.fromisoformat(parse_date(query.get("to"), "to"))
            if first > last:
                raise bad("from must not be after to")
            if (last - first).days >= MAX_AVAILABILITY_DAYS:
                raise bad(f"the range from from to to must be at most {MAX_AVAILABILITY_DAYS} days")
        else:
            first = last = date.fromisoformat(parse_date(query.get("date")))
        busy = [
            (datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"]))
            for b in store.busy_between(resource_id, f"{first}T00:00", f"{last}T24:00")
        ]
        current, settings = now(), store.get_settings()
        days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        free = [
            {"date": str(day), "free": free_intervals(day, current, settings, store.is_holiday(str(day)), busy)}
            for day in days
        ]
        return free[0] if "date" in query else {"days": free}

    return app
