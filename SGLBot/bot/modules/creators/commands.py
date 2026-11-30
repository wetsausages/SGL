from __future__ import annotations

import discord
from discord import app_commands

from bot.core.context import AppContext
from bot.modules.creators.service import CreatorService

PLATFORM_CHOICES = [
    app_commands.Choice(name="Twitch", value="twitch"),
    app_commands.Choice(name="YouTube", value="youtube"),
]


async def _require_guild_member(interaction: discord.Interaction) -> tuple[discord.Guild, discord.Member] | None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("Creator commands can only be used inside a server.", ephemeral=True)
        return None
    return interaction.guild, interaction.user


def register_commands(context: AppContext, service: CreatorService) -> None:
    group = app_commands.Group(name="creator", description="Link creator platforms and manage creator profiles.")
    profile_group = app_commands.Group(name="profile", description="View or edit your creator profile.")

    @group.command(name="link", description="Link a creator platform account.")
    @app_commands.describe(
        platform="Creator platform to link.",
        youtube_url="YouTube channel URL. Required when platform is YouTube.",
        youtube_name="Optional YouTube link label. Defaults to Link.",
    )
    @app_commands.choices(platform=PLATFORM_CHOICES)
    @app_commands.guild_only()
    async def link(
        interaction: discord.Interaction,
        platform: app_commands.Choice[str],
        youtube_url: str | None = None,
        youtube_name: str | None = None,
    ) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        guild, member = guild_member

        await interaction.response.defer(ephemeral=True)
        if platform.value == "twitch":
            url = await service.create_twitch_link_url(guild, member)
            await interaction.followup.send(f"Open this Twitch authorization link to finish linking your account:\n{url}", ephemeral=True)
            return

        if platform.value == "youtube":
            if youtube_url is None or not youtube_url.strip():
                await interaction.followup.send("YouTube linking requires `youtube_url`.", ephemeral=True)
                return
            result = await service.link_youtube(guild, member, youtube_url, youtube_name)
            await interaction.followup.send(result, ephemeral=True)
            return

        await interaction.followup.send("That platform is not supported yet.", ephemeral=True)

    @group.command(name="unlink", description="Unlink a creator platform account.")
    @app_commands.describe(platform="Creator platform to unlink.")
    @app_commands.choices(platform=PLATFORM_CHOICES)
    @app_commands.guild_only()
    async def unlink(interaction: discord.Interaction, platform: app_commands.Choice[str]) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        guild, member = guild_member

        await interaction.response.defer(ephemeral=True)
        if platform.value == "twitch":
            result = await service.unlink_twitch(guild, member)
        elif platform.value == "youtube":
            result = await service.unlink_youtube(guild, member)
        else:
            result = "That platform is not supported yet."
        await interaction.followup.send(result, ephemeral=True)

    @profile_group.command(name="show", description="Show your creator profile.")
    @app_commands.guild_only()
    async def profile_show(interaction: discord.Interaction) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        guild, member = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.get_profile_summary(guild, member)
        await interaction.followup.send(result, ephemeral=True)

    @profile_group.command(name="edit", description="Edit your standardized creator profile fields.")
    @app_commands.describe(
        display_name="Dashboard display name.",
        avatar_url="Dashboard thumbnail URL.",
        youtube_name="Optional YouTube link label. Defaults to Link.",
    )
    @app_commands.guild_only()
    async def profile_edit(
        interaction: discord.Interaction,
        display_name: str | None = None,
        avatar_url: str | None = None,
        youtube_name: str | None = None,
    ) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return
        guild, member = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.update_profile(guild, member, display_name, avatar_url, youtube_name)
        await interaction.followup.send(result, ephemeral=True)

    group.add_command(profile_group)
    context.register_command(group, scope="main")