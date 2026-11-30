from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import discord

RoomStatus = Literal["active", "closed", "expired", "deleted"]


@dataclass(frozen=True, slots=True)
class VoiceRoomConfig:
    category_id: int
    generated_join_code_length: int
    create_text_channel: bool
    text_channel_name_suffix: str
    max_room_lifetime_minutes: int
    empty_grace_seconds: int
    cleanup_interval_seconds: int
    closed_room_retention_days: int


@dataclass(frozen=True, slots=True)
class VoiceRoomRecord:
    id: int
    guild_id: int
    channel_id: int
    text_channel_id: int | None
    owner_user_id: int
    join_code: str
    name: str
    status: RoomStatus
    created_at: str
    expires_at: str
    empty_since: str | None
    closed_at: str | None


@dataclass(frozen=True, slots=True)
class VoiceRoomAccessRecord:
    room_id: int
    user_id: int
    added_by_user_id: int
    added_at: str


@dataclass(frozen=True, slots=True)
class VoiceRoomResult:
    ok: bool
    message: str
    room: VoiceRoomRecord | None = None
    channel: discord.VoiceChannel | None = None
    text_channel: discord.TextChannel | None = None