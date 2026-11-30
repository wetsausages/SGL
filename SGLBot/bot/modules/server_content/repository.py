from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

from bot.bootstrap.database import Database
from bot.modules.server_content.models import StaticImagePostRecord, StaticPostKey


class ServerContentRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def apply_migrations(self) -> None:
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS static_image_posts (
                guild_id INTEGER NOT NULL,
                post_key TEXT NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, post_key)
            )
            """
        )

    async def get_post(self, guild_id: int, post_key: StaticPostKey) -> StaticImagePostRecord | None:
        row = await self.database.fetch_one(
            "SELECT * FROM static_image_posts WHERE guild_id = ? AND post_key = ?",
            (guild_id, post_key),
        )
        return _row_to_record(row) if row is not None else None

    async def upsert_post(self, *, guild_id: int, post_key: StaticPostKey, channel_id: int, message_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO static_image_posts (guild_id, post_key, channel_id, message_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, post_key) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, post_key, channel_id, message_id),
        )

    async def delete_post(self, guild_id: int, post_key: StaticPostKey) -> None:
        await self.database.execute(
            "DELETE FROM static_image_posts WHERE guild_id = ? AND post_key = ?",
            (guild_id, post_key),
        )


def _to_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _row_to_record(row) -> StaticImagePostRecord:
    return StaticImagePostRecord(
        guild_id=int(row["guild_id"]),
        post_key=cast(StaticPostKey, str(row["post_key"])),
        channel_id=int(row["channel_id"]),
        message_id=int(row["message_id"]),
        updated_at=_to_datetime(str(row["updated_at"])),
    )
