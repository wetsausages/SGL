from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


def resolve_config_path(env_var: str = 'ASSETS_CONFIG', default_name: str = 'config.json') -> Path:
    explicit = os.environ.get(env_var)
    if explicit:
        return Path(explicit)
    return Path(__file__).resolve().parent / default_name


@dataclass(frozen=True)
class AssetsConfig:
    origin: str = 'https://staff.sglifers.com'
    host: str = '127.0.0.1'
    port: int = 8085
    database: str = 'assets_service/data/assets.sqlite3'
    storage_dir: str = 'assets_service/data/files'
    max_bytes: int = 8 * 1024 * 1024

    @classmethod
    def load(cls, path: Path) -> 'AssetsConfig':
        raw = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
        value = cls(**raw)
        if value.origin and not value.origin.startswith('https://'):
            raise ValueError('Assets origin must be an HTTPS URL')
        if value.max_bytes <= 0:
            raise ValueError('max_bytes must be positive')
        return value
