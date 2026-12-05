from __future__ import annotations

import asyncio
from contextlib import suppress
import os
import sys
from pathlib import Path
import discord

_repo_root = Path(__file__).resolve().parents[4]
if (_repo_root / 'events_service').is_dir() and str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from events_service.config import EventsConfig, resolve_config_path
from bot.modules.events.client import RemoteEvents
from events_service.transport import RPCClient, internal_token
from bot.modules.events.discord_adapter import DiscordEvents
from bot.modules.events.embeds import is_visible
from bot.modules.events.views import EventCardView



def _load_staff_roles() -> dict[str, int]:
    import json
    sso_path = Path(os.environ.get('SSO_CONFIG', str(_repo_root / 'identity_service' / 'config.json')))
    if not sso_path.exists():
        return {}
    data = json.loads(sso_path.read_text(encoding='utf-8-sig'))
    return {k: int(v) for k, v in data.get('roles', {}).get('staff', {}).items() if v}


class EventsModule:
    name = 'events'

    def __init__(self):
        self.initialized = False
        self.task = None

    def register(self, context):
        config = EventsConfig.load(resolve_config_path('EVENTS_CONFIG'))
        staff_roles = _load_staff_roles()
        context.services.register('events_config', config)
        if not context.bot.intents.members:
            raise RuntimeError('Events requires ENABLE_MEMBER_INTENT for eligibility and notification-role reconciliation')
        token = internal_token()
        client = RPCClient(os.environ.get('EVENTS_BACKEND_URL', 'http://127.0.0.1:8082'), token)
        service = RemoteEvents(config, client)
        repo = service.repo
        adapter = DiscordEvents(context.bot, service, staff_roles)
        context.services.register('events', service)

        async def startup(ctx):
            self.initialized = True

        async def ready(ctx):
            if not self.initialized or self.task and not self.task.done():
                return
            await adapter.validate_resources()
            for event in await repo.all():
                for surface in ('main', 'staff'):
                    if is_visible(event, surface):
                        context.bot.add_view(EventCardView(adapter, surface, event))
            async def loop():
                last_reconcile = 0
                while True:
                    try:
                        if service.clock() - last_reconcile >= 300:
                            await adapter.reconcile()
                            await adapter.refresh()
                            last_reconcile = service.clock()
                        await adapter.work_once()
                    except Exception:
                        ctx.logger.exception('Events worker failed; retrying next tick')
                    await asyncio.sleep(config.interval)
            self.task = asyncio.create_task(loop(), name='events-worker')

        async def shutdown(ctx):
            if self.task:
                self.task.cancel()
                with suppress(asyncio.CancelledError):
                    await self.task
                self.task = None
            await client.close()

        context.modules.add_startup_hook(self.name, startup)
        context.modules.add_ready_hook(self.name, ready)
        context.modules.add_shutdown_hook(self.name, shutdown)

        async def native(payload, added):
            if payload.guild_id != config.main_guild:
                return
            data = await repo.native_resource(payload.event_id)
            if data:
                await service.native_input(data['event'], data['occurrence'], payload.user_id, added)

        async def native_add(ctx, payload):
            await native(payload, True)

        async def native_remove(ctx, payload):
            await native(payload, False)

        async def member_remove(ctx, member):
            if member.guild.id == config.main_guild:
                await service.lose_eligibility(member.id, 'public')
            if member.guild.id == config.staff_guild:
                await service.lose_eligibility(member.id, 'staff')

        async def member_update(ctx, payload):
            before, after = payload
            if after.guild.id == config.staff_guild:
                allowed = {r for r in (staff_roles.get('event_lead'), staff_roles.get('event_staff')) if r}
                if allowed and not allowed.intersection(r.id for r in after.roles):
                    await service.lose_eligibility(after.id, 'staff')

        for name, handler in [('raw_scheduled_event_user_add', native_add), ('raw_scheduled_event_user_remove', native_remove), ('member_remove', member_remove), ('member_update', member_update)]:
            context.events.subscribe(name, handler, module_name=self.name)
