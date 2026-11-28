"""Structured (JSON, one object per line) logging for the API and the worker.

    {"ts": "...", "level": "INFO", "logger": "lockin.http", "msg": "request completed",
     "correlation_id": "3f2c...", "method": "POST", "path": "/slots/s_1/appointments",
     "status": 201, "duration_ms": 12.4}

LOG_LEVEL (default INFO) controls verbosity. Request bodies are never logged.
"""
import json
import logging
import os
from datetime import datetime, timezone

from app.context import current_correlation_id

_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None) or current_correlation_id(),
        }
        out.update({k: v for k, v in vars(record).items()
                    if k not in _STANDARD and k not in out and not k.startswith("_")})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)   # server-side only
        return json.dumps(out, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    for noisy in ("uvicorn.access",):           # replaced by our own request log line
        logging.getLogger(noisy).disabled = True
