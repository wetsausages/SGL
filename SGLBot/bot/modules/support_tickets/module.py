from __future__ import annotations

from bot.core.context import AppContext
from bot.modules.support_tickets.commands import create_ticket_panel_view, register_commands
from bot.modules.support_tickets.config import load_support_tickets_config
from bot.modules.support_tickets.repository import SupportTicketRepository
from bot.modules.support_tickets.service import SupportTicketService, TicketPanelViewFactory


class SupportTicketsModule:
    name = "support_tickets"

    def register(self, context: AppContext) -> None:
        config = load_support_tickets_config(context.config.config_dir / "support_tickets.json")
        repository = SupportTicketRepository(context.database)
        service = SupportTicketService(
            config=config,
            repository=repository,
            logger=context.logger.getChild(self.name),
        )

        TicketPanelViewFactory.bind(create_ticket_panel_view)
        context.services.register("support_tickets_config", config)
        context.services.register("support_tickets_repository", repository)
        context.services.register(self.name, service)
        context.modules.add_startup_hook(self.name, self._startup(repository))
        context.modules.add_ready_hook(self.name, self._ready(service))
        register_commands(context, service)

    def _startup(self, repository: SupportTicketRepository):
        async def run_startup(context: AppContext) -> None:
            await repository.apply_migrations()

        return run_startup

    def _ready(self, service: SupportTicketService):
        async def run_ready(context: AppContext) -> None:
            context.bot.add_view(create_ticket_panel_view(service))

        return run_ready
