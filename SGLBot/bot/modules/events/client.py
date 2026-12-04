from __future__ import annotations

import time
from dataclasses import asdict
from events_service.transport import RPCClient


class RemoteRepository:
    def __init__(self, client):
        self.client = client

    async def all(self):
        return await self.client.call('events')

    async def get(self, event_id):
        return await self.client.call('event', event_id=event_id)

    async def resource(self, key):
        return await self.client.call('resource', key=key)

    async def remember(self, key, remote, data):
        return await self.client.call('remember', key=key, remote=remote, data=data)

    async def native_resource(self, remote):
        return await self.client.call('native_resource', remote=remote)

    async def pending_notices(self, event_id, occurrence):
        return await self.client.call('pending_notices', event_id=event_id, occurrence=occurrence)

    async def explicit_actors(self, event_id, since):
        return await self.client.call('explicit_actors', event_id=event_id, since=since)

    async def claim_work(self, now):
        return await self.client.call('claim_work', now=now)

    async def renew_work(self, key, lease, now):
        return await self.client.call('renew_work', key=key, lease=lease, now=now)

    async def finish_work(self, key, lease, status, due, error=None):
        return await self.client.call('finish_work', key=key, lease=lease, status=status, due=due, error=error)


class RemoteEvents:
    def __init__(self, config, client):
        self.config, self.client = config, client
        self.repo = RemoteRepository(client)
        self.clock = time.time

    async def authorize(self, actor, level='event_staff'):
        return await self.client.call('authorize', user=actor.user, surface=actor.surface, level=level)

    async def command(self, actor, event_id, action, payload, revision, key):
        return await self.client.call('command', user=actor.user, surface=actor.surface, event_id=event_id, action=action, payload=payload, revision=revision, key=key)

    async def native_input(self, event_id, occurrence_id, user, added):
        return await self.client.call('native_input', event_id=event_id, occurrence_id=occurrence_id, user=user, added=added)

    async def lose_eligibility(self, user, audience):
        return await self.client.call('lose_eligibility', user=user, audience=audience)

    async def settings(self):
        return await self.client.call('settings')
