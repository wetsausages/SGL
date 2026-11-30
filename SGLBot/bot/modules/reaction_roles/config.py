from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.modules.reaction_roles.models import (
    EmojiConfig,
    ReactionRoleConfig,
    ReactionRolePanelConfig,
)


class ReactionRolesConfig:
    def __init__(self, panels: dict[int, ReactionRolePanelConfig]) -> None:
        self.panels = panels

    @classmethod
    def load(cls, path: Path) -> "ReactionRolesConfig":
        if not path.exists():
            return cls(panels={})

        data = json.loads(path.read_text(encoding="utf-8"))
        panels_data = data.get("panels", {})
        if not isinstance(panels_data, dict):
            raise ValueError("reaction_roles.panels must be an object.")

        panels: dict[int, ReactionRolePanelConfig] = {}
        for raw_panel_id, raw_panel in panels_data.items():
            panel_id = int(raw_panel_id)
            panels[panel_id] = _parse_panel(panel_id, raw_panel)

        return cls(panels=panels)

    def get_panel(self, panel_id: int) -> ReactionRolePanelConfig | None:
        return self.panels.get(panel_id)

    def find_reaction(
        self,
        *,
        panel_id: int,
        emoji_key: str,
    ) -> ReactionRoleConfig | None:
        panel = self.panels.get(panel_id)
        if panel is None:
            return None

        for reaction in panel.reactions:
            if emoji_config_key(reaction.emoji) == emoji_key:
                return reaction

        return None


def _parse_panel(panel_id: int, raw_panel: Any) -> ReactionRolePanelConfig:
    if not isinstance(raw_panel, dict):
        raise ValueError(f"Panel {panel_id} must be an object.")

    message = raw_panel.get("message", {})
    if not isinstance(message, dict):
        raise ValueError(f"Panel {panel_id}.message must be an object.")

    reactions = raw_panel.get("reactions", [])
    if not isinstance(reactions, list):
        raise ValueError(f"Panel {panel_id}.reactions must be a list.")

    return ReactionRolePanelConfig(
        panel_id=panel_id,
        channel_id=int(raw_panel["channel_id"]),
        color=_parse_color(raw_panel.get("color", "#5865F2"), panel_id),
        image_path=_parse_image_path(raw_panel.get("image_path"), panel_id),
        message_content=str(message.get("content", "")),
        reactions=tuple(_parse_reaction(panel_id, raw_reaction) for raw_reaction in reactions),
    )


def _parse_reaction(panel_id: int, raw_reaction: Any) -> ReactionRoleConfig:
    if not isinstance(raw_reaction, dict):
        raise ValueError(f"Panel {panel_id} reaction entries must be objects.")

    raw_emoji = raw_reaction.get("emoji")
    if not isinstance(raw_emoji, dict):
        raise ValueError(f"Panel {panel_id} reaction {raw_reaction.get('id')} emoji must be an object.")

    return ReactionRoleConfig(
        id=str(raw_reaction["id"]),
        emoji=EmojiConfig(
            type=str(raw_emoji["type"]),
            value=raw_emoji.get("value"),
            id=int(raw_emoji["id"]) if raw_emoji.get("id") is not None else None,
        ),
        role_id=int(raw_reaction["role_id"]),
    )


def emoji_config_key(emoji: EmojiConfig) -> str:
    if emoji.type == "unicode":
        if not emoji.value:
            raise ValueError("Unicode emoji config requires value.")
        return f"unicode:{emoji.value}"

    if emoji.type == "custom":
        if emoji.id is None:
            raise ValueError("Custom emoji config requires id.")
        return f"custom:{emoji.id}"

    raise ValueError(f"Unsupported emoji type: {emoji.type}")


def _parse_color(raw_color: Any, panel_id: int) -> int:
    if isinstance(raw_color, int):
        color = raw_color
    elif isinstance(raw_color, str):
        normalized = raw_color.strip()
        if normalized.startswith("#"):
            normalized = normalized[1:]
        if normalized.lower().startswith("0x"):
            normalized = normalized[2:]
        color = int(normalized, 16)
    else:
        raise ValueError(f"Panel {panel_id}.color must be a hex string or integer.")

    if color < 0 or color > 0xFFFFFF:
        raise ValueError(f"Panel {panel_id}.color must be between #000000 and #FFFFFF.")
    return color

def _parse_image_path(raw_image_path: Any, panel_id: int) -> Path | None:
    if raw_image_path is None:
        return None
    if not isinstance(raw_image_path, str):
        raise ValueError(f"Panel {panel_id}.image_path must be a string.")

    normalized = raw_image_path.strip()
    if not normalized:
        return None
    return Path(normalized)
