"""Request-scoped context shared by every layer (stdlib only, no framework imports).

The interface layer sets the correlation id for each HTTP request; the domain stamps it on
outbox messages; the worker restores it when delivering them. One id follows a booking
from the HTTP request, through the database, to the foreign service call and its logs.
"""
from contextvars import ContextVar

correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def current_correlation_id() -> str | None:
    return correlation_id.get()
