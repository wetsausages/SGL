from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

TicketStatus = Literal["open", "closed"]


@dataclass(frozen=True, slots=True)
class SupportTicketsConfig:
    guild_id: int
    category_id: int | None
    archived_category_id: int | None
    moderator_role_ids: tuple[int, ...]
    log_channel_id: int | None
    channel_name_prefix: str
    panel_channel_id: int | None
    panel_title: str
    panel_description: str
    panel_button_label: str


@dataclass(frozen=True, slots=True)
class SupportTicket:
    id: int
    guild_id: int
    channel_id: int
    reporter_user_id: int
    reporter_display_name: str
    subject: str
    status: TicketStatus
    claimed_by_user_id: int | None
    summary_message_id: int | None
    created_at: datetime
    closed_at: datetime | None
    closed_by_user_id: int | None
    close_reason: str | None


@dataclass(frozen=True, slots=True)
class TicketAccessRecord:
    ticket_id: int
    user_id: int
    added_by_user_id: int
    added_at: datetime


@dataclass(frozen=True, slots=True)
class SupportTicketPanelMessage:
    guild_id: int
    channel_id: int
    message_id: int
    updated_at: datetime
