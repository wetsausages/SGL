from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.modules.voice_rooms.models import VoiceRoomConfig


DEFAULT_CONFIG = VoiceRoomConfig(
    category_id=0,
    generated_join_code_length=8,
    create_text_channel=True,
    text_channel_name_suffix="chat",
    max_room_lifetime_minutes=180,
    empty_grace_seconds=60,
    cleanup_interval_seconds=30,
    closed_room_retention_days=30,
)


class VoiceRoomsConfigError(ValueError):
    pass


def load_voice_rooms_config(path: Path) -> VoiceRoomConfig:
    if not path.exists():
        raise VoiceRoomsConfigError(f"Missing voice rooms config: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise VoiceRoomsConfigError("voice_rooms config must be an object.")

    config = VoiceRoomConfig(
        category_id=_required_int(data, "category_id"),
        generated_join_code_length=_optional_int(
            data,
            "generated_join_code_length",
            DEFAULT_CONFIG.generated_join_code_length,
        ),
        create_text_channel=_optional_bool(data, "create_text_channel", DEFAULT_CONFIG.create_text_channel),
        text_channel_name_suffix=_optional_str(
            data,
            "text_channel_name_suffix",
            DEFAULT_CONFIG.text_channel_name_suffix,
        ),
        max_room_lifetime_minutes=_optional_int(
            data,
            "max_room_lifetime_minutes",
            DEFAULT_CONFIG.max_room_lifetime_minutes,
        ),
        empty_grace_seconds=_optional_int(data, "empty_grace_seconds", DEFAULT_CONFIG.empty_grace_seconds),
        cleanup_interval_seconds=_optional_int(
            data,
            "cleanup_interval_seconds",
            DEFAULT_CONFIG.cleanup_interval_seconds,
        ),
        closed_room_retention_days=_optional_int(
            data,
            "closed_room_retention_days",
            DEFAULT_CONFIG.closed_room_retention_days,
        ),
    )
    _validate_config(config)
    return config


def _required_int(data: dict[str, Any], name: str) -> int:
    if name not in data:
        raise VoiceRoomsConfigError(f"voice_rooms.{name} is required.")
    return _coerce_int(data[name], name)


def _optional_int(data: dict[str, Any], name: str, default: int) -> int:
    if name not in data:
        return default
    return _coerce_int(data[name], name)


def _optional_bool(data: dict[str, Any], name: str, default: bool) -> bool:
    if name not in data:
        return default

    value = data[name]
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    raise VoiceRoomsConfigError(f"voice_rooms.{name} must be a boolean.")


def _optional_str(data: dict[str, Any], name: str, default: str) -> str:
    if name not in data:
        return default
    value = data[name]
    if not isinstance(value, str):
        raise VoiceRoomsConfigError(f"voice_rooms.{name} must be a string.")
    return value.strip()


def _coerce_int(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise VoiceRoomsConfigError(f"voice_rooms.{name} must be an integer.") from exc


def _validate_config(config: VoiceRoomConfig) -> None:
    if config.category_id <= 0:
        raise VoiceRoomsConfigError("voice_rooms.category_id must be set to a Discord category ID.")
    if config.generated_join_code_length != 8:
        raise VoiceRoomsConfigError("voice_rooms.generated_join_code_length is locked to 8.")
    if not config.text_channel_name_suffix:
        raise VoiceRoomsConfigError("voice_rooms.text_channel_name_suffix must not be empty.")
    if len(config.text_channel_name_suffix) > 32:
        raise VoiceRoomsConfigError("voice_rooms.text_channel_name_suffix must be 32 characters or fewer.")
    if config.max_room_lifetime_minutes <= 0:
        raise VoiceRoomsConfigError("voice_rooms.max_room_lifetime_minutes must be greater than 0.")
    if config.empty_grace_seconds < 0:
        raise VoiceRoomsConfigError("voice_rooms.empty_grace_seconds must be 0 or greater.")
    if config.cleanup_interval_seconds <= 0:
        raise VoiceRoomsConfigError("voice_rooms.cleanup_interval_seconds must be greater than 0.")
    if config.closed_room_retention_days < 0:
        raise VoiceRoomsConfigError("voice_rooms.closed_room_retention_days must be 0 or greater.")