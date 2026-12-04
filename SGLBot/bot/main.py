from __future__ import annotations

import asyncio

from bot.bootstrap.app import run_app
from bot.integration.module import IntegrationModule
from bot.modules.admin.module import AdminModule
from bot.modules.creators.module import CreatorsModule
from bot.modules.events.module import EventsModule
from bot.modules.guides.module import GuidesModule
from bot.modules.reaction_roles.module import ReactionRolesModule
from bot.modules.server_content.module import ServerContentModule
from bot.modules.voice_rooms.module import VoiceRoomsModule
from bot.modules.support_tickets.module import SupportTicketsModule


def main() -> None:
    asyncio.run(run_app(modules=(IntegrationModule(), EventsModule(), ReactionRolesModule(), VoiceRoomsModule(), CreatorsModule(), SupportTicketsModule(), GuidesModule(), ServerContentModule(), AdminModule())))


if __name__ == "__main__":
    main()
