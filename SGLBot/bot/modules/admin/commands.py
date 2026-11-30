from __future__ import annotations

import discord
from discord import app_commands

from bot.core.context import AppContext
from bot.modules.creators.service import CreatorService
from bot.modules.server_content.service import ServerContentService


def register_commands(context: AppContext) -> None:
    group = app_commands.Group(name="admin", description="Administrative bot maintenance commands.")

    @group.command(name="refresh-creator-dashboard", description="Repair or refresh the creator dashboard.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def refresh_creator_dashboard(interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Only administrators can refresh the creator dashboard.", ephemeral=True)
            return
        if interaction.guild is None:
            await interaction.response.send_message("Creator dashboard refresh can only be used inside a server.", ephemeral=True)
            return

        service = context.services.get("creators", CreatorService)
        await interaction.response.defer(ephemeral=True)
        result = await service.refresh_dashboard(interaction.guild)
        await interaction.followup.send(result, ephemeral=True)

    @group.command(name="setup-introduction", description="Post or replace the configured introduction image.")
    @app_commands.guild_only()
    async def setup_introduction(interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Server content setup can only be used inside a server.", ephemeral=True)
            return

        service = context.services.get("server_content", ServerContentService)
        await interaction.response.defer(ephemeral=True)
        result = await service.setup_post(interaction.guild, interaction.user, "introduction")
        await interaction.followup.send(result.message, ephemeral=True)

    @group.command(name="setup-rules", description="Post or replace the configured rules image.")
    @app_commands.guild_only()
    async def setup_rules(interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Server content setup can only be used inside a server.", ephemeral=True)
            return

        service = context.services.get("server_content", ServerContentService)
        await interaction.response.defer(ephemeral=True)
        result = await service.setup_post(interaction.guild, interaction.user, "rules")
        await interaction.followup.send(result.message, ephemeral=True)


    context.register_command(group, scope="main")
