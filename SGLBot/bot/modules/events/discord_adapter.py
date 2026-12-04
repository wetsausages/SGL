from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
import discord
from events_service.models import EventError, Forbidden, effective
from events_service.contracts import Actor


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
        cfg = occ['config']
        embed = discord.Embed(title=cfg['name'], description=cfg.get('description', '')[:3000])
        embed.add_field(name='When', value=f"<t:{int(occ['start'])}:F> – <t:{int(occ['end'])}:t>")
        embed.add_field(name='Status', value=occ['state'].replace('_', ' ').title())
        if cfg.get('voice_channel'):
            embed.add_field(name='Voice', value=f"<#{cfg['voice_channel']}>")
        if occ.get('reason'):
            embed.add_field(name='Details', value=occ['reason'][:1000])
        if cfg.get('image'):
            embed.set_image(url=cfg['image'])
        return embed

    async def message(self, key, channel, embed, *, content=None, view=None):
        known = await self.resource(key)
        embed.set_footer(text='SGL Events • ' + key)
        if known:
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

    async def refresh(self):
        events = await self.repo.all()
        for surface in ('main', 'staff'):
            visible = [e for e in events if not e['current']['archived'] and (surface == 'staff' or e['published'])]
            lines = [f"**{e['current']['config']['name']}** · <t:{int(e['current']['start'])}:R> · {e['current']['state']}" for e in visible]
            # Full selection is paginated privately, the shared display is bounded.
            description = '\n'.join(lines)
            if len(description) > 3800:
                description = description[:3700].rsplit('\n', 1)[0] + '\nMore events: use Browse events below.'
            await self.message('board:' + surface, await self.channel(surface + '_board'), discord.Embed(title='SGL Events', description=description or 'No scheduled events.'), view=BoardView(self, surface))
        for event in events:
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
                native = await guild.create_scheduled_event(name=occ['config']['name'], start_time=datetime.fromtimestamp(occ['start'], timezone.utc), end_time=datetime.fromtimestamp(occ['end'], timezone.utc), channel=channel, entity_type=discord.EntityType.voice, privacy_level=discord.PrivacyLevel.guild_only, description=f"Sign up using the SGL bot: {self.config.join_url}\n{marker}")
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
            if event['current']['archived']:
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


class BoardView(discord.ui.View):
    def __init__(self, adapter, surface):
        super().__init__(timeout=None)
        self.adapter, self.surface = adapter, surface
        button = discord.ui.Button(label='Browse events / sign up', custom_id='sgl:events:' + surface)
        button.callback = self.open
        self.add_item(button)

    async def open(self, interaction):
        expected = self.adapter.config.main_guild if self.surface == 'main' else self.adapter.config.staff_guild
        if interaction.guild_id != expected:
            await interaction.response.send_message('Use the SGL server event board.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        events = [e for e in await self.adapter.repo.all() if not e['current']['archived'] and (self.surface == 'staff' or e['published'])]
        await interaction.followup.send('Choose an event.', view=EventPicker(self.adapter, self.surface, str(interaction.user.id), events), ephemeral=True)


class OwnedView(discord.ui.View):
    def __init__(self, user):
        super().__init__(timeout=300)
        self.user = user

    async def interaction_check(self, interaction):
        return str(interaction.user.id) == self.user


class EventPicker(OwnedView):
    def __init__(self, adapter, surface, user, events, page=0):
        super().__init__(user)
        self.adapter, self.surface, self.events, self.page = adapter, surface, events, page
        options = [discord.SelectOption(label=e['current']['config']['name'][:100], value=e['id']) for e in events[page * 25:(page + 1) * 25]]
        if options:
            select = discord.ui.Select(placeholder='Select an event', options=options)
            async def chosen(interaction):
                event = await adapter.repo.get(select.values[0])
                detail = adapter.embed(event['current'])
                roster = event['current']['roster'] or effective(event)
                for item in event['current']['config']['lists']:
                    users = roster.get(item['id'], [])
                    detail.add_field(name=item['name'], value=(', '.join('<@' + u + '>' for u in users) or 'No signups')[:1000], inline=False)
                    if len(detail.fields) >= 25 or len(detail) > 4800:
                        break
                try:
                    await interaction.response.edit_message(content='Choose a signup list.', embed=detail, view=ListPicker(adapter, surface, user, event))
                except discord.HTTPException:
                    await interaction.response.edit_message(content='Choose a signup list.', embed=detail, view=ListPicker(adapter, surface, user, event, include_emoji=False))
            select.callback = chosen
            self.add_item(select)
        for direction, label in ((-1, 'Previous'), (1, 'Next')):
            target = page + direction
            if 0 <= target and target * 25 < len(events):
                button = discord.ui.Button(label=label)
                async def navigate(interaction, target=target):
                    await interaction.response.edit_message(view=EventPicker(adapter, surface, user, events, target))
                button.callback = navigate
                self.add_item(button)


def _partial_emoji(raw):
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return None


class ListPicker(OwnedView):
    def __init__(self, adapter, surface, user, event, *, include_emoji=True):
        super().__init__(user)
        audience = 'public' if surface == 'main' else 'staff'
        lists = [x for x in event['current']['config']['lists'] if x['audience'] == audience]
        manage = discord.ui.Button(label='Manage event')
        async def manage_event(interaction):
            try:
                await adapter.service.authorize(Actor(user, surface))
                await interaction.response.edit_message(content='Event controls (permissions are checked again on confirmation).', view=ManagementView(adapter, surface, user, event))
            except EventError as error:
                await interaction.response.send_message(str(error), ephemeral=True)
        manage.callback = manage_event
        self.add_item(manage)
        if not lists:
            return
        select = discord.ui.Select(placeholder='Choose your duty / interest', options=[discord.SelectOption(label=x['name'], value=x['id'], emoji=_partial_emoji(x.get('emoji')) if include_emoji else None) for x in lists])
        async def chosen(interaction):
            await interaction.response.edit_message(content='Choose commitment and action. Switching lists replaces your current selection when multiple choices are disabled.', view=CommitmentView(adapter, surface, user, event, select.values[0], audience))
        select.callback = chosen
        self.add_item(select)


class CommitmentView(OwnedView):
    def __init__(self, adapter, surface, user, event, list_id, audience):
        super().__init__(user)
        choices = [('Join this occurrence', 'join', False), ('Withdraw this occurrence', 'withdraw', False)]
        if event['config'].get('recurrence', 'none') != 'none':
            if audience == 'public':
                choices = [('Subscribe', 'join', True), ('Stop subscription', 'withdraw', True)]
            else:
                choices += [('Commit every week', 'join', True), ('Stop recurring commitment', 'withdraw', True), ('Skip this occurrence', 'skip', True)]
        for label, action, persistent in choices:
            button = discord.ui.Button(label=label)
            async def run(interaction, action=action, persistent=persistent):
                await interaction.response.defer(ephemeral=True)
                try:
                    await adapter.service.command(Actor(user, surface), event['id'], action,
                        {'list': list_id, 'audience': audience, 'persistent': persistent, 'occurrence': event['current']['id']}, event['revision'], str(interaction.id))
                    await interaction.followup.send('Your signup has been updated.', ephemeral=True)
                except EventError as error:
                    if str(error) == 'Confirm switching your existing commitments':
                        roster = effective(event)
                        names = [x['name'] for x in event['current']['config']['lists'] if x['audience'] == audience and user in roster.get(x['id'], []) and x['id'] != list_id]
                        payload = {'list': list_id, 'audience': audience, 'persistent': persistent, 'occurrence': event['current']['id'], 'confirm_switch': True}
                        await interaction.followup.send('Replace your choices: ' + ', '.join(names) + (' for this occurrence only.' if not persistent else ' for this and future occurrences.'), view=ActionConfirmation(adapter, surface, user, event, action, payload), ephemeral=True)
                    else:
                        await interaction.followup.send(str(error), ephemeral=True)
            button.callback = run
            self.add_item(button)


class ActionConfirmation(OwnedView):
    def __init__(self, adapter, surface, user, event, action, payload):
        super().__init__(user)
        button = discord.ui.Button(label='Confirm ' + action.replace('_', ' '), style=discord.ButtonStyle.primary)
        async def confirm(interaction):
            await interaction.response.defer(ephemeral=True)
            try:
                await adapter.service.command(Actor(user, surface), event['id'], action, payload, event['revision'], str(interaction.id))
                await interaction.followup.send('Saved. Discord updates are queued.', ephemeral=True)
            except EventError as error:
                await interaction.followup.send(str(error), ephemeral=True)
        button.callback = confirm
        self.add_item(button)


class ManagementView(OwnedView):
    def __init__(self, adapter, surface, user, event):
        super().__init__(user)
        for action in ('publish', 'start', 'end', 'cancel', 'end_series'):
            button = discord.ui.Button(label=action.replace('_', ' ').title())
            async def select(interaction, action=action):
                text = {'end_series': 'Stop future occurrences. A running event finishes normally; an upcoming occurrence is cancelled.', 'cancel': 'Cancel this occurrence; it stays visible until its scheduled end.', 'publish': 'Publish now changes visibility only; staffing requirements still apply.'}.get(action, 'Confirm this lifecycle change.')
                await interaction.response.edit_message(content=text, view=ActionConfirmation(adapter, surface, user, event, action, {}))
            button.callback = select
            self.add_item(button)
        button = discord.ui.Button(label='Extend by 30 minutes')
        async def extend(interaction):
            await interaction.response.edit_message(content='Extend the running event by 30 minutes?', view=ActionConfirmation(adapter, surface, user, event, 'extend', {'end': event['current']['end'] + 1800}))
        button.callback = extend
        self.add_item(button)
