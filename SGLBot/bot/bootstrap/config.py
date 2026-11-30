from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        fallback = Path(__file__).resolve().parents[2] / ".env"
        if not fallback.exists():
            return
        path = fallback

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(name, value)


def _read_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class AppConfig:
    discord_token: str
    config_dir: Path
    database_path: Path
    log_level: str
    enable_member_intent: bool
    main_command_sync_guild_id: int | None
    staff_command_sync_guild_id: int | None
    clear_global_commands_on_guild_sync: bool
    twitch_client_id: str | None
    twitch_client_secret: str | None
    twitch_redirect_uri: str | None
    twitch_eventsub_secret: str | None
    twitch_eventsub_callback_url: str | None
    creator_webhook_host: str
    creator_webhook_port: int
    creator_oauth_callback_path: str
    creator_eventsub_callback_path: str

    @classmethod
    def from_env(cls) -> "AppConfig":
        _load_dotenv()

        discord_token = os.getenv("DISCORD_TOKEN", "").strip()
        if not discord_token:
            raise RuntimeError("DISCORD_TOKEN is required.")

        return cls(
            discord_token=discord_token,
            config_dir=Path(os.getenv("CONFIG_DIR", "config")),
            database_path=Path(os.getenv("DATABASE_PATH", "data/bot.sqlite3")),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            enable_member_intent=_read_bool("ENABLE_MEMBER_INTENT"),
            main_command_sync_guild_id=_read_optional_int("MAIN_COMMAND_SYNC_GUILD_ID"),
            staff_command_sync_guild_id=_read_optional_int("STAFF_COMMAND_SYNC_GUILD_ID"),
            clear_global_commands_on_guild_sync=_read_bool("CLEAR_GLOBAL_COMMANDS_ON_GUILD_SYNC"),
            twitch_client_id=_read_optional_str("TWITCH_CLIENT_ID"),
            twitch_client_secret=_read_optional_str("TWITCH_CLIENT_SECRET"),
            twitch_redirect_uri=_read_optional_str("TWITCH_REDIRECT_URI"),
            twitch_eventsub_secret=_read_optional_str("TWITCH_EVENTSUB_SECRET"),
            twitch_eventsub_callback_url=_read_optional_str("TWITCH_EVENTSUB_CALLBACK_URL"),
            creator_webhook_host=os.getenv("CREATOR_WEBHOOK_HOST", "127.0.0.1").strip(),
            creator_webhook_port=int(os.getenv("CREATOR_WEBHOOK_PORT", "8080")),
            creator_oauth_callback_path=os.getenv("CREATOR_OAUTH_CALLBACK_PATH", "/creator/oauth/twitch/callback").strip(),
            creator_eventsub_callback_path=os.getenv("CREATOR_EVENTSUB_CALLBACK_PATH", "/creator/eventsub/twitch").strip(),
        )


def _read_optional_int(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    return int(value)


def _read_optional_str(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None
