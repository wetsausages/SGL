from __future__ import annotations

from bot.bootstrap.database import Database
from bot.modules.creators.models import (
    CreatorDashboardEntry,
    CreatorDashboardMessage,
    CreatorLiveStatus,
    CreatorOAuthState,
    CreatorPlatformAccount,
    CreatorProfile,
    DashboardMessageKind,
    Platform,
)


class CreatorRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def apply_migrations(self) -> None:
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS creator_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                discord_user_id INTEGER NOT NULL,
                display_name TEXT NOT NULL,
                avatar_url TEXT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (guild_id, discord_user_id)
            )
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS creator_platform_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creator_profile_id INTEGER NOT NULL REFERENCES creator_profiles(id) ON DELETE CASCADE,
                platform TEXT NOT NULL CHECK(platform IN ('twitch', 'youtube')),
                platform_user_id TEXT NOT NULL,
                platform_username TEXT NOT NULL,
                channel_url TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (creator_profile_id, platform)
            )
            """
        )
        await self._ensure_platform_accounts_support_youtube()
        await self.database.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_creator_platform_active_user
            ON creator_platform_accounts(platform, platform_user_id)
            WHERE is_active = 1
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS creator_live_status (
                platform_account_id INTEGER PRIMARY KEY REFERENCES creator_platform_accounts(id) ON DELETE CASCADE,
                is_live INTEGER NOT NULL DEFAULT 0,
                title TEXT NULL,
                thumbnail_url TEXT NULL,
                last_alerted_live_session_id TEXT NULL
            )
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS creator_dashboard_messages (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                slot_index INTEGER NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('header', 'creator')),
                message_id INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, channel_id, slot_index)
            )
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS creator_oauth_states (
                state TEXT PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                discord_user_id INTEGER NOT NULL,
                display_name TEXT NOT NULL,
                avatar_url TEXT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT NOT NULL
            )
            """
        )
        await self.database.execute(
            """
            CREATE TABLE IF NOT EXISTS creator_processed_eventsub_messages (
                message_id TEXT PRIMARY KEY,
                processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

    async def _ensure_platform_accounts_support_youtube(self) -> None:
        row = await self.database.fetch_one(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'table' AND name = 'creator_platform_accounts'
            """
        )
        if row is None or "CHECK(platform IN ('twitch'))" not in str(row["sql"]):
            return

        async with self.database._lock:  # Existing SQLite CHECK constraints require a table rebuild.
            connection = self.database.connection
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("ALTER TABLE creator_platform_accounts RENAME TO creator_platform_accounts_old")
            connection.execute(
                """
                CREATE TABLE creator_platform_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    creator_profile_id INTEGER NOT NULL REFERENCES creator_profiles(id) ON DELETE CASCADE,
                    platform TEXT NOT NULL CHECK(platform IN ('twitch', 'youtube')),
                    platform_user_id TEXT NOT NULL,
                    platform_username TEXT NOT NULL,
                    channel_url TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (creator_profile_id, platform)
                )
                """
            )
            connection.execute(
                """
                INSERT INTO creator_platform_accounts (
                    id, creator_profile_id, platform, platform_user_id, platform_username,
                    channel_url, is_active, linked_at, updated_at
                )
                SELECT
                    id, creator_profile_id, platform, platform_user_id, platform_username,
                    channel_url, is_active, linked_at, updated_at
                FROM creator_platform_accounts_old
                """
            )
            connection.execute("DROP TABLE creator_platform_accounts_old")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.commit()

    async def upsert_profile(
        self,
        *,
        guild_id: int,
        discord_user_id: int,
        display_name: str,
        avatar_url: str | None,
    ) -> CreatorProfile:
        await self.database.execute(
            """
            INSERT INTO creator_profiles (guild_id, discord_user_id, display_name, avatar_url)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, discord_user_id) DO UPDATE SET
                display_name = excluded.display_name,
                avatar_url = excluded.avatar_url,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, discord_user_id, display_name, avatar_url),
        )
        profile = await self.get_profile(guild_id, discord_user_id)
        if profile is None:
            raise RuntimeError("Creator profile upsert did not return a profile.")
        return profile

    async def get_profile(self, guild_id: int, discord_user_id: int) -> CreatorProfile | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM creator_profiles
            WHERE guild_id = ? AND discord_user_id = ?
            """,
            (guild_id, discord_user_id),
        )
        return _row_to_profile(row) if row is not None else None

    async def update_profile(
        self,
        *,
        guild_id: int,
        discord_user_id: int,
        display_name: str,
        avatar_url: str | None,
    ) -> CreatorProfile | None:
        await self.database.execute(
            """
            UPDATE creator_profiles
            SET display_name = ?, avatar_url = ?, updated_at = CURRENT_TIMESTAMP
            WHERE guild_id = ? AND discord_user_id = ?
            """,
            (display_name, avatar_url, guild_id, discord_user_id),
        )
        return await self.get_profile(guild_id, discord_user_id)

    async def upsert_platform_account(
        self,
        *,
        creator_profile_id: int,
        platform: Platform,
        platform_user_id: str,
        platform_username: str,
        channel_url: str,
    ) -> CreatorPlatformAccount:
        await self.database.execute(
            """
            INSERT INTO creator_platform_accounts (
                creator_profile_id, platform, platform_user_id, platform_username, channel_url, is_active
            )
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(creator_profile_id, platform) DO UPDATE SET
                platform_user_id = excluded.platform_user_id,
                platform_username = excluded.platform_username,
                channel_url = excluded.channel_url,
                is_active = 1,
                updated_at = CURRENT_TIMESTAMP
            """,
            (creator_profile_id, platform, platform_user_id, platform_username, channel_url),
        )
        account = await self.get_platform_account_by_profile(creator_profile_id, platform)
        if account is None:
            raise RuntimeError("Creator platform account upsert did not return an account.")
        if platform == "twitch":
            await self.ensure_live_status(account.id)
        return account

    async def update_platform_username(
        self,
        *,
        creator_profile_id: int,
        platform: Platform,
        platform_username: str,
    ) -> None:
        await self.database.execute(
            """
            UPDATE creator_platform_accounts
            SET platform_username = ?, updated_at = CURRENT_TIMESTAMP
            WHERE creator_profile_id = ? AND platform = ? AND is_active = 1
            """,
            (platform_username, creator_profile_id, platform),
        )

    async def get_platform_account_by_profile(self, creator_profile_id: int, platform: Platform) -> CreatorPlatformAccount | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM creator_platform_accounts
            WHERE creator_profile_id = ? AND platform = ?
            """,
            (creator_profile_id, platform),
        )
        return _row_to_account(row) if row is not None else None

    async def get_active_platform_account(self, platform: Platform, platform_user_id: str) -> CreatorPlatformAccount | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM creator_platform_accounts
            WHERE platform = ? AND platform_user_id = ? AND is_active = 1
            """,
            (platform, platform_user_id),
        )
        return _row_to_account(row) if row is not None else None

    async def list_active_platform_accounts(self, platform: Platform | None = None) -> list[CreatorPlatformAccount]:
        if platform is None:
            rows = await self.database.fetch_all(
                """
                SELECT * FROM creator_platform_accounts
                WHERE is_active = 1
                ORDER BY platform ASC, platform_username ASC
                """,
                (),
            )
        else:
            rows = await self.database.fetch_all(
                """
                SELECT * FROM creator_platform_accounts
                WHERE is_active = 1 AND platform = ?
                ORDER BY platform_username ASC
                """,
                (platform,),
            )
        return [_row_to_account(row) for row in rows]

    async def deactivate_platform_account(self, creator_profile_id: int, platform: Platform) -> None:
        await self.database.execute(
            """
            UPDATE creator_platform_accounts
            SET is_active = 0, updated_at = CURRENT_TIMESTAMP
            WHERE creator_profile_id = ? AND platform = ?
            """,
            (creator_profile_id, platform),
        )

    async def ensure_live_status(self, platform_account_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO creator_live_status (platform_account_id, is_live)
            VALUES (?, 0)
            ON CONFLICT(platform_account_id) DO NOTHING
            """,
            (platform_account_id,),
        )

    async def get_live_status(self, platform_account_id: int) -> CreatorLiveStatus | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM creator_live_status
            WHERE platform_account_id = ?
            """,
            (platform_account_id,),
        )
        return _row_to_live_status(row) if row is not None else None

    async def mark_live(self, *, platform_account_id: int, title: str | None, thumbnail_url: str | None) -> CreatorLiveStatus:
        await self.database.execute(
            """
            UPDATE creator_live_status
            SET is_live = 1, title = ?, thumbnail_url = ?
            WHERE platform_account_id = ?
            """,
            (title, thumbnail_url, platform_account_id),
        )
        status = await self.get_live_status(platform_account_id)
        if status is None:
            raise RuntimeError("Creator live status update did not return a row.")
        return status

    async def mark_offline(self, platform_account_id: int) -> CreatorLiveStatus:
        await self.database.execute(
            """
            UPDATE creator_live_status
            SET is_live = 0, title = NULL, thumbnail_url = NULL
            WHERE platform_account_id = ?
            """,
            (platform_account_id,),
        )
        status = await self.get_live_status(platform_account_id)
        if status is None:
            raise RuntimeError("Creator live status update did not return a row.")
        return status

    async def mark_live_alerted(self, *, platform_account_id: int, live_session_id: str) -> None:
        await self.database.execute(
            """
            UPDATE creator_live_status
            SET last_alerted_live_session_id = ?
            WHERE platform_account_id = ?
            """,
            (live_session_id, platform_account_id),
        )

    async def list_dashboard_entries(self, guild_id: int) -> list[CreatorDashboardEntry]:
        rows = await self.database.fetch_all(
            """
            SELECT
                p.id AS profile_id, p.guild_id, p.discord_user_id, p.display_name, p.avatar_url,
                p.created_at AS profile_created_at, p.updated_at AS profile_updated_at,
                a.id AS account_id, a.creator_profile_id, a.platform, a.platform_user_id,
                a.platform_username, a.channel_url, a.is_active, a.linked_at,
                a.updated_at AS account_updated_at,
                s.platform_account_id, s.is_live, s.title, s.thumbnail_url, s.last_alerted_live_session_id
            FROM creator_profiles p
            JOIN creator_platform_accounts a ON a.creator_profile_id = p.id AND a.is_active = 1
            LEFT JOIN creator_live_status s ON s.platform_account_id = a.id AND a.platform = 'twitch'
            WHERE p.guild_id = ?
            ORDER BY COALESCE(s.is_live, 0) DESC, LOWER(p.display_name) ASC, p.discord_user_id ASC, a.platform ASC
            """,
            (guild_id,),
        )
        entries: dict[int, CreatorDashboardEntry] = {}
        for row in rows:
            partial = _row_to_dashboard_entry(row)
            existing = entries.get(partial.profile.id)
            if existing is None:
                entries[partial.profile.id] = partial
                continue
            entries[partial.profile.id] = CreatorDashboardEntry(
                profile=existing.profile,
                accounts=(*existing.accounts, *partial.accounts),
                live_status=existing.live_status or partial.live_status,
            )
        return list(entries.values())

    async def upsert_dashboard_message(self, *, guild_id: int, channel_id: int, slot_index: int, kind: DashboardMessageKind, message_id: int) -> None:
        await self.database.execute(
            """
            INSERT INTO creator_dashboard_messages (guild_id, channel_id, slot_index, kind, message_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, channel_id, slot_index) DO UPDATE SET
                kind = excluded.kind,
                message_id = excluded.message_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, channel_id, slot_index, kind, message_id),
        )

    async def get_dashboard_message(self, guild_id: int, channel_id: int, slot_index: int) -> CreatorDashboardMessage | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM creator_dashboard_messages
            WHERE guild_id = ? AND channel_id = ? AND slot_index = ?
            """,
            (guild_id, channel_id, slot_index),
        )
        return _row_to_dashboard_message(row) if row is not None else None

    async def list_dashboard_messages(self, guild_id: int, channel_id: int) -> list[CreatorDashboardMessage]:
        rows = await self.database.fetch_all(
            """
            SELECT * FROM creator_dashboard_messages
            WHERE guild_id = ? AND channel_id = ?
            ORDER BY slot_index ASC
            """,
            (guild_id, channel_id),
        )
        return [_row_to_dashboard_message(row) for row in rows]

    async def delete_dashboard_message_record(self, guild_id: int, channel_id: int, slot_index: int) -> None:
        await self.database.execute(
            """
            DELETE FROM creator_dashboard_messages
            WHERE guild_id = ? AND channel_id = ? AND slot_index = ?
            """,
            (guild_id, channel_id, slot_index),
        )

    async def create_oauth_state(self, *, state: str, guild_id: int, discord_user_id: int, display_name: str, avatar_url: str | None, ttl_seconds: int) -> None:
        await self.database.execute(
            """
            INSERT INTO creator_oauth_states (state, guild_id, discord_user_id, display_name, avatar_url, expires_at)
            VALUES (?, ?, ?, ?, ?, datetime('now', ? || ' seconds'))
            """,
            (state, guild_id, discord_user_id, display_name, avatar_url, ttl_seconds),
        )

    async def consume_oauth_state(self, state: str) -> CreatorOAuthState | None:
        row = await self.database.fetch_one(
            """
            SELECT * FROM creator_oauth_states
            WHERE state = ? AND expires_at > CURRENT_TIMESTAMP
            """,
            (state,),
        )
        await self.database.execute("DELETE FROM creator_oauth_states WHERE state = ?", (state,))
        return _row_to_oauth_state(row) if row is not None else None

    async def delete_expired_oauth_states(self) -> None:
        await self.database.execute("DELETE FROM creator_oauth_states WHERE expires_at <= CURRENT_TIMESTAMP")

    async def add_processed_eventsub_message(self, message_id: str) -> bool:
        cursor = await self.database.execute(
            """
            INSERT OR IGNORE INTO creator_processed_eventsub_messages (message_id)
            VALUES (?)
            """,
            (message_id,),
        )
        return cursor.rowcount > 0

    async def delete_old_processed_eventsub_messages(self, retention_days: int = 7) -> None:
        await self.database.execute(
            """
            DELETE FROM creator_processed_eventsub_messages
            WHERE processed_at <= datetime('now', ? || ' days')
            """,
            (-retention_days,),
        )


def _row_to_profile(row) -> CreatorProfile:
    return CreatorProfile(
        id=int(row["id"]),
        guild_id=int(row["guild_id"]),
        discord_user_id=int(row["discord_user_id"]),
        display_name=str(row["display_name"]),
        avatar_url=str(row["avatar_url"]) if row["avatar_url"] is not None else None,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_account(row) -> CreatorPlatformAccount:
    return CreatorPlatformAccount(
        id=int(row["id"]),
        creator_profile_id=int(row["creator_profile_id"]),
        platform=row["platform"],
        platform_user_id=str(row["platform_user_id"]),
        platform_username=str(row["platform_username"]),
        channel_url=str(row["channel_url"]),
        is_active=bool(row["is_active"]),
        linked_at=str(row["linked_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_live_status(row) -> CreatorLiveStatus:
    return CreatorLiveStatus(
        platform_account_id=int(row["platform_account_id"]),
        is_live=bool(row["is_live"]),
        title=str(row["title"]) if row["title"] is not None else None,
        thumbnail_url=str(row["thumbnail_url"]) if row["thumbnail_url"] is not None else None,
        last_alerted_live_session_id=(str(row["last_alerted_live_session_id"]) if row["last_alerted_live_session_id"] is not None else None),
    )


def _row_to_dashboard_message(row) -> CreatorDashboardMessage:
    return CreatorDashboardMessage(
        guild_id=int(row["guild_id"]),
        channel_id=int(row["channel_id"]),
        slot_index=int(row["slot_index"]),
        kind=row["kind"],
        message_id=int(row["message_id"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_oauth_state(row) -> CreatorOAuthState:
    return CreatorOAuthState(
        state=str(row["state"]),
        guild_id=int(row["guild_id"]),
        discord_user_id=int(row["discord_user_id"]),
        display_name=str(row["display_name"]),
        avatar_url=str(row["avatar_url"]) if row["avatar_url"] is not None else None,
        created_at=str(row["created_at"]),
        expires_at=str(row["expires_at"]),
    )


def _row_to_dashboard_entry(row) -> CreatorDashboardEntry:
    profile = CreatorProfile(
        id=int(row["profile_id"]),
        guild_id=int(row["guild_id"]),
        discord_user_id=int(row["discord_user_id"]),
        display_name=str(row["display_name"]),
        avatar_url=str(row["avatar_url"]) if row["avatar_url"] is not None else None,
        created_at=str(row["profile_created_at"]),
        updated_at=str(row["profile_updated_at"]),
    )
    account = CreatorPlatformAccount(
        id=int(row["account_id"]),
        creator_profile_id=int(row["creator_profile_id"]),
        platform=row["platform"],
        platform_user_id=str(row["platform_user_id"]),
        platform_username=str(row["platform_username"]),
        channel_url=str(row["channel_url"]),
        is_active=bool(row["is_active"]),
        linked_at=str(row["linked_at"]),
        updated_at=str(row["account_updated_at"]),
    )
    live_status = None
    if row["platform_account_id"] is not None:
        live_status = CreatorLiveStatus(
            platform_account_id=int(row["platform_account_id"]),
            is_live=bool(row["is_live"]),
            title=str(row["title"]) if row["title"] is not None else None,
            thumbnail_url=str(row["thumbnail_url"]) if row["thumbnail_url"] is not None else None,
            last_alerted_live_session_id=(str(row["last_alerted_live_session_id"]) if row["last_alerted_live_session_id"] is not None else None),
        )
    return CreatorDashboardEntry(profile=profile, accounts=(account,), live_status=live_status)