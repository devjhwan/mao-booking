import json
import secrets
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from booking.availability import free_intervals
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
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(value.strip().encode(), admin_token.encode()):
            raise HTTPException(status_code=401, detail="admin token required", headers={"WWW-Authenticate": "Bearer"})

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

    # availability
    @app.get("/resources/{resource_id}/availability")
    async def availability(resource_id: str, request: Request) -> dict:
        existing_resource(resource_id)
        day_text = parse_date(request.query_params.get("date"))
        day = date.fromisoformat(day_text)
        settings = store.get_settings()
        closures = store.closures_between(
            resource_id, format_datetime(datetime.combine(day, datetime.min.time())),
            format_datetime(datetime.combine(day + timedelta(days=1), datetime.min.time())),
        )
        busy = [(datetime.fromisoformat(c["start"]), datetime.fromisoformat(c["end"])) for c in closures]
        free = free_intervals(day, clock.now(settings["timezone"]), settings, store.is_holiday(day_text), busy)
        return {"date": day_text, "free": free}

    return app
