from __future__ import annotations

import asyncio
from contextlib import suppress

import aiohttp

from bot.core.context import AppContext
from bot.modules.creators.commands import register_commands
from bot.modules.creators.config import load_creators_config
from bot.modules.creators.dashboard import CreatorDashboardRenderer
from bot.modules.creators.repository import CreatorRepository
from bot.modules.creators.service import CreatorService
from bot.modules.creators.twitch import TwitchClient, TwitchSettings
from bot.modules.creators.web import CreatorWebhookServer


class CreatorsModule:
    name = "creators"

    def __init__(self) -> None:
        self._http_session: aiohttp.ClientSession | None = None
        self._webhook_server: CreatorWebhookServer | None = None
        self._sync_task: asyncio.Task[None] | None = None

    def register(self, context: AppContext) -> None:
        config = load_creators_config(context.config.config_dir / "creators.json")
        repository = CreatorRepository(context.database)
        twitch_settings = _load_twitch_settings(context)
        self._http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        twitch_client = TwitchClient(settings=twitch_settings, session=self._http_session)
        dashboard = CreatorDashboardRenderer(
            config=config,
            repository=repository,
            logger=context.logger.getChild("creators.dashboard"),
        )
        service = CreatorService(
            config=config,
            repository=repository,
            dashboard=dashboard,
            twitch_client=twitch_client,
            logger=context.logger.getChild(self.name),
        )
        self._webhook_server = CreatorWebhookServer(
            service=service,
            repository=repository,
            twitch_settings=twitch_settings,
            bot=context.bot,
            host=context.config.creator_webhook_host,
            port=context.config.creator_webhook_port,
            oauth_callback_path=context.config.creator_oauth_callback_path,
            eventsub_callback_path=context.config.creator_eventsub_callback_path,
            logger=context.logger.getChild("creators.web"),
        )

        context.services.register("creators_config", config)
        context.services.register("creators_repository", repository)
        context.services.register(self.name, service)
        context.modules.add_startup_hook(self.name, self._startup(repository))
        context.modules.add_ready_hook(self.name, self._ready(service))
        context.modules.add_shutdown_hook(self.name, self._shutdown())
        register_commands(context, service)

    def _startup(self, repository: CreatorRepository):
        async def run_startup(context: AppContext) -> None:
            await repository.apply_migrations()
            await repository.delete_expired_oauth_states()
            await repository.delete_old_processed_eventsub_messages()

        return run_startup

    def _ready(self, service: CreatorService):
        async def run_ready(context: AppContext) -> None:
            if self._webhook_server is not None:
                await self._webhook_server.start()
            if self._sync_task is None or self._sync_task.done():
                self._sync_task = asyncio.create_task(
                    self._run_sync_loop(context, service), name="creators_sync"
                )

        return run_ready

    def _shutdown(self):
        async def run_shutdown(context: AppContext) -> None:
            if self._sync_task is not None:
                self._sync_task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._sync_task
                self._sync_task = None
            if self._webhook_server is not None:
                await self._webhook_server.stop()
            if self._http_session is not None:
                await self._http_session.close()
                self._http_session = None

        return run_shutdown

    async def _run_sync_loop(self, context: AppContext, service: CreatorService) -> None:
        next_repair = 0.0
        loop = asyncio.get_running_loop()
        while not context.bot.is_closed():
            try:
                await service.reconcile_twitch_statuses(context.bot)
                if loop.time() >= next_repair:
                    await service.repair_twitch_subscriptions()
                    await service.repository.delete_expired_oauth_states()
                    await service.repository.delete_old_processed_eventsub_messages()
                    next_repair = loop.time() + 900
            except Exception:
                context.logger.exception("Unhandled error in creator Twitch sync loop.")
            await asyncio.sleep(60)


def _load_twitch_settings(context: AppContext) -> TwitchSettings:
    missing = [
        name
        for name, value in (
            ("TWITCH_CLIENT_ID", context.config.twitch_client_id),
            ("TWITCH_CLIENT_SECRET", context.config.twitch_client_secret),
            ("TWITCH_REDIRECT_URI", context.config.twitch_redirect_uri),
            ("TWITCH_EVENTSUB_SECRET", context.config.twitch_eventsub_secret),
            ("TWITCH_EVENTSUB_CALLBACK_URL", context.config.twitch_eventsub_callback_url),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(f"Missing creator Twitch environment variables: {', '.join(missing)}")

    return TwitchSettings(
        client_id=context.config.twitch_client_id or "",
        client_secret=context.config.twitch_client_secret or "",
        redirect_uri=context.config.twitch_redirect_uri or "",
        eventsub_secret=context.config.twitch_eventsub_secret or "",
        public_eventsub_callback_url=context.config.twitch_eventsub_callback_url or "",
    )
