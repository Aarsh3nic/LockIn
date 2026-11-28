"""Composition root: wires interface + domain + data together and starts the app.
(This is the only module that knows about all three layers.)"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.logging_config import configure_logging
from app.data.database import make_engine, make_session_factory
from app.data.repositories import SqlAlchemyUnitOfWork
from app.domain.services import LockInService
from app.interface.errors import register_error_handlers
from app.interface import openapi as contract
from app.interface.middleware import CorrelationIdMiddleware
from app.interface.rate_limit import TokenBucketLimiter
from app.interface.routes import router

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

DESCRIPTION = """
**LockIn** - Peer academic tutoring session booking API.

* Log in with `POST /auth/login`, then click **Authorize** and paste the `accessToken`.
* State-changing operations require an `Idempotency-Key` header.
* Errors use RFC 9457 `application/problem+json` with a stable `code`.
* Send `X-Correlation-ID` (or get a generated one back) to trace a request through the logs.
* **v1.1 (backward compatible):** optional `blockCount` (1-4) on booking reserves contiguous
  slots atomically; receipts gain `blockCount`, `appointmentIds`, `slotIds`. v1.0 clients are unaffected.
"""


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)

    app = FastAPI(
        title="LockIn API", version="1.1.0", description=DESCRIPTION,
        debug=False,  # never debug in the run configuration
        openapi_tags=[{"name": "auth"}, {"name": "users"}, {"name": "slots"},
                      {"name": "appointments"}, {"name": "health"}],
    )
    app.state.settings = settings
    app.state.service = LockInService(lambda: SqlAlchemyUnitOfWork(session_factory))
    app.state.booking_limiter = TokenBucketLimiter(settings.booking_rate_per_minute,
                                                   settings.booking_rate_burst)

    register_error_handlers(app)
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(router)
    contract.install(app)

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/app/")

    app.mount("/app", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
