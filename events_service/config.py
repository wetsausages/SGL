from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


def resolve_config_path(env_var: str, default_name: str = 'config.json') -> Path:
    explicit = os.environ.get(env_var)
    if explicit:
        return Path(explicit)
    local = Path(__file__).resolve().parent / default_name
    return local


@dataclass(frozen=True)
class EventsConfig:
    main_guild: int = 0
    staff_guild: int = 0
    channels: dict[str, int] = field(default_factory=dict)
    join_url: str = ''
    interval: int = 15
    freshness: int = 900
    max_attempts: int = 5
    warning_seconds: int = 86400
    cutoff_seconds: int = 0
    http_host: str = '127.0.0.1'
    http_port: int = 8081
    origin: str = ''

    @classmethod
    def load(cls, path: Path):
        raw = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
        shared_env = os.environ.get('DISCORD_INTEGRATION_CONFIG')
        if shared_env and Path(shared_env).exists():
            guilds = json.loads(Path(shared_env).read_text(encoding='utf-8-sig')).get('guilds', {})
            for alias in ('main', 'staff'):
                if guilds.get(alias):
                    raw[alias + '_guild'] = guilds[alias]
        value = cls(**raw)
        if value.main_guild or value.staff_guild:
            if not value.main_guild or not value.staff_guild or value.main_guild == value.staff_guild:
                raise ValueError('Events requires distinct main and staff guilds')
        if value.origin and not value.origin.startswith('https://'):
            raise ValueError('Configure the HTTPS platform origin')
        if value.channels or value.join_url:
            for key in ('main_board', 'staff_board', 'announcements', 'archive'):
                if not value.channels.get(key):
                    raise ValueError(f'Missing Events channel: {key}')
            if not value.join_url.startswith('https://'):
                raise ValueError('Configure the HTTPS board/join URL')
        if min(value.interval, value.freshness, value.max_attempts) <= 0:
            raise ValueError('Events timing/retry values must be positive')
        return value

    def save_settings(self, path: Path, *, channels: dict[str, int], join_url: str, warning_seconds: int, cutoff_seconds: int) -> 'EventsConfig':
        raw = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
        raw['channels'] = {k: int(v) for k, v in channels.items()}
        raw['join_url'] = join_url
        raw['warning_seconds'] = int(warning_seconds)
        raw['cutoff_seconds'] = int(cutoff_seconds)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(raw, indent=2) + '\n', encoding='utf-8')
        return type(self).load(path)
