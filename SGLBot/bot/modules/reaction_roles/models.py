from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class EmojiConfig:
    type: str
    value: str | None = None
    id: int | None = None


@dataclass(frozen=True, slots=True)
class ReactionRoleConfig:
    id: str
    emoji: EmojiConfig
    role_id: int


@dataclass(frozen=True, slots=True)
class ReactionRolePanelConfig:
    panel_id: int
    channel_id: int
    color: int
    image_path: Path | None
    message_content: str
    reactions: tuple[ReactionRoleConfig, ...]


@dataclass(frozen=True, slots=True)
class ReactionRolePanelRecord:
    guild_id: int
    panel_id: int
    channel_id: int
    message_id: int

