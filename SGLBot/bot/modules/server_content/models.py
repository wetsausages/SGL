from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

StaticPostKey = Literal["introduction", "rules"]


@dataclass(frozen=True, slots=True)
class StaticImagePostConfig:
    channel_id: int
    image_path: Path


@dataclass(frozen=True, slots=True)
class ServerContentConfig:
    guild_id: int
    moderator_role_ids: tuple[int, ...]
    introduction: StaticImagePostConfig
    rules: StaticImagePostConfig


@dataclass(frozen=True, slots=True)
class StaticImagePostRecord:
    guild_id: int
    post_key: StaticPostKey
    channel_id: int
    message_id: int
    updated_at: datetime
