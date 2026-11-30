from __future__ import annotations

import logging
from dataclasses import dataclass

import discord

from bot.modules.server_content.models import ServerContentConfig, StaticImagePostConfig, StaticPostKey
from bot.modules.server_content.repository import ServerContentRepository


@dataclass(frozen=True, slots=True)
class ServerContentResult:
    message: str


class ServerContentService:
    def __init__(
        self,
        *,
        config: ServerContentConfig,
        repository: ServerContentRepository,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.logger = logger

    async def setup_post(self, guild: discord.Guild, actor: discord.Member, post_key: StaticPostKey) -> ServerContentResult:
        guild_error = self._validate_configured_guild(guild)
        if guild_error is not None:
            return ServerContentResult(guild_error)

        if not self.can_manage(actor):
            return ServerContentResult("Only administrators and configured moderators can set up server content.")

        post_config = self._get_post_config(post_key)
        channel = guild.get_channel(post_config.channel_id)
        if channel is None or not hasattr(channel, "send") or not hasattr(channel, "fetch_message"):
            return ServerContentResult(f"Configured {post_key} channel {post_config.channel_id} is not a text channel in this server.")

        permission_error = self._validate_channel_permissions(guild, channel)
        if permission_error is not None:
            return ServerContentResult(permission_error)

        if not post_config.image_path.is_file():
            return ServerContentResult(f"Configured {post_key} image path does not exist: {post_config.image_path}")

        existing = await self.repository.get_post(guild.id, post_key)
        if existing is not None:
            old_channel = channel if existing.channel_id == channel.id else guild.get_channel(existing.channel_id)
            if old_channel is not None and hasattr(old_channel, "fetch_message"):
                delete_error = await self._delete_existing_message(old_channel, existing.message_id, post_key)
                if delete_error is not None:
                    return ServerContentResult(delete_error)

        message = await channel.send(file=discord.File(post_config.image_path), allowed_mentions=discord.AllowedMentions.none())
        await self.repository.upsert_post(guild_id=guild.id, post_key=post_key, channel_id=channel.id, message_id=message.id)
        return ServerContentResult(f"{_display_name(post_key)} content posted in {channel.mention}.")

    def can_manage(self, member: discord.Member) -> bool:
        if member.guild_permissions.administrator:
            return True
        configured_roles = set(self.config.moderator_role_ids)
        return any(role.id in configured_roles for role in member.roles)

    def _get_post_config(self, post_key: StaticPostKey) -> StaticImagePostConfig:
        if post_key == "introduction":
            return self.config.introduction
        if post_key == "rules":
            return self.config.rules
        raise ValueError(f"Unknown server content post key: {post_key}")

    def _validate_configured_guild(self, guild: discord.Guild) -> str | None:
        if guild.id != self.config.guild_id:
            return "Server content is not configured for this server."
        return None

    def _validate_channel_permissions(self, guild: discord.Guild, channel) -> str | None:
        bot_member = guild.me
        if bot_member is None:
            return "Could not resolve the bot member in this server."

        permissions = channel.permissions_for(bot_member)
        if not permissions.view_channel:
            return f"The bot cannot view {channel.mention}."
        if not permissions.send_messages:
            return f"The bot cannot send messages in {channel.mention}."
        if not permissions.attach_files:
            return f"The bot cannot attach files in {channel.mention}."
        if not permissions.read_message_history:
            return f"The bot cannot read message history in {channel.mention}."
        return None

    async def _delete_existing_message(self, channel, message_id: int, post_key: StaticPostKey) -> str | None:
        try:
            message = await channel.fetch_message(message_id)
            await message.delete()
        except discord.NotFound:
            return None
        except discord.Forbidden:
            return f"The bot cannot replace the existing {post_key} message."
        return None


def _display_name(post_key: StaticPostKey) -> str:
    if post_key == "introduction":
        return "Introduction"
    if post_key == "rules":
        return "Rules"
    return post_key.title()

