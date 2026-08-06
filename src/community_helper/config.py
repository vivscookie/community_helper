from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_SOURCE_SUFFIXES = ("question-desk", "balcao-de-perguntas")


def normalize_channel_name(value: str) -> str:
    """Normalize accents and case while retaining Discord's dash-separated names."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def matches_source_channel(name: str, suffixes: tuple[str, ...]) -> bool:
    normalized = normalize_channel_name(name)
    for suffix in suffixes:
        normalized_suffix = normalize_channel_name(suffix)
        if normalized == normalized_suffix:
            return True
        if normalized.endswith(normalized_suffix):
            prefix = normalized[: -len(normalized_suffix)]
            if prefix and not prefix[-1].isalnum():
                return True
    return False


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    token: str | None
    database_path: Path
    command_prefix: str
    approval_threshold: int
    validation_channel_name: str
    manager_role_name: str
    source_channel_suffixes: tuple[str, ...]
    default_timezone: str
    question_ttl_hours: int
    validation_ttl_hours: int
    category_ttl_hours: int
    rejection_confirmation_seconds: int
    submissions_per_minute: int
    cleanup_interval_seconds: int
    log_level: str

    @classmethod
    def from_env(cls, *, require_token: bool = True) -> Settings:
        token = os.getenv("DISCORD_TOKEN")
        if require_token and not token:
            raise ValueError("DISCORD_TOKEN is required")

        suffixes = tuple(
            part.strip()
            for part in os.getenv(
                "SOURCE_CHANNEL_SUFFIXES", ",".join(DEFAULT_SOURCE_SUFFIXES)
            ).split(",")
            if part.strip()
        )
        if not suffixes:
            raise ValueError("SOURCE_CHANNEL_SUFFIXES must contain at least one name")

        timezone = os.getenv("RANKING_TIMEZONE", "UTC")
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"RANKING_TIMEZONE is not a known IANA timezone: {timezone}") from exc

        return cls(
            token=token,
            database_path=Path(os.getenv("DATABASE_PATH", "data/library.db")),
            command_prefix=os.getenv("COMMAND_PREFIX", "!"),
            approval_threshold=_positive_int("MIN_APPROVALS", 3),
            validation_channel_name=os.getenv("VALIDATION_CHANNEL_NAME", "answer-validation"),
            manager_role_name=os.getenv("COMMUNITY_MANAGER_ROLE_NAME", "Community Manager"),
            source_channel_suffixes=suffixes,
            default_timezone=timezone,
            question_ttl_hours=_positive_int("QUESTION_TTL_HOURS", 24),
            validation_ttl_hours=_positive_int("VALIDATION_TTL_HOURS", 24),
            category_ttl_hours=_positive_int("CATEGORY_TTL_HOURS", 24),
            rejection_confirmation_seconds=_positive_int("REJECTION_CONFIRMATION_SECONDS", 120),
            submissions_per_minute=_positive_int("SUBMISSIONS_PER_MINUTE", 5),
            cleanup_interval_seconds=_positive_int("CLEANUP_INTERVAL_SECONDS", 60),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
