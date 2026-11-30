from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.modules.support_tickets.models import SupportTicketsConfig


class SupportTicketsConfigError(ValueError):
    pass


DEFAULT_CONFIG = SupportTicketsConfig(
    guild_id=0,
    category_id=None,
    archived_category_id=None,
    moderator_role_ids=(),
    log_channel_id=None,
    channel_name_prefix="ticket",
    panel_channel_id=None,
    panel_title="Need Help?",
    panel_description="Open a private support ticket and a moderator will follow up when available.",
    panel_button_label="Open Ticket",
)


def load_support_tickets_config(path: Path) -> SupportTicketsConfig:
    if not path.exists():
        raise SupportTicketsConfigError(f"Missing support tickets config: {path}")

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise SupportTicketsConfigError("support_tickets config must be an object.")

    config = SupportTicketsConfig(
        guild_id=_required_int(data, "guild_id"),
        category_id=_optional_nullable_int(data, "category_id", DEFAULT_CONFIG.category_id),
        archived_category_id=_optional_nullable_int(data, "archived_category_id", DEFAULT_CONFIG.archived_category_id),
        moderator_role_ids=tuple(_coerce_int(value, "moderator_role_ids") for value in data.get("moderator_role_ids", [])),
        log_channel_id=_optional_nullable_int(data, "log_channel_id", DEFAULT_CONFIG.log_channel_id),
        channel_name_prefix=_optional_str(data, "channel_name_prefix", DEFAULT_CONFIG.channel_name_prefix),
        panel_channel_id=_optional_nullable_int(data, "panel_channel_id", DEFAULT_CONFIG.panel_channel_id),
        panel_title=_optional_str(data, "panel_title", DEFAULT_CONFIG.panel_title),
        panel_description=_optional_str(data, "panel_description", DEFAULT_CONFIG.panel_description),
        panel_button_label=_optional_str(data, "panel_button_label", DEFAULT_CONFIG.panel_button_label),
    )
    _validate_config(config)
    return config


def _required_int(data: dict[str, Any], name: str) -> int:
    if name not in data:
        raise SupportTicketsConfigError(f"support_tickets.{name} is required.")
    return _coerce_int(data[name], name)


def _optional_nullable_int(data: dict[str, Any], name: str, default: int | None) -> int | None:
    if name not in data or data[name] is None or data[name] == "":
        return default
    return _coerce_int(data[name], name)


def _optional_str(data: dict[str, Any], name: str, default: str) -> str:
    if name not in data:
        return default
    value = data[name]
    if not isinstance(value, str):
        raise SupportTicketsConfigError(f"support_tickets.{name} must be a string.")
    return value.strip()


def _coerce_int(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SupportTicketsConfigError(f"support_tickets.{name} must be an integer.") from exc


def _validate_config(config: SupportTicketsConfig) -> None:
    if config.guild_id <= 0:
        raise SupportTicketsConfigError("support_tickets.guild_id must be set to a Discord guild ID.")
    if config.category_id is not None and config.category_id <= 0:
        raise SupportTicketsConfigError("support_tickets.category_id must be a Discord category ID when set.")
    if config.archived_category_id is not None and config.archived_category_id <= 0:
        raise SupportTicketsConfigError("support_tickets.archived_category_id must be a Discord category ID when set.")
    if config.log_channel_id is not None and config.log_channel_id <= 0:
        raise SupportTicketsConfigError("support_tickets.log_channel_id must be a Discord channel ID when set.")
    if config.panel_channel_id is not None and config.panel_channel_id <= 0:
        raise SupportTicketsConfigError("support_tickets.panel_channel_id must be a Discord channel ID when set.")
    if any(role_id <= 0 for role_id in config.moderator_role_ids):
        raise SupportTicketsConfigError("support_tickets.moderator_role_ids must contain only Discord role IDs.")
    if not config.channel_name_prefix:
        raise SupportTicketsConfigError("support_tickets.channel_name_prefix must not be empty.")
    if not config.panel_title:
        raise SupportTicketsConfigError("support_tickets.panel_title must not be empty.")
    if not config.panel_description:
        raise SupportTicketsConfigError("support_tickets.panel_description must not be empty.")
    if not config.panel_button_label:
        raise SupportTicketsConfigError("support_tickets.panel_button_label must not be empty.")
