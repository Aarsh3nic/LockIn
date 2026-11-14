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
    )
