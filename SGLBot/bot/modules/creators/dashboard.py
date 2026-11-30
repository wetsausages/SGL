from __future__ import annotations

import asyncio
import logging

import discord

from bot.modules.creators.models import CreatorDashboardEntry, CreatorsConfig
from bot.modules.creators.repository import CreatorRepository

LIVE_COLOR = discord.Color.green()
OFFLINE_COLOR = discord.Color.dark_red()
HEADER_COLOR = discord.Color.blue()
MAX_EMBEDS_PER_MESSAGE = 10


class CreatorDashboardRenderer:
    def __init__(
        self,
        *,
        config: CreatorsConfig,
        repository: CreatorRepository,
        logger: logging.Logger,
    ) -> None:
        self.config = config
        self.repository = repository
        self.logger = logger
        self._locks: dict[int, asyncio.Lock] = {}

    async def refresh_dashboard(self, guild: discord.Guild) -> None:
        lock = self._locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            channel = await self._resolve_dashboard_channel(guild)
            if channel is None:
                self.logger.warning("Creator dashboard channel %s is missing in guild %s", self.config.dashboard_channel_id, guild.id)
                return

            entries = await self.repository.list_dashboard_entries(guild.id)
            batches = _build_dashboard_embed_batches(self.config, entries)

            for slot_index, embeds in enumerate(batches):
                kind = "header" if slot_index == 0 else "creator"
                await self._upsert_slot_message(guild.id, channel, slot_index, kind, embeds)

            await self._delete_stale_slots(guild.id, channel, keep_slots=len(batches))

    async def _resolve_dashboard_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        channel = guild.get_channel(self.config.dashboard_channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(self.config.dashboard_channel_id)
            except (discord.Forbidden, discord.NotFound):
                return None
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _upsert_slot_message(
        self,
        guild_id: int,
        channel: discord.TextChannel,
        slot_index: int,
        kind: str,
        embeds: list[discord.Embed],
    ) -> None:
        record = await self.repository.get_dashboard_message(guild_id, channel.id, slot_index)
        message: discord.Message | None = None
        if record is not None:
            try:
                message = await channel.fetch_message(record.message_id)
                await message.edit(content=None, embeds=embeds)
            except discord.NotFound:
                message = None

        if message is None:
            message = await channel.send(embeds=embeds)

        await self.repository.upsert_dashboard_message(
            guild_id=guild_id,
            channel_id=channel.id,
            slot_index=slot_index,
            kind=kind,  # type: ignore[arg-type]
            message_id=message.id,
        )

    async def _delete_stale_slots(self, guild_id: int, channel: discord.TextChannel, *, keep_slots: int) -> None:
        for record in await self.repository.list_dashboard_messages(guild_id, channel.id):
            if record.slot_index < keep_slots:
                continue
            try:
                message = await channel.fetch_message(record.message_id)
                await message.delete()
            except discord.NotFound:
                pass
            await self.repository.delete_dashboard_message_record(guild_id, channel.id, record.slot_index)


def _build_dashboard_embed_batches(config: CreatorsConfig, entries: list[CreatorDashboardEntry]) -> list[list[discord.Embed]]:
    batches = [[_build_header_embed(config, len(entries))]]
    creator_embeds = [_build_creator_embed(entry) for entry in entries]
    for index in range(0, len(creator_embeds), config.dashboard_entries_per_message):
        batches.append(creator_embeds[index : index + config.dashboard_entries_per_message])
    return batches


def _build_header_embed(config: CreatorsConfig, entry_count: int) -> discord.Embed:
    embed = discord.Embed(
        title=config.dashboard_header_title,
        description=config.dashboard_header_description,
        color=HEADER_COLOR,
    )
    return embed


def _build_creator_embed(entry: CreatorDashboardEntry) -> discord.Embed:
    is_live = entry.live_status is not None and entry.live_status.is_live

    embed = discord.Embed(
        title=entry.profile.display_name,
        color=LIVE_COLOR if is_live else OFFLINE_COLOR,
    )
    if entry.profile.avatar_url:
        embed.set_thumbnail(url=entry.profile.avatar_url)
    elif entry.live_status is not None and entry.live_status.thumbnail_url:
        embed.set_thumbnail(url=entry.live_status.thumbnail_url)

    for account in sorted(entry.accounts, key=lambda value: value.platform):
        embed.add_field(
            name=_platform_field_name(account.platform),
            value=f"[{_platform_link_label(account.platform_username)}]({account.channel_url})",
            inline=True,
        )
    embed.add_field(name="Status", value="LIVE" if is_live else "OFFLINE", inline=True)
    return embed


def _platform_field_name(platform: str) -> str:
    if platform == "youtube":
        return "YouTube"
    return "Twitch"


def _platform_link_label(platform_username: str) -> str:
    return platform_username if platform_username.strip() else "Link"