from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo
import discord

from events_service.contracts import Actor
from events_service.models import EventError, effective
from bot.modules.events.embeds import build_detail_embed, visible_events


def _partial_emoji(raw):
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return None


def _event_options(events, surface, start_index=1):
    options = []
    for idx, event in enumerate(events[:25], start_index):
        occ = event['current']
        cfg = occ['config']
        roster = occ['roster'] or effective(event)
        audience = 'public' if surface == 'main' else 'staff'
        count = sum(len(roster.get(x['id'], [])) for x in cfg['lists'] if x['audience'] == audience)
        when = datetime.fromtimestamp(occ['start'], ZoneInfo(cfg.get('zone', 'UTC'))).strftime('%b %d, %I:%M %p').replace(' 0', ' ')
        options.append(discord.SelectOption(
            label=f"{idx}. {cfg['name']}"[:100],
            value=event['id'],
            description=f"{when} · {count} signed up"[:100],
        ))
    return options


async def _send_event_card(adapter, interaction, surface, user, event, *, edit=False, followup=False):
    detail = build_detail_embed(event, surface, adapter.config.origin)
    prompt = 'Click a button below to sign up or withdraw.'
    for include_emoji in (True, False):
        view = ListPicker(adapter, surface, user, event, include_emoji=include_emoji)
        try:
            if followup:
                await interaction.followup.send(prompt, embed=detail, view=view, ephemeral=True)
            elif edit:
                await interaction.response.edit_message(content=prompt, embed=detail, view=view)
            else:
                await interaction.response.send_message(prompt, embed=detail, view=view, ephemeral=True)
            return
        except discord.HTTPException:
            if not include_emoji:
                raise


class BoardView(discord.ui.View):
    def __init__(self, adapter, surface, visible=None):
        super().__init__(timeout=None)
        self.adapter, self.surface = adapter, surface
        options = _event_options(visible, surface) if visible else [discord.SelectOption(label='No active events', value='__none__')]
        select = discord.ui.Select(
            placeholder='Select an event for details & signup…',
            options=options,
            disabled=not visible,
            custom_id='sgl:events:board:' + surface,
        )
        select.callback = self.choose
        self.add_item(select)
        if visible and len(visible) > 25:
            browse = discord.ui.Button(label='Browse all events', custom_id='sgl:events:browse:' + surface)
            browse.callback = self.open
            self.add_item(browse)

    async def choose(self, interaction):
        expected = self.adapter.config.main_guild if self.surface == 'main' else self.adapter.config.staff_guild
        if interaction.guild_id != expected:
            await interaction.response.send_message('Use the SGL server event board.', ephemeral=True)
            return
        event_id = interaction.data['values'][0]
        if event_id == '__none__':
            await interaction.response.defer(ephemeral=True)
            return
        event = await self.adapter.repo.get(event_id)
        if not event or event['current']['archived'] or event['current']['state'] == 'staged':
            await interaction.response.send_message('That event is no longer active.', ephemeral=True)
            return
        await _send_event_card(self.adapter, interaction, self.surface, str(interaction.user.id), event)

    async def open(self, interaction):
        expected = self.adapter.config.main_guild if self.surface == 'main' else self.adapter.config.staff_guild
        if interaction.guild_id != expected:
            await interaction.response.send_message('Use the SGL server event board.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        events = visible_events(await self.adapter.repo.all(), self.surface)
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
        slice_events = events[page * 25:(page + 1) * 25]
        options = _event_options(slice_events, surface, start_index=page * 25 + 1)
        if options:
            select = discord.ui.Select(placeholder='Select an event', options=options)
            async def chosen(interaction):
                event = await adapter.repo.get(select.values[0])
                await _send_event_card(adapter, interaction, surface, user, event, edit=True)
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


class ListPicker(OwnedView):
    def __init__(self, adapter, surface, user, event, *, include_emoji=True):
        super().__init__(user)
        audience = 'public' if surface == 'main' else 'staff'
        occ = event['current']
        lists = [x for x in occ['config']['lists'] if x['audience'] == audience]
        roster = occ['roster'] or effective(event)
        is_rec = event['config'].get('recurrence', 'none') != 'none'
        can_sign = not occ['archived'] and event['series_active'] and (occ['state'] == 'waiting' or is_rec)
        if can_sign:
            for item in lists[:24]:
                users = roster.get(item['id'], [])
                joined = user in users
                count_txt = f"{len(users)}/{item['minimum']}" if item.get('minimum') else str(len(users))
                label = f"{item['name'][:65]} ({count_txt})"
                button = discord.ui.Button(
                    label=label,
                    style=discord.ButtonStyle.success if joined else discord.ButtonStyle.primary,
                    emoji=_partial_emoji(item.get('emoji')) if include_emoji else None,
                )
                async def clicked(interaction, item=item, joined=joined):
                    if audience == 'staff' and is_rec and not item.get('occurrence_only'):
                        await interaction.response.edit_message(
                            content=f"**{item['name']}** — choose your commitment or action:",
                            embed=None,
                            view=CommitmentView(adapter, surface, user, event, item['id'], audience),
                        )
                        return
                    action = 'withdraw' if joined else 'join'
                    persistent = (audience == 'public' and is_rec)
                    payload = {'list': item['id'], 'audience': audience, 'persistent': persistent, 'occurrence': occ['id']}
                    await interaction.response.defer(ephemeral=True)
                    try:
                        updated = await adapter.service.command(Actor(user, surface), event['id'], action, payload, event['revision'], str(interaction.id))
                        detail = build_detail_embed(updated, surface, adapter.config.origin)
                        await interaction.edit_original_response(content='Updated. Click a button to sign up or withdraw.', embed=detail, view=ListPicker(adapter, surface, user, updated, include_emoji=include_emoji))
                    except EventError as error:
                        if str(error) == 'Confirm switching your existing commitments':
                            names = [x['name'] for x in occ['config']['lists'] if x['audience'] == audience and user in roster.get(x['id'], []) and x['id'] != item['id']]
                            switch_payload = {**payload, 'confirm_switch': True}
                            await interaction.followup.send('Replace your choices: ' + ', '.join(names) + (' for this occurrence only.' if not persistent else ' for this and future occurrences.'), view=ActionConfirmation(adapter, surface, user, event, action, switch_payload), ephemeral=True)
                        else:
                            await interaction.followup.send(str(error), ephemeral=True)
                button.callback = clicked
                self.add_item(button)
        if surface == 'staff':
            manage = discord.ui.Button(label='Manage event', style=discord.ButtonStyle.secondary)
            async def manage_event(interaction):
                try:
                    await adapter.service.authorize(Actor(user, surface), 'event_lead')
                    await interaction.response.edit_message(content='Event controls (permissions are checked again on confirmation).', view=ManagementView(adapter, surface, user, event))
                except EventError as error:
                    await interaction.response.send_message(str(error), ephemeral=True)
            manage.callback = manage_event
            self.add_item(manage)


class CommitmentView(OwnedView):
    def __init__(self, adapter, surface, user, event, list_id, audience):
        super().__init__(user)
        choices = [('Join this occurrence', 'join', False), ('Withdraw this occurrence', 'withdraw', False)]
        if event['config'].get('recurrence', 'none') != 'none':
            if audience == 'public':
                choices = [('Subscribe', 'join', True), ('Stop subscription', 'withdraw', True)]
            else:
                choices += [('Recurring commitment', 'join', True), ('Stop recurring commitment', 'withdraw', True), ('Skip this occurrence', 'skip', True)]
        for label, action, persistent in choices:
            button = discord.ui.Button(label=label)
            async def run(interaction, action=action, persistent=persistent):
                await interaction.response.defer(ephemeral=True)
                try:
                    await adapter.service.command(
                        Actor(user, surface), event['id'], action,
                        {'list': list_id, 'audience': audience, 'persistent': persistent, 'occurrence': event['current']['id']},
                        event['revision'], str(interaction.id),
                    )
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
