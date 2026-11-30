from __future__ import annotations

from bot.core.context import AppContext
from bot.modules.admin.commands import register_commands


class AdminModule:
    name = "admin"

    def register(self, context: AppContext) -> None:
        register_commands(context)
