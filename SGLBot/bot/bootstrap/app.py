from __future__ import annotations

from collections.abc import Iterable

import discord

from bot.bootstrap.config import AppConfig
from bot.bootstrap.database import Database
from bot.bootstrap.logging import configure_logging
from bot.bootstrap.runtime_events import attach_runtime_event_handlers
from bot.core.client import ModularClient
from bot.core.context import AppContext
from bot.core.events import EventRouter
from bot.core.registry import BotModule, ModuleRegistry, ServiceRegistry


def create_client(config: AppConfig) -> ModularClient:
    intents = discord.Intents.default()
    intents.members = config.enable_member_intent

    return ModularClient(intents=intents)


async def build_app(modules: Iterable[BotModule] = ()) -> AppContext:
    config = AppConfig.from_env()
    logger = configure_logging(config.log_level)
    database = Database(config.database_path, logger.getChild("database"))
    await database.open()
    await database.apply_migrations()

    bot = create_client(config)
    context = AppContext(
        config=config,
        logger=logger,
        bot=bot,
        database=database,
        events=EventRouter(logger.getChild("events")),
        services=ServiceRegistry(),
        modules=ModuleRegistry(logger.getChild("modules")),
    )
    bot.bind_context(context)

    attach_runtime_event_handlers(context)

    for module in modules:
        context.modules.register(module, context)

    return context


async def run_app(modules: Iterable[BotModule] = ()) -> None:
    context = await build_app(modules)

    try:
        await context.bot.start(context.config.discord_token)
    finally:
        await context.modules.run_shutdown(context)
        await context.database.close()
