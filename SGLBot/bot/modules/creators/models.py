from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Platform = Literal["twitch", "youtube"]
DashboardMessageKind = Literal["header", "creator"]


@dataclass(frozen=True, slots=True)
class TwitchConfig:
    enabled: bool
    eventsub_transport: str


@dataclass(frozen=True, slots=True)
class CreatorsConfig:
    dashboard_channel_id: int
    alert_channel_id: int | None
    enable_live_alerts: bool
    dashboard_entries_per_message: int
    dashboard_header_title: str
    dashboard_header_description: str
    twitch: TwitchConfig


@dataclass(frozen=True, slots=True)
class CreatorProfile:
    id: int
    guild_id: int
    discord_user_id: int
    display_name: str
    avatar_url: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class CreatorPlatformAccount:
    id: int
    creator_profile_id: int
    platform: Platform
    platform_user_id: str
    platform_username: str
    channel_url: str
    is_active: bool
    linked_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class CreatorLiveStatus:
    platform_account_id: int
    is_live: bool
    title: str | None
    thumbnail_url: str | None
    last_alerted_live_session_id: str | None


@dataclass(frozen=True, slots=True)
class CreatorDashboardMessage:
    guild_id: int
    channel_id: int
    slot_index: int
    kind: DashboardMessageKind
    message_id: int
    updated_at: str


@dataclass(frozen=True, slots=True)
class CreatorDashboardEntry:
    profile: CreatorProfile
    accounts: tuple[CreatorPlatformAccount, ...]
    live_status: CreatorLiveStatus | None


@dataclass(frozen=True, slots=True)
class CreatorOAuthState:
    state: str
    guild_id: int
    discord_user_id: int
    display_name: str
    avatar_url: str | None
    created_at: str
    expires_at: str