from __future__ import annotations

from bot.bootstrap.database import Database
from bot.modules.reaction_roles.models import ReactionRolePanelRecord


class ReactionRoleRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def apply_migrations(self) -> None:
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS reaction_role_panels (
                guild_id INTEGER NOT NULL,
                panel_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                created_by_user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, panel_id)
            )
            """
        )

    async def get_panel(self, guild_id: int, panel_id: int) -> ReactionRolePanelRecord | None:
        row = await self.database.fetch_one(
            """
            SELECT guild_id, panel_id, channel_id, message_id
            FROM reaction_role_panels
            WHERE guild_id = ? AND panel_id = ?
            """,
            (guild_id, panel_id),
        )
        if row is None:
            return None

        return ReactionRolePanelRecord(
            guild_id=int(row["guild_id"]),
            panel_id=int(row["panel_id"]),
            channel_id=int(row["channel_id"]),
            message_id=int(row["message_id"]),
        )

    async def find_panel_by_message(
        self,
        guild_id: int,
        channel_id: int,
        message_id: int,
    ) -> ReactionRolePanelRecord | None:
        row = await self.database.fetch_one(
            """
            SELECT guild_id, panel_id, channel_id, message_id
            FROM reaction_role_panels
            WHERE guild_id = ? AND channel_id = ? AND message_id = ?
            """,
            (guild_id, channel_id, message_id),
        )
        if row is None:
            return None

        return ReactionRolePanelRecord(
            guild_id=int(row["guild_id"]),
            panel_id=int(row["panel_id"]),
            channel_id=int(row["channel_id"]),
            message_id=int(row["message_id"]),
        )

    async def upsert_panel(
        self,
        *,
        guild_id: int,
        panel_id: int,
        channel_id: int,
        message_id: int,
        created_by_user_id: int,
    ) -> None:
        await self.database.execute(
            """
            INSERT INTO reaction_role_panels (
                guild_id,
                panel_id,
                channel_id,
                message_id,
                created_by_user_id
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, panel_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, panel_id, channel_id, message_id, created_by_user_id),
        )
