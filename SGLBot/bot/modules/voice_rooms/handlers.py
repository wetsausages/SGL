from __future__ import annotations

import discord

from bot.core.context import AppContext
from bot.modules.voice_rooms.service import VoiceRoomService


def register_handlers(context: AppContext, service: VoiceRoomService) -> None:
    async def on_voice_state_update(
        app_context: AppContext,
        payload: tuple[discord.Member, discord.VoiceState, discord.VoiceState],
    ) -> None:
        member, before, after = payload
        await service.handle_voice_state_update(member, before, after)

    async def on_guild_channel_delete(
        app_context: AppContext,
        payload: discord.abc.GuildChannel,
    ) -> None:
        await service.handle_guild_channel_delete(payload)

    context.events.subscribe(
        "voice_state_update",
        on_voice_state_update,
        module_name="voice_rooms",
    )
    context.events.subscribe(
        "guild_channel_delete",
        on_guild_channel_delete,
        module_name="voice_rooms",
    )
