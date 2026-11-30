from __future__ import annotations

import logging

import discord

from bot.core.context import AppContext
from bot.modules.reaction_roles.config import ReactionRolesConfig, emoji_config_key
from bot.modules.reaction_roles.models import EmojiConfig, ReactionRolePanelConfig, ReactionRolePanelRecord
from bot.modules.reaction_roles.repository import ReactionRoleRepository


class ReactionRoleService:
    def __init__(
        self,
        *,
        config: ReactionRolesConfig,
        repository: ReactionRoleRepository,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.logger = logger

    async def setup_panel(self, context: AppContext, interaction: discord.Interaction, panel_id: int) -> str:
        if interaction.guild is None:
            return "Reaction role panels can only be started inside a server."

        panel_config = self.config.get_panel(panel_id)
        if panel_config is None:
            return f"Reaction role panel {panel_id} is not configured."

        validation_error = self._validate_panel_config(interaction.guild, panel_config)
        if validation_error is not None:
            return validation_error

        channel = interaction.guild.get_channel(panel_config.channel_id)
        if channel is None:
            try:
                fetched_channel = await context.bot.fetch_channel(panel_config.channel_id)
            except (discord.Forbidden, discord.NotFound):
                fetched_channel = None
            channel = fetched_channel if isinstance(fetched_channel, discord.abc.GuildChannel) else None

        if not isinstance(channel, discord.TextChannel):
            return f"Configured channel {panel_config.channel_id} is not a text channel in this server."

        permission_error = self._validate_channel_permissions(interaction.guild, channel, panel_config)
        if permission_error is not None:
            return permission_error

        existing = await self.repository.get_panel(interaction.guild.id, panel_id)
        message_result = await self._send_or_update_panel_message(channel, existing, panel_config)
        if isinstance(message_result, str):
            return message_result

        message = message_result
        reaction_error = await self._add_missing_reactions(context, message, panel_config)
        if reaction_error is not None:
            return reaction_error

        await self.repository.upsert_panel(
            guild_id=interaction.guild.id,
            panel_id=panel_id,
            channel_id=channel.id,
            message_id=message.id,
            created_by_user_id=interaction.user.id,
        )

        return f"Reaction role panel {panel_id} is active in {channel.mention}."

    async def handle_reaction_add(
        self,
        context: AppContext,
        payload: discord.RawReactionActionEvent,
    ) -> None:
        await self._apply_reaction_change(context, payload, add_role=True)

    async def handle_reaction_remove(
        self,
        context: AppContext,
        payload: discord.RawReactionActionEvent,
    ) -> None:
        await self._apply_reaction_change(context, payload, add_role=False)

    async def _apply_reaction_change(
        self,
        context: AppContext,
        payload: discord.RawReactionActionEvent,
        *,
        add_role: bool,
    ) -> None:
        if payload.guild_id is None:
            return

        if context.bot.user is not None and payload.user_id == context.bot.user.id:
            return

        panel = await self.repository.find_panel_by_message(
            payload.guild_id,
            payload.channel_id,
            payload.message_id,
        )
        if panel is None:
            return

        reaction = self.config.find_reaction(
            panel_id=panel.panel_id,
            emoji_key=emoji_payload_key(payload.emoji),
        )
        if reaction is None:
            return

        guild = context.bot.get_guild(payload.guild_id)
        if guild is None:
            self.logger.warning("Could not resolve guild %s for reaction role event.", payload.guild_id)
            return

        member = payload.member if add_role else None
        if member is None:
            member = guild.get_member(payload.user_id)
        if member is None:
            try:
                member = await guild.fetch_member(payload.user_id)
            except discord.NotFound:
                return

        if member.bot:
            return

        role = guild.get_role(reaction.role_id)
        if role is None:
            self.logger.warning("Configured role %s does not exist in guild %s.", reaction.role_id, guild.id)
            return

        try:
            if add_role:
                await member.add_roles(role, reason=f"Reaction role add: panel {panel.panel_id}")
            else:
                await member.remove_roles(role, reason=f"Reaction role remove: panel {panel.panel_id}")
        except discord.Forbidden:
            self.logger.warning(
                "Missing permission or role hierarchy to update role %s for user %s.",
                role.id,
                member.id,
            )

    def _validate_panel_config(
        self,
        guild: discord.Guild,
        panel_config: ReactionRolePanelConfig,
    ) -> str | None:
        if panel_config.image_path is None and not panel_config.message_content.strip():
            return f"Reaction role panel {panel_config.panel_id} has empty message content and no image_path."

        if not panel_config.reactions:
            return f"Reaction role panel {panel_config.panel_id} has no configured reactions."

        seen_emoji_keys: set[str] = set()
        seen_role_ids: set[int] = set()
        for reaction in panel_config.reactions:
            emoji_key = emoji_config_key(reaction.emoji)
            if emoji_key in seen_emoji_keys:
                return f"Reaction role panel {panel_config.panel_id} has duplicate emoji {emoji_key}."
            seen_emoji_keys.add(emoji_key)

            if reaction.role_id in seen_role_ids:
                return f"Reaction role panel {panel_config.panel_id} maps multiple reactions to role {reaction.role_id}."
            seen_role_ids.add(reaction.role_id)

            role = guild.get_role(reaction.role_id)
            if role is None:
                return f"Configured role {reaction.role_id} does not exist in this server."

            bot_member = guild.me
            if bot_member is not None and role >= bot_member.top_role:
                return f"Configured role {role.name} is not below the bot's highest role."

        return None

    def _validate_channel_permissions(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        panel_config: ReactionRolePanelConfig,
    ) -> str | None:
        bot_member = guild.me
        if bot_member is None:
            return "Could not resolve the bot member in this server."

        permissions = channel.permissions_for(bot_member)
        if not permissions.view_channel:
            return f"The bot cannot view {channel.mention}."
        if not permissions.send_messages:
            return f"The bot cannot send messages in {channel.mention}."
        if not permissions.add_reactions:
            return f"The bot cannot add reactions in {channel.mention}."
        if not permissions.read_message_history:
            return f"The bot cannot read message history in {channel.mention}."
        if panel_config.image_path is not None and not permissions.attach_files:
            return f"The bot cannot attach files in {channel.mention}."
        if not permissions.manage_roles:
            return f"The bot needs Manage Roles in {channel.mention}."

        return None

    async def _send_or_update_panel_message(
        self,
        channel: discord.TextChannel,
        existing: ReactionRolePanelRecord | None,
        panel_config: ReactionRolePanelConfig,
    ) -> discord.Message | str:
        if panel_config.image_path is not None:
            if not panel_config.image_path.is_file():
                return f"Configured image path does not exist: {panel_config.image_path}"

            if existing is not None and existing.channel_id == channel.id:
                try:
                    existing_message = await channel.fetch_message(existing.message_id)
                    await existing_message.delete()
                except discord.NotFound:
                    pass
                except discord.Forbidden:
                    return "The bot cannot delete the existing reaction role panel message."

            return await channel.send(file=discord.File(panel_config.image_path), allowed_mentions=discord.AllowedMentions.none())

        message: discord.Message | None = None
        if existing is not None and existing.channel_id == channel.id:
            try:
                message = await channel.fetch_message(existing.message_id)
                await message.edit(content=None, embed=build_panel_embed(panel_config), attachments=[], allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                message = None

        if message is None:
            message = await channel.send(embed=build_panel_embed(panel_config), allowed_mentions=discord.AllowedMentions.none())

        return message

    async def _add_missing_reactions(
        self,
        context: AppContext,
        message: discord.Message,
        panel_config: ReactionRolePanelConfig,
    ) -> str | None:
        existing_reactions = {emoji_runtime_key(reaction.emoji) for reaction in message.reactions}
        for reaction in panel_config.reactions:
            if emoji_config_key(reaction.emoji) not in existing_reactions:
                try:
                    await message.add_reaction(to_discord_reaction(context, reaction.emoji))
                except ValueError as exc:
                    return str(exc)
                except discord.HTTPException as exc:
                    if exc.code == 10014:
                        return (
                            f"Discord rejected configured emoji for reaction role {reaction.id}. "
                            "For custom emoji, use an emoji ID the bot can access."
                        )
                    raise

        return None


def emoji_payload_key(emoji: discord.PartialEmoji) -> str:
    if emoji.id is not None:
        return f"custom:{emoji.id}"
    return f"unicode:{emoji.name}"


def emoji_runtime_key(emoji: str | discord.Emoji | discord.PartialEmoji) -> str:
    if isinstance(emoji, str):
        return f"unicode:{emoji}"
    if emoji.id is not None:
        return f"custom:{emoji.id}"
    return f"unicode:{emoji.name}"


def to_discord_reaction(context: AppContext, emoji: EmojiConfig) -> str | discord.Emoji:
    if emoji.type == "unicode":
        if not emoji.value:
            raise ValueError("Unicode emoji config requires value.")
        return emoji.value

    if emoji.type == "custom":
        if emoji.id is None:
            raise ValueError("Custom emoji config requires id.")
        resolved_emoji = context.bot.get_emoji(emoji.id)
        if resolved_emoji is not None:
            return resolved_emoji

        raise ValueError(f"Custom emoji {emoji.id} is not accessible to the bot.")

    raise ValueError(f"Unsupported emoji type: {emoji.type}")


def build_panel_embed(panel_config: ReactionRolePanelConfig) -> discord.Embed:
    return discord.Embed(
        description=panel_config.message_content,
        color=discord.Color(panel_config.color),
    )
