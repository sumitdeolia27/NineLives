"""The fake cloud over HTTP. It controls Docker, so every request needs the token."""

import secrets
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ninelives.clouds import CloudError, Notice, Pool, Server, SpotUnavailable
from ninelives.fakecloud.cloud import FakeCloud, NotAllowed, UnknownServer


class Order(BaseModel):
    pool: Pool


class Kill(BaseModel):
    server_id: str
    notice: bool = True
    notice_seconds: int | None = Field(default=None, gt=0)  # Empty: as in ninelives.toml.


class Market(BaseModel):
    spot: bool


class AutoReplace(BaseModel):
    on: bool


def create_app(cloud: FakeCloud, token: str, on_stop: Callable[[], None]) -> FastAPI:
    def check_token(authorization: Annotated[str, Header()] = "") -> None:
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Wrong or missing token")

    # No docs pages: they would be the only pages without the token check.
    app = FastAPI(dependencies=[Depends(check_token)], openapi_url=None)

    @app.exception_handler(CloudError)
    def refuse(_: Request, error: CloudError) -> JSONResponse:
        codes = {UnknownServer: 404, NotAllowed: 403, SpotUnavailable: 503}
        return JSONResponse({"detail": str(error)}, codes.get(type(error), 500))

    @app.get("/servers")
    def list_servers() -> list[Server]:
        return cloud.list_servers()

    @app.post("/servers", status_code=201)
    def create_server(order: Order) -> dict[str, str]:
        return {"id": cloud.create_server(order.pool)}

    @app.delete("/servers/{server_id}")
    def destroy_server(server_id: str) -> None:
        cloud.destroy_server(server_id)

    @app.get("/notices")
    def read_notices() -> list[Notice]:
        return cloud.read_notices()

    @app.get("/prices")
    def prices() -> dict[Pool, int]:
        return cloud.prices()

    @app.get("/market")
    def read_market() -> Market:
        return Market(spot=cloud.spot_available())

    @app.put("/market")
    def set_market(market: Market) -> Market:
        cloud.spot_on = market.spot
        return market

    @app.get("/auto-replace")
    def read_auto_replace() -> AutoReplace:
        return AutoReplace(on=cloud.auto_replace)

    @app.put("/auto-replace")
    def set_auto_replace(order: AutoReplace) -> None:
        cloud.auto_replace = order.on

    @app.get("/kills")
    def kills() -> int:
        return cloud.kills

    @app.post("/kill")
    def kill(order: Kill) -> Notice | None:
        return cloud.kill(order.server_id, order.notice, order.notice_seconds)

    @app.post("/stop")
    def stop() -> None:
        on_stop()

    return app
