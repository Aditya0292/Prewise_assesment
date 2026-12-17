from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.dashboard import router as dashboard_router
from app.db import SCHEMA_REVISION, database_engine
from app.identity import SIMULATED_IDENTITIES
from app.intake import Intake
from app.privacy import storage_unavailable
from app.reviewer import reviewer_router
from app.runtime import new_id, utc_now
from app.settings import Settings
from app.webhooks import Registry, webhook_router


def create_app(
    settings: Settings | None = None,
    engine: Engine | None = None,
    *,
    clock: Callable[[], datetime] = utc_now,
    id_factory: Callable[[], UUID] = new_id,
    registry: Registry | None = None,
) -> FastAPI:
    config = settings if settings is not None else Settings()
    database = engine if engine is not None else database_engine(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            if engine is None:
                database.dispose()

    app = FastAPI(title="NextGen Lead", lifespan=lifespan)
    intake = Intake(database, clock, id_factory)
    app.include_router(
        webhook_router(
            config, intake, SIMULATED_IDENTITIES if registry is None else registry
        )
    )
    app.include_router(reviewer_router(config, database, clock, id_factory))
    app.include_router(dashboard_router)

    @app.exception_handler(SQLAlchemyError)
    def handle_storage_error(
        _request: Request, _error: SQLAlchemyError
    ) -> JSONResponse:
        return storage_unavailable()

    @app.exception_handler(RequestValidationError)
    def handle_invalid_input(
        _request: Request, _error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"error": "invalid_payload", "correlation_id": str(new_id())},
        )

    @app.get("/health")
    def health() -> JSONResponse:
        try:
            with database.connect() as connection:
                revision = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                )
                ready = revision.scalar_one_or_none() == SCHEMA_REVISION
        except SQLAlchemyError:
            ready = False
        return JSONResponse(
            status_code=200 if ready else 503,
            content={
                "status": "ready" if ready else "unavailable",
                "mode": config.mode,
            },
        )

    return app
