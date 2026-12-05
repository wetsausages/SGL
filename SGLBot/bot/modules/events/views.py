from __future__ import annotations

import discord

from events_service.contracts import Actor
from events_service.models import EventError, effective
from bot.modules.events.embeds import build_detail_embed


def _partial_emoji(raw):
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return None


class OwnedView(discord.ui.View):
    def __init__(self, user):
        super().__init__(timeout=300)
        self.user = user

    async def interaction_check(self, interaction):
        return str(interaction.user.id) == self.user


class EventCardView(discord.ui.View):
    def __init__(self, adapter, surface, event, *, include_emoji=True):
        super().__init__(timeout=None)
        self.adapter, self.surface = adapter, surface
        audience = 'public' if surface == 'main' else 'staff'
        occ = event['current']
        lists = [x for x in occ['config']['lists'] if x['audience'] == audience]
        roster = occ['roster'] or effective(event)
        is_rec = event['config'].get('recurrence', 'none') != 'none'
        can_sign = not occ['archived'] and event['series_active'] and (occ['state'] == 'waiting' or is_rec)

        if can_sign:
            for item in lists[:24]:
                users = roster.get(item['id'], [])
                count_txt = f"{len(users)}/{item['minimum']}" if item.get('minimum') else str(len(users))
                label = f"{item['name'][:65]} ({count_txt})"
                button = discord.ui.Button(
                    label=label,
                    style=discord.ButtonStyle.primary,
                    emoji=_partial_emoji(item.get('emoji')) if include_emoji else None,
                    custom_id=f"sgl:ev:{surface}:{event['id']}:{item['id']}",
                )

                async def clicked(interaction, item=item, event_id=event['id']):
                    expected = adapter.config.main_guild if surface == 'main' else adapter.config.staff_guild
                    if interaction.guild_id != expected:
                        await interaction.response.send_message('Use the SGL server event board.', ephemeral=True)
                        return
                    latest = await adapter.repo.get(event_id)
                    if not latest or latest['current']['archived']:
                        await interaction.response.send_message('This event is no longer active.', ephemeral=True)
                        return
                    cur_occ = latest['current']
                    cur_rec = latest['config'].get('recurrence', 'none') != 'none'
                    user = str(interaction.user.id)
                    if audience == 'staff' and cur_rec and not item.get('occurrence_only'):
                        await interaction.response.send_message(
                            f"**{item['name']}** — choose your commitment or action:",
                            view=CommitmentView(adapter, surface, user, latest, item['id'], audience),
                            ephemeral=True,
                        )
                        return
                    cur_roster = cur_occ['roster'] or effective(latest)
                    joined = user in cur_roster.get(item['id'], [])
                    action = 'withdraw' if joined else 'join'
                    persistent = audience == 'public' and cur_rec
                    payload = {'list': item['id'], 'audience': audience, 'persistent': persistent, 'occurrence': cur_occ['id']}
                    try:
                        updated = await adapter.service.command(Actor(user, surface), latest['id'], action, payload, latest['revision'], str(interaction.id))
                        detail = build_detail_embed(updated, surface, adapter.config.origin)
                        await interaction.response.edit_message(embed=detail, view=EventCardView(adapter, surface, updated, include_emoji=include_emoji))
                    except EventError as error:
                        if str(error) == 'Confirm switching your existing commitments':
                            names = [x['name'] for x in cur_occ['config']['lists'] if x['audience'] == audience and user in cur_roster.get(x['id'], []) and x['id'] != item['id']]
                            switch_payload = {**payload, 'confirm_switch': True}
                            await interaction.response.send_message(
                                'Replace your choices: ' + ', '.join(names) + (' for this occurrence only.' if not persistent else ' for this and future occurrences.'),
                                view=ActionConfirmation(adapter, surface, user, latest, action, switch_payload),
                                ephemeral=True,
                            )
                        else:
                            await interaction.response.send_message(str(error), ephemeral=True)

                button.callback = clicked
                self.add_item(button)

        if surface == 'staff':
            manage = discord.ui.Button(
                label='Manage event',
                style=discord.ButtonStyle.secondary,
                custom_id=f"sgl:ev:manage:{event['id']}",
            )

            async def manage_event(interaction, event_id=event['id']):
                expected = adapter.config.staff_guild
                if interaction.guild_id != expected:
                    await interaction.response.send_message('Use the staff server event board.', ephemeral=True)
                    return
                user = str(interaction.user.id)
                try:
                    await adapter.service.authorize(Actor(user, surface), 'event_lead')
                    latest = await adapter.repo.get(event_id)
                    await interaction.response.send_message(
                        'Event controls (permissions are checked again on confirmation).',
                        view=ManagementView(adapter, surface, user, latest),
                        ephemeral=True,
                    )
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
