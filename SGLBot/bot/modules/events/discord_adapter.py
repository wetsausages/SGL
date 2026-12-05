from __future__ import annotations

import asyncio
from dataclasses import replace
import json
from datetime import datetime, timezone
import aiohttp
import discord
from events_service.models import EventError, Forbidden, effective
from events_service.contracts import Actor
from bot.modules.events.embeds import build_detail_embed, build_event_embed, is_visible, resolve_image_url, visible_events
from bot.modules.events.views import EventCardView


class DiscordEvents:
    def __init__(self, bot, service, staff_roles=None):
        self.bot, self.service = bot, service
        self.config, self.repo = service.config, service.repo
        self.staff_roles = staff_roles or {}

    async def validate_resources(self):
        for name in self.config.channels:
            channel = await self.channel(name)
            guild_id = self.config.staff_guild if name in ('staff_board', 'archive') else self.config.main_guild
            if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild_id:
                raise EventError(f'{name} must be a text channel in its configured guild; archive belongs in the private staff guild')
        staff_roles = {r for r in self.staff_roles.values() if r}
        if staff_roles:
            guild = self.bot.get_guild(self.config.staff_guild)
            existing = {role.id for role in await guild.fetch_roles()}
            if not staff_roles <= existing:
                raise EventError('Configured role is absent from its authority guild')

    async def authority(self, user, surface):
        main = surface == 'main'
        guild = self.bot.get_guild(self.config.main_guild if main else self.config.staff_guild)
        if guild is None:
            raise Forbidden('Authority server unavailable')
        try:
            member = await guild.fetch_member(int(user))
        except discord.NotFound:
            return set()
        except discord.HTTPException:
            raise Forbidden('Cannot verify current server roles; try again') from None
        roles = {r.id for r in member.roles}
        result = {'member'}
        if not main:
            for scope in ('event_staff', 'event_lead', 'admin'):
                role_id = self.staff_roles.get(scope)
                if role_id and role_id in roles:
                    result.add(scope)
        return result

    async def channel(self, name):
        return await self.bot.fetch_channel(self.config.channels[name])

    async def resource(self, key):
        return await self.repo.resource(key)

    async def remember(self, key, remote, **data):
        await self.repo.remember(key, remote, data)

    def embed(self, occ):
        return build_event_embed(occ, self.config.origin)

    async def fetch_cover_bytes(self, occ):
        url = resolve_image_url(self.config.origin, occ['config'].get('image'))
        if not url:
            return None
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200 or not resp.headers.get('Content-Type', '').startswith('image/'):
                        return None
                    data = await resp.read()
                    return data if 0 < len(data) <= 8 * 1024 * 1024 else None
        except Exception:
            return None

    async def message(self, key, channel, embed, *, content=None, view=None):
        known = await self.resource(key)
        embed.set_footer(text='SGL Events • ' + key)
        if known and known.get('remote_id'):
            try:
                message = await channel.fetch_message(int(known['remote_id']))
                await message.edit(content=content, embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
                return message
            except discord.NotFound:
                pass
        # Recover a send accepted by Discord before our response/DB write was lost.
        async for message in channel.history(limit=200):
            if message.author.id == self.bot.user.id and any(e.footer.text == embed.footer.text for e in message.embeds):
                await self.remember(key, message.id, channel=channel.id)
                await message.edit(content=content, embed=embed, view=view)
                return message
        message = await channel.send(content=content, embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
        await self.remember(key, message.id, channel=channel.id)
        return message

    async def delete_message_if_known(self, key, channel):
        known = await self.resource(key)
        if known and known.get('remote_id'):
            try:
                msg = await channel.fetch_message(int(known['remote_id']))
                await msg.delete()
            except discord.NotFound:
                pass
            await self.remember(key, '')

    async def upsert_card(self, surface, event, channel):
        key = f"card:{surface}:{event['id']}"
        detail = build_detail_embed(event, surface, self.config.origin)
        for include_emoji in (True, False):
            view = EventCardView(self, surface, event, include_emoji=include_emoji)
            try:
                return await self.message(key, channel, detail, view=view)
            except discord.HTTPException:
                if not include_emoji:
                    raise

    async def refresh(self):
        if hasattr(self.service, 'settings'):
            try:
                live = await self.service.settings()
                self.config = replace(
                    self.config,
                    channels={k: int(v) for k, v in live['channels'].items()},
                    join_url=live['join_url'],
                    warning_seconds=live['warning_seconds'],
                    cutoff_seconds=live['cutoff_seconds'],
                )
            except Exception:
                pass
        events = await self.repo.all()
        boards = {surface: await self.channel(surface + '_board') for surface in ('main', 'staff')}
        for surface, ch in boards.items():
            await self.delete_message_if_known('board:' + surface, ch)
        for event in events:
            for surface, ch in boards.items():
                if is_visible(event, surface):
                    await self.upsert_card(surface, event, ch)
                else:
                    await self.delete_message_if_known(f"card:{surface}:{event['id']}", ch)
            if event['current']['state'] == 'staged':
                continue
            await self.sync_role(event)
            await self.sync_native(event)
            occ = event['current']
            known = await self.resource(occ['id'] + ':announcement')
            if known:
                await self.message(occ['id'] + ':announcement', await self.channel('announcements'), self.embed(occ), content=self.config.join_url)

    async def sync_role(self, event):
        key = event['id'] + ':role'
        resource = await self.resource(key)
        guild = self.bot.get_guild(self.config.main_guild)
        if not event['published'] or event['current']['archived']:
            return
        roles = await guild.fetch_roles()
        role = next((r for r in roles if resource and str(r.id) == resource['remote_id']), None)
        name = 'SGL event ' + event['id'][:12]
        if role is None:
            role = next((r for r in roles if r.name == name and r.permissions.value == 0), None)
        if role is None:
            role = await guild.create_role(name=name, permissions=discord.Permissions.none(), mentionable=False, reason='Event notifications')
        await self.remember(key, role.id)
        ids = {x['id'] for x in event['config']['lists'] if x['audience'] == 'public'}
        desired = {m['user'] for m in event['members'] if m['active'] and m['list'] in ids and m['scope'] in ('series', event['current']['id'])}
        async for member in guild.fetch_members(limit=None):
            has = any(r.id == role.id for r in member.roles)
            if str(member.id) in desired and not has:
                await member.add_roles(role, reason='Event signup')
            elif str(member.id) not in desired and has:
                await member.remove_roles(role, reason='Event withdrawal')

    async def sync_native(self, event):
        occ = event['current']
        resource = await self.resource(occ['id'] + ':native')
        if not resource:
            return
        guild = self.bot.get_guild(self.config.main_guild)
        try:
            native = await guild.fetch_scheduled_event(int(resource['remote_id']))
        except discord.NotFound:
            return  # Never recreate a natively ended/deleted event.
        if native.status in (discord.EventStatus.completed, discord.EventStatus.cancelled):
            return
        target = {'running': discord.EventStatus.active, 'completed': discord.EventStatus.completed,
                  'cancelled': discord.EventStatus.cancelled}.get(occ['state'])
        if target and native.status != target:
            if native.status == discord.EventStatus.active and target == discord.EventStatus.cancelled:
                target = discord.EventStatus.completed
            await native.edit(status=target)

    async def deliver(self, work):
        event = await self.repo.get(work['event_id'])
        payload = json.loads(work['payload'])
        captured = payload['occurrence']
        occ = next((x for x in event['history'] if x['id'] == captured['id']), event['current'] if event['current']['id'] == captured['id'] else captured)
        kind, key = work['kind'], work['key']
        now = self.service.clock()
        if kind == 'refresh':
            await self.refresh()
        elif kind == 'archive':
            await self.message(occ['id'] + ':archive', await self.channel('archive'), self.embed(occ))
        elif kind == 'announcement':
            if now >= occ['end']:
                return
            ann_channel = await self.channel('announcements')
            message = await self.message(occ['id'] + ':announcement', ann_channel, self.embed(occ), content=self.config.join_url)
            if ann_channel.is_news() and not message.flags.crossposted:
                await message.publish()
        elif kind in ('main_thread', 'staff_thread'):
            if now >= occ['end']:
                return
            resource = await self.resource(occ['id'] + ':' + kind)
            if resource:
                try:
                    await self.bot.fetch_channel(int(resource['remote_id']))
                    return
                except discord.NotFound:
                    pass
            board = await self.channel(kind.replace('_thread', '_board'))
            thread = await board.create_thread(name=occ['config']['name'][:100], type=discord.ChannelType.public_thread)
            await self.remember(occ['id'] + ':' + kind, thread.id)
        elif kind == 'native':
            if now >= occ['start'] or await self.resource(occ['id'] + ':native'):
                return
            guild = self.bot.get_guild(self.config.main_guild)
            marker = 'SGL occurrence ' + occ['id']
            native = next((n for n in await guild.fetch_scheduled_events() if n.description and marker in n.description), None)
            if native is None:
                channel = guild.get_channel(int(occ['config'].get('voice_channel', 0)))
                if not isinstance(channel, discord.VoiceChannel):
                    raise EventError('Configure a main-server voice channel for native events')
                cover = await self.fetch_cover_bytes(occ)
                kwargs = {'image': cover} if cover else {}
                native = await guild.create_scheduled_event(name=occ['config']['name'], start_time=datetime.fromtimestamp(occ['start'], timezone.utc), end_time=datetime.fromtimestamp(occ['end'], timezone.utc), channel=channel, entity_type=discord.EntityType.voice, privacy_level=discord.PrivacyLevel.guild_only, description=f"Sign up using the SGL bot: {self.config.join_url}\n{marker}", **kwargs)
            await self.remember(occ['id'] + ':native', native.id, event=event['id'], occurrence=occ['id'])
        elif kind in ('starting', 'cancelled', 'shortage', 'reminder'):
            if now > payload.get('queued_at', work['due']) + self.config.freshness or now >= occ['end']:
                return
            if kind == 'reminder' and (occ['state'] != 'waiting' or now >= occ['start']):
                return
            if kind == 'starting' and occ['state'] != 'running':
                return
            for surface in ('staff', 'main'):
                if surface == 'main' and (kind == 'shortage' or not event['published']):
                    continue
                thread = await self.resource(occ['id'] + ':' + surface + '_thread')
                if not thread:
                    raise EventError('Notification thread is not ready')
                channel = await self.bot.fetch_channel(int(thread['remote_id']))
                if surface == 'main':
                    role = await self.resource(event['id'] + ':role')
                    if not role:
                        await self.sync_role(event)
                        role = await self.resource(event['id'] + ':role')
                    mentions = '<@&' + role['remote_id'] + '>'
                elif kind == 'shortage':
                    mentions = ' '.join(f'<@&{rid}>' for rid in (self.staff_roles.get('event_staff'), self.staff_roles.get('event_lead')) if rid)
                else:
                    roster = occ['roster'] or effective(event)
                    staff = set().union(*(set(roster.get(x['id'], [])) for x in occ['config']['lists'] if x['audience'] == 'staff'))
                    mentions = ' '.join('<@' + u + '>' for u in sorted(staff))
                # Notice marker allows uncertain delivery reconciliation without another ping.
                marker = key + ':' + surface
                if await self.resource(marker):
                    continue
                async for message in channel.history(limit=100):
                    if message.author.id == self.bot.user.id and message.content.endswith('`' + marker + '`'):
                        await self.remember(marker, message.id)
                        break
                else:
                    message = await channel.send(f"{mentions} {occ['config']['name']}: {kind}.\n`{marker}`", allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True))
                    await self.remember(marker, message.id)
        elif kind == 'cleanup':
            pending = await self.repo.pending_notices(event['id'], occ['id'])
            if pending:
                raise EventError('Waiting for notification attempts before cleanup')
            await self.sync_native({**event, 'current': occ})
            for surface in ('main', 'staff'):
                resource = await self.resource(occ['id'] + ':' + surface + '_thread')
                if resource:
                    try:
                        thread = await self.bot.fetch_channel(int(resource['remote_id']))
                        await thread.edit(archived=True)
                    except discord.NotFound:
                        pass
            if not event['series_active'] and event['current']['archived']:
                resource = await self.resource(event['id'] + ':role')
                if resource:
                    guild = self.bot.get_guild(self.config.main_guild)
                    role = next((r for r in await guild.fetch_roles() if str(r.id) == resource['remote_id']), None)
                    if role:
                        await role.delete(reason='Event closed')
        else:
            raise EventError('Unknown delivery kind')

    async def reconcile(self):
        """Recheck eligibility and native observations after a gateway gap."""
        events = await self.repo.all()
        checked = set()
        for event in events:
            if event['current']['archived'] or event['current']['state'] == 'staged':
                continue
            definitions = {x['id']: x for x in event['current']['config']['lists']}
            for member in event['members']:
                definition = definitions.get(member['list'])
                if not member['active'] or not definition:
                    continue
                audience = definition['audience']
                pair = (member['user'], audience)
                if pair in checked:
                    continue
                checked.add(pair)
                try:
                    roles = await self.authority(member['user'], 'main' if audience == 'public' else 'staff')
                except Forbidden:
                    continue  # Unknown never means departed.
                if ('member' if audience == 'public' else 'event_staff') not in roles and (audience == 'public' or 'event_lead' not in roles):
                    await self.service.lose_eligibility(member['user'], audience)
            occ = event['current']
            resource = await self.resource(occ['id'] + ':native')
            if not resource or occ['state'] != 'waiting':
                continue
            guild = self.bot.get_guild(self.config.main_guild)
            try:
                native = await guild.fetch_scheduled_event(int(resource['remote_id']))
                if native.status in (discord.EventStatus.completed, discord.EventStatus.cancelled):
                    continue
                users = {str(u.id) async for u in native.users(limit=None)}
            except discord.HTTPException:
                continue
            data = json.loads(resource['data'])
            since = data.get('synced_at', 0)
            explicit = await self.repo.explicit_actors(event['id'], since)
            protected = {r['actor'] for r in explicit}
            observed = {key.split(':', 1)[1] for key, value in event['native'].items() if key.startswith(occ['id'] + ':') and value['present']}
            for user in users - observed:
                if user not in protected:
                    await self.service.native_input(event['id'], occ['id'], user, True)
            for user in observed - users:
                if user not in protected:
                    await self.service.native_input(event['id'], occ['id'], user, False)
            # Protected unchanged snapshots must remain protected on subsequent polls.
            # Advance the watermark only when no ambiguous explicit choice was seen.
            if not protected:
                data['synced_at'] = self.service.clock()
                await self.remember(occ['id'] + ':native', resource['remote_id'], **data)

    async def work_once(self):
        now = self.service.clock()
        for _ in range(30):
            row = await self.repo.claim_work(self.service.clock())
            if row is None:
                return
            async def renew():
                while True:
                    await asyncio.sleep(60)
                    await self.repo.renew_work(row['key'], row['lease'], self.service.clock())
            heartbeat = asyncio.create_task(renew())
            try:
                await self.deliver(dict(row))
            except Exception as error:
                status = 'failed' if row['attempts'] + 1 >= self.config.max_attempts else 'pending'
                if isinstance(error, (TimeoutError, OSError)) or isinstance(error, discord.HTTPException) and error.status >= 500:
                    status = 'uncertain'
                await self.repo.finish_work(row['key'], row['lease'], status, self.service.clock() + min(3600, 15 * 2 ** row['attempts']), type(error).__name__ + ': ' + str(error)[:300])
            else:
                await self.repo.finish_work(row['key'], row['lease'], 'sent', self.service.clock())
            finally:
                heartbeat.cancel()
                from contextlib import suppress
                with suppress(asyncio.CancelledError):
                    await heartbeat
