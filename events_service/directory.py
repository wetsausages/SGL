from __future__ import annotations
import json
import os
import time
from pathlib import Path
from events_service.models import Forbidden


def _load_staff_roles() -> dict[str, int]:
    sso_path = Path(os.environ.get('SSO_CONFIG', str(Path(__file__).resolve().parents[1] / 'identity_service' / 'config.json')))
    if not sso_path.exists():
        return {}
    data = json.loads(sso_path.read_text(encoding='utf-8-sig'))
    return {k: int(v) for k, v in data.get('roles', {}).get('staff', {}).items() if v}


class DiscordDirectory:
    """Application-owned role policy over generic Discord facts."""
    def __init__(self, client, config, staff_roles=None):
        self.client,self.config=client,config
        self.staff_roles=_load_staff_roles() if staff_roles is None else staff_roles
        self._member_cache={}
        self._emoji_cache=None
    async def authority(self, user, surface):
        alias='main' if surface=='main' else 'staff'
        fact=await self.client.call('membership',guild=alias,user=str(user))
        if fact['status']=='unknown': raise Forbidden('Discord membership cannot be verified')
        if fact['status']=='absent': return set()
        expected=self.config.main_guild if alias=='main' else self.config.staff_guild
        if str(expected)!=fact['guild_id']: raise Forbidden('Discord guild configuration mismatch')
        scopes={'member'}
        if alias=='staff':
            role_ids={str(r) for r in fact.get('role_ids',())}
            for scope,role_id in self.staff_roles.items():
                if role_id and str(role_id) in role_ids:
                    scopes.add(scope)
        return scopes
    async def voice_channels(self):
        return await self.client.call('voice_channels',guild='main')
    async def text_channels(self):
        out={}
        for alias in ('main','staff'):
            try:
                out[alias]=await self.client.call('text_channels',guild=alias)
            except Exception:
                out[alias]=[]
        return out
    async def emojis(self):
        now=time.time()
        if self._emoji_cache and now-self._emoji_cache[0]<=300:
            return self._emoji_cache[1]
        seen={}
        for alias in ('main','staff'):
            try:
                items=await self.client.call('emojis',guild=alias)
                for item in items:
                    seen.setdefault(item['id'], {**item, 'guild': alias})
            except Exception:
                pass
        result=sorted(seen.values(), key=lambda x: (x['guild'], x['name'].lower()))
        self._emoji_cache=(now, result)
        return result
    async def members(self, users):
        now=time.time()
        clean=[str(u) for u in dict.fromkeys(users) if str(u).isdigit()][:100]
        missing=[u for u in clean if u not in self._member_cache or now-self._member_cache[u][0]>300]
        if missing:
            fetched=await self.client.call('members',guild='staff',users=missing)
            for u in missing:
                if u in fetched: self._member_cache[u]=(now,fetched[u])
        return {u:self._member_cache[u][1] for u in clean if u in self._member_cache}
