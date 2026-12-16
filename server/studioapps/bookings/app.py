"""
Bookings ·
server/studioapps/bookings/app.py

Application factory.

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__, errors, hub, tenancy, web
from .api import (
    auth,
    availability,
    bookings,
    calendars,
    customers,
    email,
    export,
    instructors,
    integrations,
    me,
    organisation,
    public,
    rooms,
    sessions,
    system,
    timetable,
    types,
    users,
)
from .config import Settings
from .people import LoginThrottle

log = logging.getLogger("bookings")

ROUTERS = (
    system,
    auth,
    me,
    users,
    instructors,
    organisation,
    email,
    availability,
    types,
    bookings,
    rooms,
    sessions,
    timetable,
    customers,
    calendars,
    integrations,
    export,
    public,
)

# Pages that other websites may show in a frame (the booking page embed). "/book/" keeps its
# slash so the team's /bookings can't be framed.
_FRAMEABLE = ("/book/", "/manage/", "/embed")


class BasePath:
    """On hosted installs the app lives under a path (/bookings): strip it before routing, and
    send anything outside it to the app's start."""

    def __init__(self, app: ASGIApp, base: str) -> None:
        self.app = app
        self.base = base

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and self.base:
            path: str = scope["path"]
            if path == self.base or path.startswith(self.base + "/"):
                # No root_path: Starlette would take it off the front again, so the team's own
                # /bookings page behind the hub's /bookings would come out as "".
                scope = {**scope, "path": path[len(self.base) :] or "/"}
            elif scope["type"] == "http" and path != "/api/v1/health" and not path.startswith("/_studio"):
                response = Response(status_code=307, headers={"Location": self.base + "/"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.move_old_folders()  # Timekeeper's, once (0.17.0)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not settings.hosted and not settings.hub:
            tenancy.ready(settings, settings.account)
        for name in tenancy.all_accounts(settings):
            tenancy.ready(settings, name)
        task = None
        if settings.worker:
            import asyncio

            from .worker import run_forever

            task = asyncio.create_task(run_forever(app))
        if settings.hub:
            import threading

            threading.Thread(target=hub.report_started, args=(settings,), daemon=True).start()
        yield
        if task:
            task.cancel()

    app = FastAPI(
        title="Bookings API",
        version=__version__,
        summary="Appointment booking for Studio Apps.",
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url=None,  # below: it needs the base path, which isn't in the request's root_path
        redoc_url=None,
    )

    @app.get("/api/docs", include_in_schema=False)
    def api_docs() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url=settings.base_path + "/api/v1/openapi.json", title="Bookings API")

    app.state.settings = settings
    app.state.login_throttle = LoginThrottle()
    app.state.booking_throttle = public.booking_throttle()
    app.state.http_transport = None  # tests put stand-ins for outside servers here
    errors.install(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        path = request.url.path[len(settings.base_path) :] if settings.base_path else request.url.path
        frameable = path == "/book" or path.startswith(_FRAMEABLE)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy", "frame-ancestors *" if frameable else "frame-ancestors 'self'"
        )
        return response

    v1 = APIRouter(prefix="/api/v1")
    for module in ROUTERS:
        v1.include_router(module.router)
    app.include_router(v1)
    if settings.hub:
        app.include_router(hub.studio_router(settings, hub.hub_keys(settings)))
        from . import integrations

        integrations.HUB_EVENTS = bool(settings.hub_url and settings.app_credential)
    from . import customer_area

    app.include_router(customer_area.router)  # My bookings, for signed-in customers (StudioHub F10)
    app.include_router(web.router)  # last: it answers every other GET with the web app
    # Middleware added last runs first: behind StudioHub a request goes GatewayOnly → the
    # visitor's address from X-Forwarded-For (believed from the gateway alone) → BasePath →
    # HubScope → the app.
    if settings.hub:
        app.add_middleware(hub.HubScope, settings=settings)
    if settings.base_path:
        app.add_middleware(BasePath, base=settings.base_path)
    if settings.hub:
        from studioapps.hub import GatewayOnly
        from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=list(settings.gateway_ips))
        app.add_middleware(
            GatewayOnly,
            name="Bookings",
            gateway_ips=settings.gateway_ips,
            problems=errors.problems,
            open_paths=["/api/v1/health"],  # Docker's check, from inside
        )
    return app
