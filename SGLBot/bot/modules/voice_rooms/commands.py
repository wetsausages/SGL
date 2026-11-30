from __future__ import annotations

import discord
from discord import app_commands

from bot.core.context import AppContext
from bot.modules.voice_rooms.service import VoiceRoomService


async def _require_guild_member(interaction: discord.Interaction) -> tuple[discord.Guild, discord.Member] | None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
            "Voice room commands can only be used inside a server.",
            ephemeral=True,
        )
        return None
    return interaction.guild, interaction.user


async def _send_service_result(interaction: discord.Interaction, result_message: str) -> None:
    await interaction.followup.send(result_message, ephemeral=True)


def register_commands(context: AppContext, service: VoiceRoomService) -> None:
    group = app_commands.Group(
        name="vc",
        description="Create and manage temporary private voice rooms.",
    )

    @group.command(name="create", description="Create a temporary private voice room.")
    @app_commands.describe(
        name="Voice room channel name.",
        join_code="Optional join code. If omitted, the bot generates one.",
    )
    @app_commands.guild_only()
    async def create(interaction: discord.Interaction, name: str, join_code: str | None = None) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.create_room(guild, owner, name, join_code)
        await _send_service_result(interaction, result.message)

    @group.command(name="join", description="Join a temporary voice room by join code.")
    @app_commands.describe(join_code="Room join code.")
    @app_commands.guild_only()
    async def join(interaction: discord.Interaction, join_code: str) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, user = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.join_room(guild, user, join_code)
        await _send_service_result(interaction, result.message)

    @group.command(name="mine", description="Show your active owned voice room.")
    @app_commands.guild_only()
    async def mine(interaction: discord.Interaction) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.get_owned_room(guild, owner)
        await _send_service_result(interaction, result.message)

    @group.command(name="invite", description="Invite a user to your active voice room.")
    @app_commands.describe(user="User to invite.")
    @app_commands.guild_only()
    async def invite(interaction: discord.Interaction, user: discord.Member) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.invite_user(guild, owner, user)
        await _send_service_result(interaction, result.message)

    @group.command(name="remove", description="Remove a user from your active voice room.")
    @app_commands.describe(user="User to remove.")
    @app_commands.guild_only()
    async def remove(interaction: discord.Interaction, user: discord.Member) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.remove_user(guild, owner, user)
        await _send_service_result(interaction, result.message)

    @group.command(name="ban", description="Blacklist a user from your active voice room.")
    @app_commands.describe(user="User to blacklist.")
    @app_commands.guild_only()
    async def ban(interaction: discord.Interaction, user: discord.Member) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.ban_user(guild, owner, user)
        await _send_service_result(interaction, result.message)

    @group.command(name="unban", description="Remove a user from your active voice room blacklist.")
    @app_commands.describe(user="User to remove from the blacklist.")
    @app_commands.guild_only()
    async def unban(interaction: discord.Interaction, user: discord.Member) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.unban_user(guild, owner, user)
        await _send_service_result(interaction, result.message)

    @group.command(name="code", description="Change your active voice room join code.")
    @app_commands.describe(join_code="New join code for your active room.")
    @app_commands.guild_only()
    async def code(interaction: discord.Interaction, join_code: str) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.change_join_code(guild, owner, join_code)
        await _send_service_result(interaction, result.message)

    @group.command(name="close", description="Close your active voice room.")
    @app_commands.guild_only()
    async def close(interaction: discord.Interaction) -> None:
        guild_member = await _require_guild_member(interaction)
        if guild_member is None:
            return

        guild, owner = guild_member
        await interaction.response.defer(ephemeral=True)
        result = await service.close_room(guild, owner)
        await _send_service_result(interaction, result.message)

    context.register_command(group, scope="main")