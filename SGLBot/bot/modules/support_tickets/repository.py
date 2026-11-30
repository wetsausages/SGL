from __future__ import annotations

from datetime import UTC, datetime

from bot.bootstrap.database import Database
from bot.modules.support_tickets.models import SupportTicket, SupportTicketPanelMessage, TicketAccessRecord


class SupportTicketRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def apply_migrations(self) -> None:
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS support_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                reporter_user_id INTEGER NOT NULL,
                reporter_display_name TEXT NOT NULL,
                subject TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('open', 'closed')),
                claimed_by_user_id INTEGER NULL,
                summary_message_id INTEGER NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                closed_at TEXT NULL,
                closed_by_user_id INTEGER NULL,
                close_reason TEXT NULL
            )
            """
        )
        await self._add_column_if_missing("support_tickets", "summary_message_id", "INTEGER NULL")
        await self.database.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_support_tickets_channel
            ON support_tickets(guild_id, channel_id)
            """
        )
        await self.database.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_support_tickets_open_reporter
            ON support_tickets(guild_id, reporter_user_id)
            WHERE status = 'open'
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS support_ticket_panel_messages (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS support_ticket_access (
                ticket_id INTEGER NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL,
                added_by_user_id INTEGER NOT NULL,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ticket_id, user_id)
            )
            """
        )

    async def _add_column_if_missing(self, table_name: str, column_name: str, column_definition: str) -> None:
        rows = await self.database.fetch_all(f"PRAGMA table_info({table_name})")
        if any(str(row["name"]) == column_name for row in rows):
            return
        await self.database.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}")

    async def get_panel_message(self, guild_id: int) -> SupportTicketPanelMessage | None:
        row = await self.database.fetch_one("SELECT * FROM support_ticket_panel_messages WHERE guild_id = ?", (guild_id,))
        return _row_to_panel_message(row) if row is not None else None

    async def upsert_panel_message(self, *, guild_id: int, channel_id: int, message_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO support_ticket_panel_messages (guild_id, channel_id, message_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, channel_id, message_id),
        )

    async def delete_panel_message(self, guild_id: int) -> None:
        await self.database.execute("DELETE FROM support_ticket_panel_messages WHERE guild_id = ?", (guild_id,))

    async def create_ticket(
        self,
        *,
        guild_id: int,
        channel_id: int,
        reporter_user_id: int,
        reporter_display_name: str,
        subject: str,
    ) -> int:
        cursor = await self.database.execute(
            """
            INSERT INTO support_tickets (
                guild_id,
                channel_id,
                reporter_user_id,
                reporter_display_name,
                subject,
                status
            )
            VALUES (?, ?, ?, ?, ?, 'open')
            """,
            (guild_id, channel_id, reporter_user_id, reporter_display_name, subject),
        )
        return int(cursor.lastrowid)

    async def get_ticket(self, ticket_id: int) -> SupportTicket | None:
        row = await self.database.fetch_one("SELECT * FROM support_tickets WHERE id = ?", (ticket_id,))
        return _row_to_ticket(row) if row is not None else None

    async def get_ticket_by_channel(self, guild_id: int, channel_id: int) -> SupportTicket | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM support_tickets
            WHERE guild_id = ? AND channel_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (guild_id, channel_id),
        )
        return _row_to_ticket(row) if row is not None else None

    async def list_open_tickets_for_reporter(self, guild_id: int, reporter_user_id: int) -> list[SupportTicket]:
        rows = await self.database.fetch_all(
            """
            SELECT * FROM support_tickets
            WHERE guild_id = ? AND reporter_user_id = ? AND status = 'open'
            ORDER BY created_at ASC
            """,
            (guild_id, reporter_user_id),
        )
        return [_row_to_ticket(row) for row in rows]

    async def set_ticket_channel(self, ticket_id: int, channel_id: int) -> None:
        await self.database.execute("UPDATE support_tickets SET channel_id = ? WHERE id = ?", (channel_id, ticket_id))

    async def set_summary_message_id(self, ticket_id: int, message_id: int) -> None:
        await self.database.execute("UPDATE support_tickets SET summary_message_id = ? WHERE id = ?", (message_id, ticket_id))

    async def claim_ticket(self, ticket_id: int, user_id: int) -> None:
        await self.database.execute(
            "UPDATE support_tickets SET claimed_by_user_id = ? WHERE id = ? AND status = 'open'",
            (user_id, ticket_id),
        )

    async def close_ticket(self, ticket_id: int, *, closed_by_user_id: int, reason: str | None) -> None:
        await self.database.execute(
            """
            UPDATE support_tickets
            SET status = 'closed', closed_at = CURRENT_TIMESTAMP, closed_by_user_id = ?, close_reason = ?
            WHERE id = ? AND status = 'open'
            """,
            (closed_by_user_id, reason, ticket_id),
        )

    async def add_access_user(self, *, ticket_id: int, user_id: int, added_by_user_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO support_ticket_access (ticket_id, user_id, added_by_user_id)
            VALUES (?, ?, ?)
            ON CONFLICT(ticket_id, user_id) DO UPDATE SET
                added_by_user_id = excluded.added_by_user_id,
                added_at = CURRENT_TIMESTAMP
            """,
            (ticket_id, user_id, added_by_user_id),
        )

    async def remove_access_user(self, *, ticket_id: int, user_id: int) -> None:
        await self.database.execute("DELETE FROM support_ticket_access WHERE ticket_id = ? AND user_id = ?", (ticket_id, user_id))

    async def list_access_users(self, ticket_id: int) -> list[TicketAccessRecord]:
        rows = await self.database.fetch_all(
            """
            SELECT * FROM support_ticket_access
            WHERE ticket_id = ?
            ORDER BY added_at ASC, user_id ASC
            """,
            (ticket_id,),
        )
        return [_row_to_access(row) for row in rows]


def _to_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _row_to_panel_message(row) -> SupportTicketPanelMessage:
    return SupportTicketPanelMessage(
        guild_id=int(row["guild_id"]),
        channel_id=int(row["channel_id"]),
        message_id=int(row["message_id"]),
        updated_at=_to_datetime(str(row["updated_at"])),
    )


def _row_to_ticket(row) -> SupportTicket:
    return SupportTicket(
        id=int(row["id"]),
        guild_id=int(row["guild_id"]),
        channel_id=int(row["channel_id"]),
        reporter_user_id=int(row["reporter_user_id"]),
        reporter_display_name=str(row["reporter_display_name"]),
        subject=str(row["subject"]),
        status=row["status"],
        claimed_by_user_id=int(row["claimed_by_user_id"]) if row["claimed_by_user_id"] is not None else None,
        summary_message_id=int(row["summary_message_id"]) if row["summary_message_id"] is not None else None,
        created_at=_to_datetime(str(row["created_at"])),
        closed_at=_to_datetime(str(row["closed_at"])) if row["closed_at"] is not None else None,
        closed_by_user_id=int(row["closed_by_user_id"]) if row["closed_by_user_id"] is not None else None,
        close_reason=str(row["close_reason"]) if row["close_reason"] is not None else None,
    )


def _row_to_access(row) -> TicketAccessRecord:
    return TicketAccessRecord(
        ticket_id=int(row["ticket_id"]),
        user_id=int(row["user_id"]),
        added_by_user_id=int(row["added_by_user_id"]),
        added_at=_to_datetime(str(row["added_at"])),
    )
