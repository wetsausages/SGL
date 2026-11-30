from __future__ import annotations

import discord
from discord import app_commands

from bot.core.context import AppContext
from bot.modules.reaction_roles.service import ReactionRoleService


def register_commands(context: AppContext, service: ReactionRoleService) -> None:
    group = app_commands.Group(
        name="rr",
        description="Manage reaction role panels.",
    )

    @group.command(name="start", description="Create or update a configured reaction role panel.")
    @app_commands.describe(panel_id="Configured reaction role panel ID.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def start(interaction: discord.Interaction, panel_id: int) -> None:
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "Only server administrators can start reaction role panels.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        result = await service.setup_panel(context, interaction, panel_id)
        await interaction.followup.send(result, ephemeral=True)

    context.register_command(group, scope="main")
