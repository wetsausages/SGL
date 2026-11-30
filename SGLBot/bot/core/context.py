from __future__ import annotations

import logging
from dataclasses import dataclass

import discord
from discord import app_commands

from bot.bootstrap.config import AppConfig
from bot.bootstrap.database import Database
from bot.core.client import ModularClient
from bot.core.events import EventRouter
from bot.core.registry import ModuleRegistry, ServiceRegistry


@dataclass(slots=True)
class AppContext:
    config: AppConfig
    logger: logging.Logger
    bot: ModularClient
    database: Database
    events: EventRouter
    services: ServiceRegistry
    modules: ModuleRegistry

    def register_command(
        self,
        command: app_commands.Command | app_commands.Group,
        *,
        scope: str = "main",
    ) -> None:
        if scope == "main":
            raw_ids = (self.config.main_command_sync_guild_id,)
        elif scope == "staff":
            raw_ids = (self.config.staff_command_sync_guild_id,)
        elif scope == "both":
            raw_ids = (self.config.main_command_sync_guild_id, self.config.staff_command_sync_guild_id)
        else:
            raise ValueError(f"Unknown command scope: {scope!r}")

        guild_ids = list(dict.fromkeys(gid for gid in raw_ids if gid is not None))
        if guild_ids:
            self.bot.tree.add_command(command, guilds=[discord.Object(id=gid) for gid in guild_ids])
        else:
            self.bot.tree.add_command(command)
