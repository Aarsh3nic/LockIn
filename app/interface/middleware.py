"""Correlation-id middleware (pure ASGI).

Reads X-Correlation-ID from the caller (if it is a sane value) or generates one, stores it
in app.context for every layer to use, echoes it in the response header, and writes one
structured log line per request.
"""
import logging
import re
import time
import uuid

from app.context import correlation_id

log = logging.getLogger("lockin.http")
HEADER = b"x-correlation-id"
_SAFE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")   # never trust arbitrary header content in logs


class CorrelationIdMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope["headers"]).get(HEADER, b"").decode("latin-1")
        cid = incoming if _SAFE.match(incoming) else uuid.uuid4().hex
        correlation_id.set(cid)
        started = time.perf_counter()
        status = {"code": 500}

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message["headers"] = [*message.get("headers", []), (HEADER, cid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        finally:
            path = scope.get("path", "")
            if not path.startswith("/health"):          # keep probe noise out of the logs
                log.info("request completed", extra={
                    "method": scope.get("method"), "path": path, "status": status["code"],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1)})
