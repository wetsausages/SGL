from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from events_service.config import EventsConfig, resolve_config_path
from events_service.database import Database
from events_service.repository import EventRepository
from events_service.service import EventService
from events_service.contracts import Actor
from events_service.web import EventsWeb
from events_service.transport import RPCClient, RPCServer, internal_token
from events_service.models import Forbidden
from events_service.directory import DiscordDirectory


def handlers(service):
    repo = service.repo

    def actor(user, surface):
        if surface not in ('main', 'staff'):
            raise Forbidden('Bot commands require a Discord surface')
        return Actor(str(user), surface)

    async def authorize(user, surface, level='event_staff'):
        await service.authorize(actor(user, surface), level)

    async def command(user, surface, event_id, action, payload, revision, key):
        return await service.command(actor(user, surface), event_id, action, payload, revision, key)

    async def claim_work(now=None):
        return await repo.claim_work(service.clock())

    async def renew_work(key, lease, now=None):
        return await repo.renew_work(key, lease, service.clock())

    return {
        'events': repo.all, 'event': repo.get, 'resource': repo.resource,
        'remember': repo.remember, 'native_resource': repo.native_resource,
        'pending_notices': repo.pending_notices, 'explicit_actors': repo.explicit_actors,
        'claim_work': claim_work, 'renew_work': renew_work, 'finish_work': repo.finish_work,
        'authorize': authorize, 'command': command,
        'settings': lambda: {'channels': dict(service.config.channels), 'join_url': service.config.join_url, 'warning_seconds': service.config.warning_seconds, 'cutoff_seconds': service.config.cutoff_seconds},
        'native_input': service.native_input, 'lose_eligibility': service.lose_eligibility,
    }


def _load_dotenv():
    path = Path(__file__).resolve().parent / '.env'
    if not path.exists():
        return
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def run():
    _load_dotenv()
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger('events_service')
    config_path = resolve_config_path('EVENTS_CONFIG')
    config = EventsConfig.load(config_path)
    token = internal_token()
    discord_api_key = os.environ.get('EVENTS_DISCORD_API_KEY', '')
    if len(discord_api_key) < 32:
        raise RuntimeError('EVENTS_DISCORD_API_KEY is required for generic Discord lookups')
    authority_client = RPCClient(os.environ.get('EVENTS_BOT_URL', 'http://127.0.0.1:8083'), discord_api_key)
    directory = DiscordDirectory(authority_client, config)
    database = Database(Path(os.environ.get('EVENTS_DATABASE', 'events_service/data/events.sqlite3')), logger)
    public = internal = None
    try:
        await database.open()
        repository = EventRepository(database)
        await repository.migrate()
        service = EventService(repository, config, directory.authority, config_path=config_path)
        service.directory = directory
        public = EventsWeb(service)
        internal = RPCServer(handlers(service), token, os.environ.get('EVENTS_INTERNAL_HOST', '127.0.0.1'), int(os.environ.get('EVENTS_INTERNAL_PORT', '8082')))
        await internal.start()
        await public.start()
        while True:
            try:
                await service.tick()
                # Expire leases even when the bot is disconnected.
                await database.execute("UPDATE events_work SET status='uncertain',error='Delivery lease expired' WHERE status='sending' AND lease_until<?", (service.clock(),))
            except Exception:
                logger.exception('Events scheduler failed; retrying next tick')
            await asyncio.sleep(config.interval)
    finally:
        if public:
            await public.close()
        if internal:
            await internal.close()
        await authority_client.close()
        await database.close()


if __name__ == '__main__':
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
