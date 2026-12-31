"""The dashboard's page and buttons.

Any web page the visitor has open can send requests to 127.0.0.1. The Host check stops a page that
points its own name at 127.0.0.1, and the token stops all others: they cannot read it.
"""

import secrets
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ninelives.clouds import CloudError
from ninelives.dashboard.charts import Charts, ChartsUnavailable
from ninelives.dashboard.watch import View, Watcher

HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class Kill(BaseModel):
    server_id: str


class Switch(BaseModel):
    on: bool


def create_app(
    watcher: Watcher,
    read_charts: Callable[[], Charts],
    kill_server: Callable[[str], object],
    switch_autopilot: Callable[[bool], object],
    token: str,
    page: Path,
) -> FastAPI:
    def check_token(x_ninelives_token: Annotated[str, Header()] = "") -> None:
        if not secrets.compare_digest(x_ninelives_token.encode(), token.encode()):
            raise HTTPException(403, "Wrong or missing token. Reload the page.")

    app = FastAPI(openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    button = [Depends(check_token)]
    switching = threading.Lock()

    @app.middleware("http")
    async def add_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/")
    def index() -> HTMLResponse:
        try:
            html = (page / "index.html").read_text(encoding="utf-8")
        except FileNotFoundError:
            return HTMLResponse("The page is not built yet.", 503)
        return HTMLResponse(html.replace("__NINELIVES_TOKEN__", token))

    @app.get("/api/view")
    def view() -> View:
        return watcher.view

    @app.get("/api/charts")
    def charts() -> Charts:
        try:
            return read_charts()
        except ChartsUnavailable as error:
            raise HTTPException(503, str(error)) from error

    @app.post("/api/kill", dependencies=button)
    def kill(order: Kill) -> View:
        try:
            kill_server(order.server_id)
        except CloudError as error:
            raise HTTPException(409, str(error)) from error
        watcher.look()
        return watcher.view

    @app.put("/api/autopilot", dependencies=button)
    def autopilot(switch: Switch) -> View:
        """Answers only when the switch is done, which takes some seconds."""
        if not switching.acquire(blocking=False):
            raise HTTPException(409, "The autopilot is already being switched")
        try:
            switch_autopilot(switch.on)
        except CloudError as error:
            raise HTTPException(409, str(error)) from error
        finally:
            switching.release()
        watcher.look()
        return watcher.view

    app.mount("/assets", StaticFiles(directory=page / "assets", check_dir=False))
    return app
