from __future__ import annotations

import asyncio
from contextlib import suppress

from bot.core.context import AppContext
from bot.modules.voice_rooms.commands import register_commands
from bot.modules.voice_rooms.config import load_voice_rooms_config
from bot.modules.voice_rooms.handlers import register_handlers
from bot.modules.voice_rooms.repository import VoiceRoomRepository
from bot.modules.voice_rooms.service import VoiceRoomService


class VoiceRoomsModule:
    name = "voice_rooms"

    def __init__(self) -> None:
        self._cleanup_task: asyncio.Task[None] | None = None

    def register(self, context: AppContext) -> None:
        config = load_voice_rooms_config(context.config.config_dir / "voice_rooms.json")
        repository = VoiceRoomRepository(context.database)
        service = VoiceRoomService(
            config=config,
            repository=repository,
            logger=context.logger.getChild(self.name),
        )

        context.services.register("voice_rooms_config", config)
        context.services.register("voice_rooms_repository", repository)
        context.services.register(self.name, service)
        context.modules.add_startup_hook(self.name, self._startup(repository))
        context.modules.add_ready_hook(self.name, self._ready(service))
        context.modules.add_shutdown_hook(self.name, self._shutdown())
        register_handlers(context, service)
        register_commands(context, service)

    def _startup(self, repository: VoiceRoomRepository):
        async def run_startup(context: AppContext) -> None:
            await repository.apply_migrations()

        return run_startup

    def _ready(self, service: VoiceRoomService):
        async def run_ready(context: AppContext) -> None:
            if self._cleanup_task is None or self._cleanup_task.done():
                self._cleanup_task = asyncio.create_task(
                    self._run_cleanup_loop(context, service),
                    name="voice_rooms_cleanup",
                )

        return run_ready

    def _shutdown(self):
        async def run_shutdown(context: AppContext) -> None:
            if self._cleanup_task is None:
                return

            self._cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._cleanup_task
            self._cleanup_task = None

        return run_shutdown

    async def _run_cleanup_loop(self, context: AppContext, service: VoiceRoomService) -> None:
        while not context.bot.is_closed():
            try:
                await service.run_cleanup_once(context.bot)
            except Exception:
                context.logger.exception("Unhandled error in voice rooms cleanup loop.")

            await asyncio.sleep(service.config.cleanup_interval_seconds)
