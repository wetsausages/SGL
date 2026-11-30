from __future__ import annotations

import discord

from bot.core.context import AppContext
from bot.modules.reaction_roles.service import ReactionRoleService


def register_handlers(context: AppContext, service: ReactionRoleService) -> None:
    async def on_raw_reaction_add(
        app_context: AppContext,
        payload: discord.RawReactionActionEvent,
    ) -> None:
        await service.handle_reaction_add(app_context, payload)

    async def on_raw_reaction_remove(
        app_context: AppContext,
        payload: discord.RawReactionActionEvent,
    ) -> None:
        await service.handle_reaction_remove(app_context, payload)

    context.events.subscribe(
        "raw_reaction_add",
        on_raw_reaction_add,
        module_name="reaction_roles",
    )
    context.events.subscribe(
        "raw_reaction_remove",
        on_raw_reaction_remove,
        module_name="reaction_roles",
    )
