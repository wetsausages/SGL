from __future__ import annotations
import json
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

@dataclass(frozen=True)
class IdentityConfig:
    origin: str = 'https://staff.example.invalid'
    host: str = '127.0.0.1'
    port: int = 8084
    database: str = 'identity_service/data/identity.sqlite3'
    session_seconds: int = 604800
    idle_seconds: int = 86400
    bot_url: str = 'http://127.0.0.1:8083'
    bot_token_env: str = 'IDENTITY_DISCORD_API_KEY'
    roles: dict[str, dict[str, int]] = field(default_factory=dict)
    apps: dict = field(default_factory=lambda: {'events': {'path': '/', 'upstream': 'http://127.0.0.1:8081', 'token_env': 'EVENTS_PROXY_TOKEN'}})

    @classmethod
    def load(cls, path):
        cfg = cls(**json.loads(Path(path).read_text(encoding='utf-8-sig')))
        cfg.validate()
        return cfg

    def validate(self):
        origin = urlsplit(self.origin)
        if origin.scheme != 'https' or not origin.hostname or origin.path or origin.query or origin.fragment or origin.username:
            raise ValueError('Identity origin must be an HTTPS origin without a path')
        if not 60 <= self.idle_seconds <= self.session_seconds <= 2592000:
            raise ValueError('Session durations must satisfy 60 <= idle <= absolute <= 30 days')
        bot = urlsplit(self.bot_url)
        if bot.scheme not in ('http', 'https') or not bot.hostname or bot.username or bot.query or bot.fragment or bot.path not in ('', '/'):
            raise ValueError('Bot URL must be a configured origin')
        if bot.scheme == 'http' and bot.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Unencrypted bot URLs must be loopback')
        for guild_alias, mapping in self.roles.items():
            if guild_alias not in ('main', 'staff') or not isinstance(mapping, dict):
                raise ValueError('roles must be grouped under main or staff guild aliases')
            for scope, role_id in mapping.items():
                if not scope or ',' in scope or type(role_id) is not int or role_id < 0:
                    raise ValueError('Role mappings must map non-empty scope names to non-negative integer role IDs')
        paths=set()
        for name, app in self.apps.items():
            path=app['path']; upstream=urlsplit(app['upstream'])
            req_scopes = app.get('required_scopes')
            if req_scopes is not None and (not isinstance(req_scopes, list) or any(not isinstance(s, str) or not s.strip() or ',' in s for s in req_scopes)):
                raise ValueError('App required_scopes must be a list of non-empty scope names')
            pub_prefixes = app.get('public_prefixes')
            if pub_prefixes is not None and (not isinstance(pub_prefixes, list) or any(not isinstance(p, str) or not p.startswith('/') or '..' in p for p in pub_prefixes)):
                raise ValueError('App public_prefixes must be a list of /-prefixed paths')
            if not path.startswith('/') or not path.endswith('/') or path.startswith(('/auth/', '/_identity/')) or '..' in path or '%' in path or path in paths:
                raise ValueError('App paths must be unique normalized slash-terminated prefixes')
            if upstream.scheme not in ('http','https') or not upstream.hostname or upstream.username or upstream.query or upstream.fragment or upstream.path not in ('','/'):
                raise ValueError('Upstream must be a configured origin')
            if upstream.scheme=='http' and upstream.hostname not in ('127.0.0.1','localhost','::1'):
                raise ValueError('Unencrypted upstreams must be loopback')
            paths.add(path)
