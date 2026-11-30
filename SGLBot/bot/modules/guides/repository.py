from __future__ import annotations

from datetime import UTC, datetime

from bot.bootstrap.database import Database
from bot.modules.guides.models import GuideHubMessage


class GuidesRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def apply_migrations(self) -> None:
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS guide_hub_messages (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

    async def get_hub_message(self, guild_id: int) -> GuideHubMessage | None:
        row = await self.database.fetch_one("SELECT * FROM guide_hub_messages WHERE guild_id = ?", (guild_id,))
        return _row_to_hub_message(row) if row is not None else None

    async def upsert_hub_message(self, *, guild_id: int, channel_id: int, message_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO guide_hub_messages (guild_id, channel_id, message_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, channel_id, message_id),
        )

    async def delete_hub_message(self, guild_id: int) -> None:
        await self.database.execute("DELETE FROM guide_hub_messages WHERE guild_id = ?", (guild_id,))


def _to_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _row_to_hub_message(row) -> GuideHubMessage:
    return GuideHubMessage(
        guild_id=int(row["guild_id"]),
        channel_id=int(row["channel_id"]),
        message_id=int(row["message_id"]),
        updated_at=_to_datetime(str(row["updated_at"])),
    )
