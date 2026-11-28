"""Configuration comes from environment variables only (no secrets in source).
A local .env file is loaded for convenience; real env vars always win."""
import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()

DEFAULT_DATABASE_URL = "sqlite:///./lockin.db"


def get_database_url() -> str:
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_expire_minutes: int
    seed_password: str
    booking_rate_per_minute: float
    booking_rate_burst: int


@dataclass(frozen=True)
class WorkerSettings:
    database_url: str
    notifier_url: str
    notifier_timeout: float
    max_attempts: int
    base_delay: float
    max_delay: float
    poll_seconds: float


def get_worker_settings() -> WorkerSettings:
    """The outbox worker needs no JWT secret: it never authenticates callers."""
    return WorkerSettings(
        database_url=get_database_url(),
        notifier_url=os.getenv("NOTIFIER_URL", "http://localhost:9000"),
        notifier_timeout=float(os.getenv("NOTIFIER_TIMEOUT_SECONDS", "2")),
        max_attempts=int(os.getenv("NOTIFY_MAX_ATTEMPTS", "5")),
        base_delay=float(os.getenv("NOTIFY_BACKOFF_SECONDS", "2")),
        max_delay=float(os.getenv("NOTIFY_MAX_BACKOFF_SECONDS", "60")),
        poll_seconds=float(os.getenv("WORKER_POLL_SECONDS", "1")),
    )


@lru_cache
def get_settings() -> Settings:
    secret = os.getenv("JWT_SECRET")
    if not secret or len(secret) < 16:
        raise RuntimeError(
            "JWT_SECRET is missing or too short (min 16 chars). "
            "Copy .env.example to .env and set it.")
    return Settings(
        database_url=get_database_url(),
        jwt_secret=secret,
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "60")),
        seed_password=os.getenv("SEED_PASSWORD", "lockin-demo"),
        booking_rate_per_minute=float(os.getenv("BOOKING_RATE_PER_MINUTE", "30")),
        booking_rate_burst=int(os.getenv("BOOKING_RATE_BURST", "10")),
    )
