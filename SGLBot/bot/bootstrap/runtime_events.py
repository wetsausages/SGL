from __future__ import annotations

import discord

from bot.core.context import AppContext


def attach_runtime_event_handlers(context: AppContext) -> None:
    bot = context.bot

    @bot.event
    async def on_ready() -> None:
        context.logger.info("Logged in as %s (%s)", bot.user, bot.user.id if bot.user else "unknown")
        await context.modules.run_ready(context)
        await context.events.dispatch(context, "ready", bot.user)


    @bot.event
    async def on_raw_reaction_add(payload: discord.RawReactionActionEvent) -> None:
        await context.events.dispatch(context, "raw_reaction_add", payload)

    @bot.event
    async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent) -> None:
        await context.events.dispatch(context, "raw_reaction_remove", payload)

    @bot.event
    async def on_raw_message_delete(payload: discord.RawMessageDeleteEvent) -> None:
        await context.events.dispatch(context, "raw_message_delete", payload)

    @bot.event
    async def on_voice_state_update(
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        await context.events.dispatch(context, "voice_state_update", (member, before, after))

    @bot.event
    async def on_guild_channel_delete(channel: discord.abc.GuildChannel) -> None:
        await context.events.dispatch(context, "guild_channel_delete", channel)

    @bot.event
    async def on_thread_delete(thread: discord.Thread) -> None:
        await context.events.dispatch(context, "thread_delete", thread)


    @bot.event
    async def on_raw_scheduled_event_user_add(payload) -> None:
        await context.events.dispatch(context, "raw_scheduled_event_user_add", payload)

    @bot.event
    async def on_raw_scheduled_event_user_remove(payload) -> None:
        await context.events.dispatch(context, "raw_scheduled_event_user_remove", payload)

    @bot.event
    async def on_member_remove(member) -> None:
        await context.events.dispatch(context, "member_remove", member)

    @bot.event
    async def on_member_update(before, after) -> None:
        await context.events.dispatch(context, "member_update", (before, after))
