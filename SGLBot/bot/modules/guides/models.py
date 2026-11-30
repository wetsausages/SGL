from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

GuideTopic = Literal["voice_rooms", "creators"]


@dataclass(frozen=True, slots=True)
class GuidesConfig:
    guild_id: int
    channel_id: int
    hub_title: str
    hub_description: str


@dataclass(frozen=True, slots=True)
class GuideHubMessage:
    guild_id: int
    channel_id: int
    message_id: int
    updated_at: datetime
