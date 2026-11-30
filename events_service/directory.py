from __future__ import annotations
from events_service.models import Forbidden

class DiscordDirectory:
    """Application-owned role policy over generic Discord facts."""
    def __init__(self, client, config): self.client,self.config=client,config
    async def authority(self, user, surface):
        alias='main' if surface=='main' else 'staff'
        fact=await self.client.call('membership',guild=alias,user=str(user))
        if fact['status']=='unknown': raise Forbidden('Discord membership cannot be verified')
        if fact['status']=='absent': return set()
        expected=self.config.main_guild if alias=='main' else self.config.staff_guild
        if str(expected)!=fact['guild_id']: raise Forbidden('Discord guild configuration mismatch')
        return {'member'}
    async def voice_channels(self):
        return await self.client.call('voice_channels',guild='main')
