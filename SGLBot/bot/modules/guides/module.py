from __future__ import annotations

from bot.core.context import AppContext
from bot.modules.guides.commands import create_guide_hub_view, register_commands
from bot.modules.guides.config import load_guides_config
from bot.modules.guides.repository import GuidesRepository
from bot.modules.guides.service import GuideHubViewFactory, GuidesService


class GuidesModule:
    name = "guides"

    def register(self, context: AppContext) -> None:
        config = load_guides_config(context.config.config_dir / "guides.json")
        repository = GuidesRepository(context.database)
        service = GuidesService(
            config=config,
            repository=repository,
            logger=context.logger.getChild(self.name),
        )

        GuideHubViewFactory.bind(create_guide_hub_view)
        context.services.register("guides_config", config)
        context.services.register("guides_repository", repository)
        context.services.register(self.name, service)
        context.modules.add_startup_hook(self.name, self._startup(repository))
        context.modules.add_ready_hook(self.name, self._ready(service))
        register_commands(context, service)

    def _startup(self, repository: GuidesRepository):
        async def run_startup(context: AppContext) -> None:
            await repository.apply_migrations()

        return run_startup

    def _ready(self, service: GuidesService):
        async def run_ready(context: AppContext) -> None:
            context.bot.add_view(create_guide_hub_view(service))

        return run_ready
