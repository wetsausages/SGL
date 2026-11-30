from __future__ import annotations

from bot.bootstrap.database import Database
from bot.modules.voice_rooms.models import RoomStatus, VoiceRoomAccessRecord, VoiceRoomRecord


class VoiceRoomRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def apply_migrations(self) -> None:
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS voice_rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                text_channel_id INTEGER NULL,
                owner_user_id INTEGER NOT NULL,
                join_code TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('active', 'closed', 'expired', 'deleted')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT NOT NULL,
                empty_since TEXT NULL,
                closed_at TEXT NULL
            )
            """
        )
        await self._add_column_if_missing("voice_rooms", "text_channel_id", "INTEGER NULL")
        await self.database.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_rooms_active_join_code
            ON voice_rooms(guild_id, join_code)
            WHERE status = 'active'
            """
        )
        await self.database.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_rooms_active_owner
            ON voice_rooms(guild_id, owner_user_id)
            WHERE status = 'active'
            """
        )
        await self.database.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_voice_rooms_active_channel
            ON voice_rooms(guild_id, channel_id)
            WHERE status = 'active'
            """
        )
        await self.database.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_voice_rooms_active_text_channel
            ON voice_rooms(guild_id, text_channel_id)
            WHERE status = 'active' AND text_channel_id IS NOT NULL
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS voice_room_whitelist (
                room_id INTEGER NOT NULL REFERENCES voice_rooms(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL,
                added_by_user_id INTEGER NOT NULL,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (room_id, user_id)
            )
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS voice_room_blacklist (
                room_id INTEGER NOT NULL REFERENCES voice_rooms(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL,
                added_by_user_id INTEGER NOT NULL,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (room_id, user_id)
            )
            """
        )

    async def create_room(
        self,
        *,
        guild_id: int,
        channel_id: int,
        text_channel_id: int | None,
        owner_user_id: int,
        join_code: str,
        name: str,
        max_lifetime_minutes: int,
    ) -> int:
        cursor = await self.database.execute(
            """
            INSERT INTO voice_rooms (
                guild_id,
                channel_id,
                text_channel_id,
                owner_user_id,
                join_code,
                name,
                status,
                expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'active', datetime('now', ? || ' minutes'))
            """,
            (guild_id, channel_id, text_channel_id, owner_user_id, join_code, name, max_lifetime_minutes),
        )
        return int(cursor.lastrowid)

    async def get_active_room_by_id(self, room_id: int) -> VoiceRoomRecord | None:
        return await self._fetch_room(
            """
            SELECT * FROM voice_rooms
            WHERE id = ? AND status = 'active'
            """,
            (room_id,),
        )

    async def get_active_room_by_join_code(self, guild_id: int, join_code: str) -> VoiceRoomRecord | None:
        return await self._fetch_room(
            """
            SELECT * FROM voice_rooms
            WHERE guild_id = ? AND join_code = ? AND status = 'active'
            """,
            (guild_id, join_code),
        )

    async def get_active_room_by_owner(self, guild_id: int, owner_user_id: int) -> VoiceRoomRecord | None:
        return await self._fetch_room(
            """
            SELECT * FROM voice_rooms
            WHERE guild_id = ? AND owner_user_id = ? AND status = 'active'
            """,
            (guild_id, owner_user_id),
        )

    async def get_active_room_by_channel(self, guild_id: int, channel_id: int) -> VoiceRoomRecord | None:
        return await self._fetch_room(
            """
            SELECT * FROM voice_rooms
            WHERE guild_id = ? AND channel_id = ? AND status = 'active'
            """,
            (guild_id, channel_id),
        )

    async def get_active_room_by_text_channel(self, guild_id: int, text_channel_id: int) -> VoiceRoomRecord | None:
        return await self._fetch_room(
            """
            SELECT * FROM voice_rooms
            WHERE guild_id = ? AND text_channel_id = ? AND status = 'active'
            """,
            (guild_id, text_channel_id),
        )

    async def update_join_code(self, room_id: int, join_code: str) -> None:
        await self.database.execute(
            """
            UPDATE voice_rooms
            SET join_code = ?
            WHERE id = ? AND status = 'active'
            """,
            (join_code, room_id),
        )

    async def clear_text_channel(self, room_id: int) -> None:
        await self.database.execute(
            """
            UPDATE voice_rooms
            SET text_channel_id = NULL
            WHERE id = ? AND status = 'active'
            """,
            (room_id,),
        )

    async def mark_room_status(self, room_id: int, status: RoomStatus) -> None:
        await self.database.execute(
            """
            UPDATE voice_rooms
            SET status = ?, closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP)
            WHERE id = ? AND status = 'active'
            """,
            (status, room_id),
        )

    async def set_empty_since_now(self, room_id: int) -> None:
        await self.database.execute(
            """
            UPDATE voice_rooms
            SET empty_since = COALESCE(empty_since, CURRENT_TIMESTAMP)
            WHERE id = ? AND status = 'active'
            """,
            (room_id,),
        )

    async def clear_empty_since(self, room_id: int) -> None:
        await self.database.execute(
            """
            UPDATE voice_rooms
            SET empty_since = NULL
            WHERE id = ? AND status = 'active'
            """,
            (room_id,),
        )

    async def add_whitelist_user(self, room_id: int, user_id: int, added_by_user_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO voice_room_whitelist (room_id, user_id, added_by_user_id)
            VALUES (?, ?, ?)
            ON CONFLICT(room_id, user_id) DO UPDATE SET
                added_by_user_id = excluded.added_by_user_id,
                added_at = CURRENT_TIMESTAMP
            """,
            (room_id, user_id, added_by_user_id),
        )

    async def remove_whitelist_user(self, room_id: int, user_id: int) -> None:
        await self.database.execute(
            """
            DELETE FROM voice_room_whitelist
            WHERE room_id = ? AND user_id = ?
            """,
            (room_id, user_id),
        )

    async def add_blacklist_user(self, room_id: int, user_id: int, added_by_user_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO voice_room_blacklist (room_id, user_id, added_by_user_id)
            VALUES (?, ?, ?)
            ON CONFLICT(room_id, user_id) DO UPDATE SET
                added_by_user_id = excluded.added_by_user_id,
                added_at = CURRENT_TIMESTAMP
            """,
            (room_id, user_id, added_by_user_id),
        )

    async def remove_blacklist_user(self, room_id: int, user_id: int) -> None:
        await self.database.execute(
            """
            DELETE FROM voice_room_blacklist
            WHERE room_id = ? AND user_id = ?
            """,
            (room_id, user_id),
        )

    async def is_whitelisted(self, room_id: int, user_id: int) -> bool:
        return await self._access_exists("voice_room_whitelist", room_id, user_id)

    async def is_blacklisted(self, room_id: int, user_id: int) -> bool:
        return await self._access_exists("voice_room_blacklist", room_id, user_id)

    async def find_active_rooms(self) -> list[VoiceRoomRecord]:
        return await self._fetch_rooms(
            """
            SELECT * FROM voice_rooms
            WHERE status = 'active'
            """,
            (),
        )

    async def find_expired_rooms(self) -> list[VoiceRoomRecord]:
        return await self._fetch_rooms(
            """
            SELECT * FROM voice_rooms
            WHERE status = 'active' AND expires_at <= CURRENT_TIMESTAMP
            """,
            (),
        )

    async def find_rooms_empty_past_grace(self, empty_grace_seconds: int) -> list[VoiceRoomRecord]:
        return await self._fetch_rooms(
            """
            SELECT * FROM voice_rooms
            WHERE status = 'active'
              AND empty_since IS NOT NULL
              AND empty_since <= datetime('now', ? || ' seconds')
            """,
            (-empty_grace_seconds,),
        )

    async def delete_historical_closed_rooms(self, retention_days: int) -> None:
        await self.database.execute(
            """
            DELETE FROM voice_rooms
            WHERE status != 'active'
              AND closed_at IS NOT NULL
              AND closed_at <= datetime('now', ? || ' days')
            """,
            (-retention_days,),
        )

    async def get_whitelist(self, room_id: int) -> list[VoiceRoomAccessRecord]:
        return await self._fetch_access_records("voice_room_whitelist", room_id)

    async def get_blacklist(self, room_id: int) -> list[VoiceRoomAccessRecord]:
        return await self._fetch_access_records("voice_room_blacklist", room_id)

    async def _add_column_if_missing(self, table: str, column_name: str, column_definition: str) -> None:
        rows = await self.database.fetch_all(f"PRAGMA table_info({table})")
        if any(str(row["name"]) == column_name for row in rows):
            return
        await self.database.execute(f"ALTER TABLE {table} ADD COLUMN {column_name} {column_definition}")

    async def _access_exists(self, table: str, room_id: int, user_id: int) -> bool:
        row = await self.database.fetch_one(
            f"""
            SELECT 1 FROM {table}
            WHERE room_id = ? AND user_id = ?
            """,
            (room_id, user_id),
        )
        return row is not None

    async def _fetch_room(self, sql: str, parameters: tuple[object, ...]) -> VoiceRoomRecord | None:
        row = await self.database.fetch_one(sql, parameters)
        if row is None:
            return None
        return _row_to_room(row)

    async def _fetch_rooms(self, sql: str, parameters: tuple[object, ...]) -> list[VoiceRoomRecord]:
        rows = await self.database.fetch_all(sql, parameters)
        return [_row_to_room(row) for row in rows]

    async def _fetch_access_records(self, table: str, room_id: int) -> list[VoiceRoomAccessRecord]:
        rows = await self.database.fetch_all(
            f"""
            SELECT room_id, user_id, added_by_user_id, added_at
            FROM {table}
            WHERE room_id = ?
            ORDER BY added_at ASC
            """,
            (room_id,),
        )
        return [
            VoiceRoomAccessRecord(
                room_id=int(row["room_id"]),
                user_id=int(row["user_id"]),
                added_by_user_id=int(row["added_by_user_id"]),
                added_at=str(row["added_at"]),
            )
            for row in rows
        ]


def _row_to_room(row) -> VoiceRoomRecord:
    return VoiceRoomRecord(
        id=int(row["id"]),
        guild_id=int(row["guild_id"]),
        channel_id=int(row["channel_id"]),
        text_channel_id=int(row["text_channel_id"]) if row["text_channel_id"] is not None else None,
        owner_user_id=int(row["owner_user_id"]),
        join_code=str(row["join_code"]),
        name=str(row["name"]),
        status=row["status"],
        created_at=str(row["created_at"]),
        expires_at=str(row["expires_at"]),
        empty_since=str(row["empty_since"]) if row["empty_since"] is not None else None,
        closed_at=str(row["closed_at"]) if row["closed_at"] is not None else None,
    )