from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.modules.guides.models import GuidesConfig


class GuidesConfigError(ValueError):
    pass


DEFAULT_CONFIG = GuidesConfig(
    guild_id=0,
    channel_id=0,
    hub_title="Community Bot Guides",
    hub_description="Use the buttons below to view a private guide for each bot system.",
)


def load_guides_config(path: Path) -> GuidesConfig:
    if not path.exists():
        raise GuidesConfigError(f"Missing guides config: {path}")

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise GuidesConfigError("guides config must be an object.")

    config = GuidesConfig(
        guild_id=_required_int(data, "guild_id"),
        channel_id=_required_int(data, "channel_id"),
        hub_title=_optional_str(data, "hub_title", DEFAULT_CONFIG.hub_title),
        hub_description=_optional_str(data, "hub_description", DEFAULT_CONFIG.hub_description),
    )
    _validate_config(config)
    return config


def _required_int(data: dict[str, Any], name: str) -> int:
    if name not in data:
        raise GuidesConfigError(f"guides.{name} is required.")
    return _coerce_int(data[name], name)


def _optional_str(data: dict[str, Any], name: str, default: str) -> str:
    if name not in data:
        return default
    value = data[name]
    if not isinstance(value, str):
        raise GuidesConfigError(f"guides.{name} must be a string.")
    return value.strip()


def _coerce_int(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise GuidesConfigError(f"guides.{name} must be an integer.") from exc


def _validate_config(config: GuidesConfig) -> None:
    if config.guild_id <= 0:
        raise GuidesConfigError("guides.guild_id must be set to a Discord guild ID.")
    if config.channel_id <= 0:
        raise GuidesConfigError("guides.channel_id must be set to a Discord channel ID.")
    if not config.hub_title:
        raise GuidesConfigError("guides.hub_title must not be empty.")
    if not config.hub_description:
        raise GuidesConfigError("guides.hub_description must not be empty.")
