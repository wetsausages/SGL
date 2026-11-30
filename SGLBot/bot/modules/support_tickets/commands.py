from __future__ import annotations

import discord
from discord import app_commands

from bot.core.context import AppContext
from bot.modules.support_tickets.service import SupportTicketService, TicketPanelViewFactory

OPEN_TICKET_CUSTOM_ID = "support_tickets:open"


async def _require_guild_member(interaction: discord.Interaction) -> tuple[discord.Guild, discord.Member] | None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("Ticket commands can only be used inside a server.", ephemeral=True)
        return None
    return interaction.guild, interaction.user


async def _require_ticket_channel(interaction: discord.Interaction) -> discord.TextChannel | None:
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.followup.send("This command must be used inside a ticket text channel.", ephemeral=True)
        return None
    return interaction.channel


class TicketOpenModal(discord.ui.Modal):
    def __init__(self, service: SupportTicketService) -> None:
        super().__init__(title="Open Support Ticket")
        self.service = service
        self.subject = discord.ui.TextInput(
            label="Subject",
            placeholder="Brief summary of the issue",
            max_length=80,
        )
        self.details = discord.ui.TextInput(
            label="Details",
            placeholder="Add relevant context for moderators.",
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=1500,
        )
        self.add_item(self.subject)
        self.add_item(self.details)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Tickets can only be opened inside a server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        result = await self.service.open_ticket(
            interaction.guild,
            interaction.user,
            str(self.subject.value),
            str(self.details.value) or None,
        )
        await interaction.followup.send(result.message, ephemeral=True)


class TicketPanelView(discord.ui.View):
    def __init__(self, service: SupportTicketService) -> None:
        super().__init__(timeout=None)
        self.service = service
        self.add_item(TicketOpenButton(service))


class TicketOpenButton(discord.ui.Button):
    def __init__(self, service: SupportTicketService) -> None:
        super().__init__(
            label=service.config.panel_button_label,
            style=discord.ButtonStyle.primary,
            custom_id=OPEN_TICKET_CUSTOM_ID,
        )
        self.service = service

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(TicketOpenModal(self.service))


def create_ticket_panel_view(service: SupportTicketService) -> TicketPanelView:
    return TicketPanelView(service)


def register_commands(context: AppContext, service: SupportTicketService) -> None:
    TicketPanelViewFactory.bind(create_ticket_panel_view)
    group = app_commands.Group(name="ticket", description="Manage support tickets.")

    @group.command(name="setup-panel", description="Post or repair the support ticket panel.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def setup_panel(interaction: discord.Interaction) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        guild, admin = guild_member
        if not admin.guild_permissions.administrator:
            await interaction.response.send_message("Only administrators can set up the ticket panel.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        result = await service.setup_panel(guild)
        await interaction.followup.send(result.message, ephemeral=True)

    @group.command(name="claim", description="Claim the current ticket as a moderator.")
    @app_commands.guild_only()
    async def claim(interaction: discord.Interaction) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        await interaction.response.defer(ephemeral=True)
        channel = await _require_ticket_channel(interaction)
        if channel is None:
            return
        guild, moderator = guild_member
        result = await service.claim_ticket(guild, moderator, channel)
        await interaction.followup.send(result.message, ephemeral=True)

    @group.command(name="add", description="Whitelist a user into the current ticket.")
    @app_commands.describe(user="User to add to this ticket.")
    @app_commands.guild_only()
    async def add(interaction: discord.Interaction, user: discord.Member) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        await interaction.response.defer(ephemeral=True)
        channel = await _require_ticket_channel(interaction)
        if channel is None:
            return
        guild, moderator = guild_member
        result = await service.add_user(guild, moderator, channel, user)
        await interaction.followup.send(result.message, ephemeral=True)

    @group.command(name="remove", description="Remove a whitelisted user from the current ticket.")
    @app_commands.describe(user="User to remove from this ticket.")
    @app_commands.guild_only()
    async def remove(interaction: discord.Interaction, user: discord.Member) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        await interaction.response.defer(ephemeral=True)
        channel = await _require_ticket_channel(interaction)
        if channel is None:
            return
        guild, moderator = guild_member
        result = await service.remove_user(guild, moderator, channel, user)
        await interaction.followup.send(result.message, ephemeral=True)

    @group.command(name="close", description="Close the current ticket.")
    @app_commands.describe(reason="Optional resolution note.")
    @app_commands.guild_only()
    async def close(interaction: discord.Interaction, reason: str | None = None) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        await interaction.response.defer(ephemeral=True)
        channel = await _require_ticket_channel(interaction)
        if channel is None:
            return
        guild, actor = guild_member
        result = await service.close_ticket(guild, actor, channel, reason)
        await interaction.followup.send(result.message, ephemeral=True)

    @group.command(name="info", description="Show metadata for the current ticket.")
    @app_commands.guild_only()
    async def info(interaction: discord.Interaction) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        await interaction.response.defer(ephemeral=True)
        channel = await _require_ticket_channel(interaction)
        if channel is None:
            return
        guild, actor = guild_member
        result = await service.info(guild, actor, channel)
        await interaction.followup.send(result.message, ephemeral=True)

    context.register_command(group, scope="main")
