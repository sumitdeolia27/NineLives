"""A stateless web app that says which pod and server answered."""

import asyncio
import os

from fastapi import FastAPI

# Each request takes a moment, so a dying server really has open requests to lose.
WORK_SECONDS = 0.05

app = FastAPI(title="NineLives demo app")


@app.get("/")
async def index() -> dict[str, str]:
    await asyncio.sleep(WORK_SECONDS)
    return {
        "pod": os.environ.get("POD_NAME", "unknown"),
        "server": os.environ.get("NODE_NAME", "unknown"),
    }


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
