from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.modules.server_content.models import ServerContentConfig, StaticImagePostConfig


class ServerContentConfigError(ValueError):
    pass


def load_server_content_config(path: Path) -> ServerContentConfig:
    if not path.exists():
        raise ServerContentConfigError(f"Missing server content config: {path}")

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ServerContentConfigError("server_content config must be an object.")

    config = ServerContentConfig(
        guild_id=_required_int(data, "guild_id"),
        moderator_role_ids=tuple(_coerce_int(value, "moderator_role_ids") for value in data.get("moderator_role_ids", [])),
        introduction=_required_post(data, "introduction"),
        rules=_required_post(data, "rules"),
    )
    _validate_config(config)
    return config


def _required_post(data: dict[str, Any], name: str) -> StaticImagePostConfig:
    raw_post = data.get(name)
    if not isinstance(raw_post, dict):
        raise ServerContentConfigError(f"server_content.{name} must be an object.")

    return StaticImagePostConfig(
        channel_id=_required_int(raw_post, "channel_id", prefix=f"{name}."),
        image_path=_required_path(raw_post, "image_path", prefix=f"{name}."),
    )


def _required_int(data: dict[str, Any], name: str, *, prefix: str = "") -> int:
    if name not in data:
        raise ServerContentConfigError(f"server_content.{prefix}{name} is required.")
    return _coerce_int(data[name], f"{prefix}{name}")


def _required_path(data: dict[str, Any], name: str, *, prefix: str = "") -> Path:
    if name not in data:
        raise ServerContentConfigError(f"server_content.{prefix}{name} is required.")
    value = data[name]
    if not isinstance(value, str) or not value.strip():
        raise ServerContentConfigError(f"server_content.{prefix}{name} must be a non-empty string.")
    return Path(value.strip())


def _coerce_int(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ServerContentConfigError(f"server_content.{name} must be an integer.") from exc


def _validate_config(config: ServerContentConfig) -> None:
    if config.guild_id <= 0:
        raise ServerContentConfigError("server_content.guild_id must be set to a Discord guild ID.")
    if any(role_id <= 0 for role_id in config.moderator_role_ids):
        raise ServerContentConfigError("server_content.moderator_role_ids must contain only Discord role IDs.")
    for name, post in (("introduction", config.introduction), ("rules", config.rules)):
        if post.channel_id <= 0:
            raise ServerContentConfigError(f"server_content.{name}.channel_id must be set to a Discord channel ID.")
