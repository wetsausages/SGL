from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.modules.creators.models import CreatorsConfig, TwitchConfig

DEFAULT_DASHBOARD_HEADER_TITLE = "Community Creators"
DEFAULT_DASHBOARD_HEADER_DESCRIPTION = (
    "Linked community creators are listed below. Live creators are shown first, "
    "followed by offline creators. Use the platform links on each card to visit their channels."
)


class CreatorsConfigError(ValueError):
    pass


DEFAULT_CONFIG = CreatorsConfig(
    dashboard_channel_id=0,
    alert_channel_id=None,
    enable_live_alerts=False,
    dashboard_entries_per_message=10,
    dashboard_header_title=DEFAULT_DASHBOARD_HEADER_TITLE,
    dashboard_header_description=DEFAULT_DASHBOARD_HEADER_DESCRIPTION,
    twitch=TwitchConfig(enabled=True, eventsub_transport="webhook"),
)


def load_creators_config(path: Path) -> CreatorsConfig:
    if not path.exists():
        raise CreatorsConfigError(f"Missing creators config: {path}")

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise CreatorsConfigError("creators config must be an object.")

    twitch_data = data.get("twitch", {})
    if not isinstance(twitch_data, dict):
        raise CreatorsConfigError("creators.twitch must be an object.")

    config = CreatorsConfig(
        dashboard_channel_id=_required_int(data, "dashboard_channel_id"),
        alert_channel_id=_optional_nullable_int(data, "alert_channel_id", DEFAULT_CONFIG.alert_channel_id),
        enable_live_alerts=_optional_bool(data, "enable_live_alerts", DEFAULT_CONFIG.enable_live_alerts),
        dashboard_entries_per_message=_optional_int(
            data,
            "dashboard_entries_per_message",
            DEFAULT_CONFIG.dashboard_entries_per_message,
        ),
        dashboard_header_title=_optional_str(
            data,
            "dashboard_header_title",
            DEFAULT_CONFIG.dashboard_header_title,
        ),
        dashboard_header_description=_optional_str(
            data,
            "dashboard_header_description",
            DEFAULT_CONFIG.dashboard_header_description,
        ),
        twitch=TwitchConfig(
            enabled=_optional_bool(twitch_data, "enabled", DEFAULT_CONFIG.twitch.enabled),
            eventsub_transport=_optional_str(
                twitch_data,
                "eventsub_transport",
                DEFAULT_CONFIG.twitch.eventsub_transport,
            ),
        ),
    )
    _validate_config(config)
    return config


def _required_int(data: dict[str, Any], name: str) -> int:
    if name not in data:
        raise CreatorsConfigError(f"creators.{name} is required.")
    return _coerce_int(data[name], name)


def _optional_int(data: dict[str, Any], name: str, default: int) -> int:
    if name not in data:
        return default
    return _coerce_int(data[name], name)


def _optional_nullable_int(data: dict[str, Any], name: str, default: int | None) -> int | None:
    if name not in data or data[name] is None or data[name] == "":
        return default
    return _coerce_int(data[name], name)


def _optional_bool(data: dict[str, Any], name: str, default: bool) -> bool:
    if name not in data:
        return default
    value = data[name]
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    raise CreatorsConfigError(f"creators.{name} must be a boolean.")


def _optional_str(data: dict[str, Any], name: str, default: str) -> str:
    if name not in data:
        return default
    value = data[name]
    if not isinstance(value, str):
        raise CreatorsConfigError(f"creators.{name} must be a string.")
    return value.strip()


def _coerce_int(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CreatorsConfigError(f"creators.{name} must be an integer.") from exc


def _validate_config(config: CreatorsConfig) -> None:
    if config.dashboard_channel_id <= 0:
        raise CreatorsConfigError("creators.dashboard_channel_id must be set to a Discord channel ID.")
    if config.alert_channel_id is not None and config.alert_channel_id <= 0:
        raise CreatorsConfigError("creators.alert_channel_id must be a Discord channel ID when set.")
    if not config.dashboard_header_title:
        raise CreatorsConfigError("creators.dashboard_header_title must not be empty.")
    if not config.dashboard_header_description:
        raise CreatorsConfigError("creators.dashboard_header_description must not be empty.")
    if config.dashboard_entries_per_message < 1 or config.dashboard_entries_per_message > 10:
        raise CreatorsConfigError("creators.dashboard_entries_per_message must be between 1 and 10.")
    if config.twitch.eventsub_transport != "webhook":
        raise CreatorsConfigError("creators.twitch.eventsub_transport is locked to webhook.")