"""Maps domain errors -> HTTP responses in RFC 9457 `application/problem+json`.
Also guarantees callers never see a stack trace."""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.context import current_correlation_id
from app.domain import exceptions as ex

from .auth import AuthError
from .rate_limit import RateLimited

log = logging.getLogger("lockin")
PROBLEM_BASE = "https://lockin.example/problems"

# The ONLY place where domain errors meet HTTP status codes.
STATUS_BY_ERROR: dict[type[ex.DomainError], int] = {
    ex.InvalidCredentials: 401,
    ex.ForbiddenAccess: 403,
    ex.SlotNotFound: 404,
    ex.AppointmentNotFound: 404,
    ex.SlotAlreadyBooked: 409,
    ex.SlotInPast: 409,
    ex.ScheduleConflict: 409,
    ex.BlockUnavailable: 409,
    ex.TooLateToCancel: 409,
    ex.InsufficientCredits: 409,
    ex.InvalidAppointmentState: 409,
    ex.IdempotencyKeyRequired: 400,
    ex.IdempotencyKeyReused: 422,
    ex.ValidationFailure: 422,
    ex.ServiceUnavailable: 503,
}


def problem(request: Request, status: int, code: str, title: str, detail: str,
            headers: dict | None = None, **extra) -> JSONResponse:
    body = {"type": f"{PROBLEM_BASE}/{code.replace('_', '-')}", "title": title,
            "status": status, "code": code, "detail": detail,
            "instance": request.url.path, "correlationId": current_correlation_id(), **extra}
    return JSONResponse(body, status_code=status, media_type="application/problem+json",
                        headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ex.DomainError)
    async def domain_error(request: Request, exc: ex.DomainError):
        return problem(request, STATUS_BY_ERROR.get(type(exc), 400), exc.code, exc.title, exc.message)

    @app.exception_handler(AuthError)
    async def auth_error(request: Request, exc: AuthError):
        return problem(request, 401, "unauthorized", "Authentication required", str(exc),
                       headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(RateLimited)
    async def rate_limited(request: Request, exc: RateLimited):
        return problem(request, 429, "rate_limited", "Too many requests", str(exc),
                       headers={"Retry-After": str(exc.retry_after)})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]}
                  for e in exc.errors()]  # never echo the input (could contain a password)
        for e in exc.errors():
            loc = e["loc"]
            if loc and loc[0] == "header" and str(loc[-1]).lower() == "idempotency-key":
                return problem(request, 400, "idempotency_key_required",
                               "Idempotency-Key header is required",
                               "Send a unique Idempotency-Key header with this request.")
        return problem(request, 422, "validation_error", "Request failed validation",
                       "One or more fields are invalid.", errors=errors)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return problem(request, exc.status_code, code, "HTTP error", str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return problem(request, 500, "internal_error", "Internal server error",
                       "Something went wrong on our side. The error has been logged.")
