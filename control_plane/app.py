"""FastAPI application factory and ASGI application for the control plane."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .config import PRODUCT_NAME, VERSION, ControlPlaneConfig
from .database import Database


def _health_payload(
    status: str,
    database_status: str,
    config: ControlPlaneConfig,
) -> dict[str, object]:
    return {
        "status": status,
        "product": PRODUCT_NAME,
        "version": VERSION,
        "database": {
            "status": database_status,
            "path": str(config.database_path),
        },
    }


def create_app(config: ControlPlaneConfig | None = None) -> FastAPI:
    """Build an application without opening the database until startup."""

    settings = ControlPlaneConfig() if config is None else config
    database = Database(settings.database_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        yield

    application = FastAPI(
        title=PRODUCT_NAME,
        version=VERSION,
        lifespan=lifespan,
    )
    application.state.control_plane_config = settings
    application.state.database = database

    @application.get("/health", response_model=None)
    def health() -> JSONResponse:
        try:
            database.check()
        except sqlite3.Error:
            return JSONResponse(
                status_code=503,
                content=_health_payload("unavailable", "unavailable", settings),
            )
        return JSONResponse(content=_health_payload("ok", "ok", settings))

    return application


app = create_app()

__all__ = ["app", "create_app"]
