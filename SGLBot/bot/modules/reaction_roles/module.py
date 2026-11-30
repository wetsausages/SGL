from __future__ import annotations

from bot.core.context import AppContext
from bot.modules.reaction_roles.commands import register_commands
from bot.modules.reaction_roles.config import ReactionRolesConfig
from bot.modules.reaction_roles.handlers import register_handlers
from bot.modules.reaction_roles.repository import ReactionRoleRepository
from bot.modules.reaction_roles.service import ReactionRoleService


class ReactionRolesModule:
    name = "reaction_roles"

    def register(self, context: AppContext) -> None:
        config = ReactionRolesConfig.load(context.config.config_dir / "reaction_roles.json")
        repository = ReactionRoleRepository(context.database)
        service = ReactionRoleService(
            config=config,
            repository=repository,
            logger=context.logger.getChild(self.name),
        )

        context.services.register(self.name, service)
        context.modules.add_startup_hook(self.name, self._startup(repository))
        register_handlers(context, service)
        register_commands(context, service)

    def _startup(self, repository: ReactionRoleRepository):
        async def run_startup(context: AppContext) -> None:
            await repository.apply_migrations()

        return run_startup
