from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import Settings, matches_source_channel
from .database import Database, utc_now
from .models import GuildConfig


def is_question_message(content: str) -> bool:
    return content.rstrip().endswith(("?", "？"))


def parse_library_query(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    category: str | None = None
    search_parts: list[str] = []
    for part in value.split():
        if category is None and part.casefold().startswith("cat:"):
            category = part[4:].strip() or None
        else:
            search_parts.append(part)
    search = " ".join(search_parts).strip() or None
    return search, category


class CommunityHelperService:
    def __init__(self, database: Database, settings: Settings) -> None:
        self.database = database
        self.settings = settings

    def guild_config(self, guild_id: int) -> GuildConfig:
        return self.database.get_guild_config(guild_id, self.settings.default_timezone)

    def is_source_channel(self, guild_id: int, channel_id: int, name: str) -> bool:
        config = self.guild_config(guild_id)
        if config.source_channel_ids:
            return channel_id in config.source_channel_ids
        return matches_source_channel(name, self.settings.source_channel_suffixes)

    def validate_timezone(self, name: str) -> str:
        try:
            ZoneInfo(name)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown IANA timezone: {name}") from exc
        return name

    def week_bounds(
        self, guild_id: int, *, now: datetime | None = None
    ) -> tuple[datetime, datetime]:
        config = self.guild_config(guild_id)
        timezone = ZoneInfo(config.timezone)
        current = (now or utc_now()).astimezone(timezone)
        start_local = (current - timedelta(days=current.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end_local = start_local + timedelta(days=7)
        return start_local.astimezone(UTC), end_local.astimezone(UTC)
