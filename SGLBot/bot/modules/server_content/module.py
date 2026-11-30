from __future__ import annotations

from bot.core.context import AppContext
from bot.modules.server_content.config import load_server_content_config
from bot.modules.server_content.repository import ServerContentRepository
from bot.modules.server_content.service import ServerContentService


class ServerContentModule:
    name = "server_content"

    def register(self, context: AppContext) -> None:
        config = load_server_content_config(context.config.config_dir / "server_content.json")
        repository = ServerContentRepository(context.database)
        service = ServerContentService(
            config=config,
            repository=repository,
            logger=context.logger.getChild(self.name),
        )

        context.services.register("server_content_config", config)
        context.services.register("server_content_repository", repository)
        context.services.register(self.name, service)
        context.modules.add_startup_hook(self.name, self._startup(repository))

    def _startup(self, repository: ServerContentRepository):
        async def run_startup(context: AppContext) -> None:
            await repository.apply_migrations()

        return run_startup

