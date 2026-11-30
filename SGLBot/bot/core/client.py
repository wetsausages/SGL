from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands

if TYPE_CHECKING:
    from bot.core.context import AppContext


class ModularClient(discord.Client):
    def __init__(self, *, intents: discord.Intents) -> None:
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self._context: AppContext | None = None
        self._startup_complete = False

    def bind_context(self, context: AppContext) -> None:
        self._context = context

    async def setup_hook(self) -> None:
        if self._context is None or self._startup_complete:
            return

        await self._context.modules.run_startup(self._context)

        sync_guild_ids = list(
            dict.fromkeys(
                gid
                for gid in (
                    self._context.config.main_command_sync_guild_id,
                    self._context.config.staff_command_sync_guild_id,
                )
                if gid is not None
            )
        )
        if sync_guild_ids:
            if self._context.config.clear_global_commands_on_guild_sync:
                self.tree.clear_commands(guild=None)
                cleared_commands = await self.tree.sync()
                self._context.logger.info(
                    "Cleared global app commands while guild sync is enabled; %s global command(s) remain",
                    len(cleared_commands),
                )

            for sync_guild_id in sync_guild_ids:
                guild = discord.Object(id=sync_guild_id)
                commands = await self.tree.sync(guild=guild)
                self._context.logger.info(
                    "Synced %s app command(s) to guild %s",
                    len(commands),
                    sync_guild_id,
                )
        else:
            commands = await self.tree.sync()
            self._context.logger.info("Synced %s global app command(s)", len(commands))

        self._startup_complete = True
